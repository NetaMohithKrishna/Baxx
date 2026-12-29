"""Coding/test item execution and local/cloud scaffold orchestration."""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from ..direct_backend import DirectCodeBackend
from ..todo import TodoItem, TodoKind, TodoList, TodoStatus
from .models import _MAX_USER_RETRIES

logger = logging.getLogger(__name__)


def _step_timeout_s(default: int = 120) -> int:
    """Generous per-step coding timeout (configurable via BAXX_STEP_TIMEOUT_S)."""
    raw = (os.environ.get("BAXX_STEP_TIMEOUT_S") or "").strip()
    if raw:
        try:
            return max(15, int(raw))
        except ValueError:
            pass
    return default


class _ExecutionMixin:
    @staticmethod
    def _needs_test_authoring(description: str) -> bool:
        """True if a TEST todo item asks to write/create/add tests rather than just run pytest."""
        import re as _re
        lower = (description or "").lower().strip()
        if _re.search(r"\b(add|write|create|implement|generate|update)\b", lower):
            return True
        if _re.search(r"\btest_[A-Za-z0-9_]+\.py\b", lower):
            return True
        return False

    def _execute_test(self, item: TodoItem) -> None:
        """Execute a TEST item: author tests via aider if requested, then verify with pytest."""
        if self.dry_run:
            logger.info("[dry-run] would run pytest for: %s", item.description)
            item.record_attempt("dry_run", "skipped")
            item.done("[dry-run] skipped")
            return

        if self._needs_test_authoring(item.description):
            self._execute_coding(item)
            return

        target_files = self._extract_target_files(
            item.description,
            kind=item.kind,
            explicit_files=getattr(item, "files", None),
        )
        # If a TEST step targets specific module(s) (e.g. "Run pytest for mean_cli.py")
        # and no test_<mod>.py exists yet, author the scoped test file instead of running unrelated workspace tests.
        if target_files:
            def _is_t(rel: str) -> bool:
                bn = Path(rel).name
                return bn.startswith("test_") or bn.endswith("_test.py")

            existing_src = [
                f for f in target_files
                if f.endswith(".py") and not _is_t(f) and (self.workspace / f).is_file()
            ]
            has_matching_test = any(
                (_is_t(f) and (self.workspace / f).is_file())
                or (not _is_t(f) and f.endswith(".py") and (self.workspace / f"test_{Path(f).name}").is_file())
                for f in target_files
            )
            if existing_src and not has_matching_test:
                primary_mod = existing_src[0]
                test_file = f"test_{Path(primary_mod).name}"
                scoped_item = TodoItem(
                    id=item.id,
                    description=f"Create concise unit tests for {primary_mod} in {test_file}",
                    kind=TodoKind.TEST,
                    depends_on=list(item.depends_on or []),
                    files=[test_file, primary_mod],
                    contract=getattr(item, "contract", ""),
                )
                self._execute_coding(scoped_item)
                item.status = scoped_item.status
                item.error = scoped_item.error
                item.attempts.extend(scoped_item.attempts)
                return

        result = self._run_tests_for_targets(target_files, item.kind) if target_files else self._run_tests()
        item.record_attempt(
            "test_run",
            result.output,
            "pass" if result.passed else "fail",
        )
        if result.passed:
            item.done(result.output)
        else:
            item.fail(
                f"Test verification failed (rc={result.returncode}):\n"
                f"{(result.output or '')[-800:]}"
            )

    def _has_unresolved_todos(self, files: list[str]) -> bool:
        """True if any target file still has a TODO or NotImplementedError."""
        for fname in files:
            path = self.workspace / fname
            if not path.exists():
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "TODO" in content or "NotImplementedError" in content:
                return True
        return False

    def _execute_complex_coding(self, item: TodoItem) -> None:
        """Two-stage handoff: local scaffolds, cloud completes.

        Stage 1 (local): produce structural draft with TODOs.
        Stage 2 (cloud): fill in TODOs, preserve signatures.
        Stage 3 (verify): run tests, fall back to _execute_coding on failure.
        """
        if self.dry_run:
            logger.info("[dry-run] would run complex handoff for: %s", item.description)
            item.record_attempt("dry_run", "skipped")
            item.done("[dry-run] skipped")
            return

        files = self._extract_target_files(
            item.description,
            kind=item.kind,
            explicit_files=getattr(item, "files", None),
        )
        logger.info("complex handoff, target files: %s", files)

        # ---- Stage 1: local instruct scaffold ----
        aider_local = self._aider_for_kind(TodoKind.CODE)  # coding chain
        lessons_block = self._lessons_block_for_item(item, files)
        lessons_note = f"\n\n{lessons_block}" if lessons_block else ""
        scaffold_task = (
            f"{item.description}{lessons_note}\n\n"
            "PRODUCE STRUCTURAL DRAFT ONLY:\n"
            "- Function/class signatures\n"
            "- Docstrings\n"
            "- Import statements\n"
            "- TODO comments for implementation\n"
            "- 'return None' or 'pass' for stubs\n"
            "Do NOT implement the algorithm logic.\n"
        )
        locks = self._acquire_files_lock(files)
        for lk in locks:
            lk.acquire()
        try:
            scaffold = aider_local.run(
                task=scaffold_task,
                cwd=str(self.workspace),
                timeout=_step_timeout_s(120),
                files=files,
            )
        finally:
            for lk in reversed(locks):
                lk.release()
        self._record_aider_telemetry(scaffold)
        item.record_attempt(
            "local_scaffold", scaffold.output,
            "ok" if scaffold.ok else "fail",
        )

        if not scaffold.ok:
            logger.warning("local scaffold failed: %s", scaffold.error)
            # Fall back to regular coding flow (includes cloud + instruct integration)
            self._execute_coding(item)
            return

        # ---- Decide: does this need cloud completion / integration? ----
        failure_summary = "Unresolved TODO stubs left by local scaffold."
        needs_cloud = self._has_unresolved_todos(files)
        if not needs_cloud:
            # Local actually completed it — verify target tests first
            test = self._run_tests_for_targets(files, item.kind)
            if self._is_pass(test, item.kind):
                item.done("local completed full implementation")
                return
            failure_summary = test.output or "local implementation failed tests"
            logger.info("local completed but tests fail; escalating to cloud")

        # ---- Stage 2a: Cloud API code -> Instruct integration & debug ----
        recovered, cloud_test = self._try_cloud_then_instruct_integration(
            item=item,
            aider_task=(
                f"Complete all TODO comments and requirements in {', '.join(files)}.\n\n"
                f"Requirements: {item.description}"
            ),
            aider_files=files,
            target_files=files,
            read_files=[],
            failure_summary=failure_summary,
        )
        if recovered and cloud_test is not None:
            item.done("local scaffold + cloud-instruct integration, tests pass")
            return

        # ---- Stage 2b: Fall back to 7B + FIX cloud-first completion ----
        self._maybe_restore_primary_7b()
        aider_cloud = self._aider_for_kind(TodoKind.FIX)  # cloud-first chain
        complete_task = (
            f"Implement all TODO comments in: {', '.join(files)}\n\n"
            f"Original requirements: {item.description}\n\n"
            "Rules:\n"
            "- Replace stubs with working implementations\n"
            "- Keep existing function signatures and docstrings\n"
            "- Do not remove unrelated code\n"
            "- Make the tests pass\n"
        )
        complete = aider_cloud.run(
            task=complete_task,
            cwd=str(self.workspace),
            timeout=_step_timeout_s(120),
            files=files,
        )
        self._record_aider_telemetry(complete)
        item.record_attempt(
            "cloud_complete", complete.output,
            "ok" if complete.ok else "fail",
        )

        if not complete.ok:
            item.fail(f"cloud completion failed: {complete.error}")
            return

        # ---- Stage 3: verify ----
        test = self._run_tests()
        if self._is_pass(test, item.kind):
            item.done("local scaffold + cloud completion, tests pass")
            return

        # Cloud's work didn't pass tests — try the standard retry loop
        logger.info("cloud completion passed aider but tests fail; retrying")
        item.record_attempt("test_after_cloud", test.output, "fail")
        self._execute_coding(item)

    def _execute_coding(self, item: TodoItem, user_retries: int = 0) -> None:
        if user_retries > _MAX_USER_RETRIES:
            item.needs_user("too many user retries")
            return

        if self.dry_run:
            logger.info("[dry-run] would run aider for: %s", item.description)
            item.record_attempt("dry_run", "skipped")
            item.done("[dry-run] skipped")
            return

        # Chain-aware aider: fix tasks use cloud-first (and 7B over 1.5B locally), others local-first
        if item.kind == TodoKind.FIX:
            self._maybe_restore_primary_7b()
        aider = self._aider_for_kind(item.kind)

        # FIX items get test failure context: run the test, capture
        # the failure, and pass it as part of the aider task. Without
        # this, aider receives only "Fix bug in X" which is too vague.
        target_files = self._extract_target_files(
            item.description,
            kind=item.kind,
            explicit_files=getattr(item, "files", None),
        )
        logger.info("aider target files: %s", target_files)

        contract_note = f"\n\nShared Interface Contract:\n{item.contract}" if getattr(item, "contract", "") else ""
        aider_task = f"{item.description}{contract_note}"
        aider_files = target_files
        read_files: list[str] = []
        src_only: list[str] = []
        sig_summary = ""
        has_py = any(f.endswith(".py") for f in target_files)
        if item.kind in (TodoKind.CODE, TodoKind.FIX) and has_py:
            src_code_files = [
                f for f in target_files
                if not (Path(f).name.startswith("test_") or f.endswith("_test.py"))
            ]
            attached_tests = [f for f in target_files if f not in src_code_files]
            if src_code_files and attached_tests and not any(t in (item.description or "") for t in attached_tests):
                aider_files = src_code_files
                read_files = attached_tests
            low_desc = (item.description or "").lower()
            defensive_hint = ""
            if any(k in low_desc for k in ("empty", "non-numeric", "non numeric", "invalid", "missing", "keyerror", "zero")):
                defensive_hint = (
                    "\n- Explicitly guard empty inputs (`if not ...:`) so `len == 0` never raises ZeroDivisionError."
                    "\n- Safely parse numeric strings using `try/except (ValueError, TypeError)` instead of unguarded `int()`/`float()`."
                    "\n- You MUST modify the target code to implement these guards rather than leaving existing unguarded code unchanged."
                )
            if item.kind == TodoKind.CODE and "pygame" not in low_desc and "flask" not in low_desc and "fastapi" not in low_desc:
                aider_task = (
                    f"{item.description}\n\n"
                    "Rules:\n"
                    "- Use Python standard library only (no uninstalled third-party packages).\n"
                    "- Keep functions pure and accept inputs explicitly as parameters rather than relying on global state.\n"
                    "- Guard CLI entrypoints under `if __name__ == '__main__':` so unit tests can import cleanly."
                    f"{defensive_hint}"
                )
            elif item.kind == TodoKind.FIX or defensive_hint:
                pre_test = self._run_tests_for_targets(target_files, item.kind) if target_files else self._run_tests()
                pre_output = (pre_test.output or "").strip()
                if pre_output and not pre_test.passed:
                    aider_task = (
                        f"{item.description}\n\n"
                        f"Current test failure:\n"
                        f"{pre_output[-1500:]}"
                        f"{defensive_hint}"
                    )
                elif attached_tests or defensive_hint:
                    aider_task = (
                        f"{item.description}\n\n"
                        "Preserve all existing function contracts and expected outputs verified in the REFERENCE test file(s)."
                        f"{defensive_hint}"
                    )
        elif item.kind == TodoKind.TEST and has_py:
            test_only = [
                f for f in target_files
                if Path(f).name.startswith("test_") or f.endswith("_test.py")
            ]
            src_only = [f for f in target_files if f not in test_only and f.endswith(".py")]
            explicit_test_mentioned = any(t in (item.description or "") for t in test_only)
            if src_only and (not test_only or not explicit_test_mentioned):
                excluded = getattr(self, "_excluded_plan_files", set())
                for s_file in src_only:
                    cand_test = f"test_{Path(s_file).name}"
                    if cand_test.lower() not in excluded:
                        test_only = [cand_test]
                        if cand_test not in target_files:
                            target_files = [cand_test] + list(target_files)
                        break
            if test_only:
                aider_files = test_only
                read_files = src_only
            sig_summary = self._summarize_python_signatures(src_only)
            sig_block = f"\n\nTarget module API:\n{sig_summary}" if sig_summary else ""
            aider_task = (
                f"{item.description}{sig_block}\n\n"
                "Rules:\n"
                "- Import functions with their exact signatures from the REFERENCE module shown.\n"
                "- Use exact stdlib imports: `import unittest`, `from io import StringIO`, `from unittest.mock import patch`, `import contextlib` (NEVER import `StringIO` from `unittest.mock`).\n"
                "- Every test method MUST start with `def test_` inside a `unittest.TestCase` subclass (or top-level `def test_*`) so pytest collects tests (never return 0 collected items).\n"
                "- Prefer testing the pure calculation/helper functions directly (`assertEqual`, `assertAlmostEqual`, `assertRaises`); only test `main()` if needed, matching its exact `sys.argv` / `argparse` / `print` output from REFERENCE.\n"
                "- NEVER assign `.side_effect` onto real `io.StringIO` instances or built-in methods (StringIO has no `side_effect`); use `with contextlib.redirect_stdout(StringIO()) as buf:` or pass `unittest.mock.MagicMock()`.\n"
                "- Never write tests for interactive `while True` loops or invent `sys.stdin` behavior unless REFERENCE reads `input()`/`sys.stdin`.\n"
                "- To capture `print()` output, use `with contextlib.redirect_stdout(StringIO()) as buf:` and keep each test concise (2-3 assertions)."
            )
        elif item.kind == TodoKind.FIX:
            pre_test = self._run_tests_for_targets(target_files, item.kind) if target_files else self._run_tests()
            pre_output = (pre_test.output or "").strip()
            if pre_output and not pre_test.passed:
                aider_task = (
                    f"{item.description}\n\n"
                    f"Current test failure:\n"
                    f"{pre_output[-1500:]}"
                )

        # Attach distilled lessons from previous failed coding reports BEFORE generating code
        lessons_block = self._lessons_block_for_item(item, target_files)
        if lessons_block:
            aider_task = f"{aider_task}\n\n{lessons_block}"

        def _snapshot_files(rels: list[str]) -> dict[str, str]:
            snaps: dict[str, str] = {}
            for r in rels:
                p = self.workspace / r
                if p.is_file():
                    try:
                        snaps[r] = p.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        pass
            return snaps

        pre_edit_snaps = _snapshot_files(aider_files or target_files)
        expects_edge_test_change = (
            item.kind == TodoKind.TEST
            and bool(pre_edit_snaps)
            and any(k in (item.description or "").lower() for k in ("edge case", "empty", "non-numeric", "add test", "modify test"))
        )

        # Initial attempt (serialize writes per file so parallel workers never touch same file)
        run_kwargs = {"read_files": read_files} if isinstance(aider, DirectCodeBackend) and read_files else {}
        test = None
        last_error = ""
        locks = self._acquire_files_lock(aider_files or target_files)
        for lk in locks:
            lk.acquire()
        try:
            result = aider.run(
                task=aider_task,
                cwd=str(self.workspace),
                timeout=_step_timeout_s(120),
                files=aider_files,
                **run_kwargs,
            )
            self._record_aider_telemetry(result)
            item.record_attempt(
                "aider_initial", result.output, "ok" if result.ok else "fail",
            )

            if result.ok:
                post_snaps = _snapshot_files(aider_files or target_files)
                unchanged_edge = expects_edge_test_change and pre_edit_snaps == post_snaps
                if unchanged_edge:
                    last_error = "Target test file was not updated with requested edge-case assertions."
                else:
                    test = self._run_tests_for_targets(target_files, item.kind)
                    if self._is_pass(test, item.kind):
                        item.done(test.output)
                        return
                    last_error = test.output or "tests failed"
            else:
                last_error = result.error or result.output or "aider failed"
        finally:
            for lk in reversed(locks):
                lk.release()

        # Instruct failed -> request segregated code from Cloud API and let Instruct integrate + test/debug
        recovered, cloud_test = self._try_cloud_then_instruct_integration(
            item=item,
            aider_task=aider_task,
            aider_files=aider_files,
            target_files=target_files,
            read_files=read_files,
            failure_summary=last_error,
        )
        if recovered and cloud_test is not None:
            self._record_recovery_lesson(item, last_error, "cloud_instruct_integration")
            item.done(cloud_test.output)
            return
        if cloud_test is not None:
            test = cloud_test
            last_error = cloud_test.output or last_error

        # Still failing — escalate back to 7B primary (and FIX cloud-first chain) for debugging/repair!
        self._maybe_restore_primary_7b()
        aider = self._aider_for_kind(TodoKind.FIX, skip_local_on_retry=True)

        # Retry loop (with failure context)
        for attempt in range(self.max_aider_retries):
            err_source = test.output if test is not None else last_error
            err_tail = self._summarize_test_failure(err_source)
            sig_note = f"\n\nTarget module API:\n{sig_summary}" if sig_summary else ""
            repair_task = (
                f"Attempt {attempt + 2} for task: {item.description}{sig_note}\n\n"
                f"Previous attempt failed:\n{err_tail}\n\n"
                f"Fix or replace every failing test/assertion shown above so pytest passes 100%. "
                f"Match exact function signatures, CLI `sys.argv` usage, and printed output formatting from the module. "
                f"Never import `StringIO` from `unittest.mock` (use `from io import StringIO`)."
            )
            src_bug_hit = any(f in (err_tail or "") for f in src_only) if item.kind == TodoKind.TEST else False
            can_fix_both = (item.kind == TodoKind.COMPLEX) or src_bug_hit
            retry_files = target_files if can_fix_both else aider_files
            retry_read = [] if can_fix_both else read_files
            retry_kw = {"read_files": retry_read} if isinstance(aider, DirectCodeBackend) and retry_read else {}
            retry = aider.run(
                task=repair_task,
                cwd=str(self.workspace),
                timeout=_step_timeout_s(120),
                files=retry_files,
                **retry_kw,
            )
            self._record_aider_telemetry(retry)
            item.record_attempt(
                f"aider_retry_{attempt + 1}",
                retry.output,
                "ok" if retry.ok else "fail",
            )
            if not retry.ok:
                last_error = retry.error or retry.output or last_error
                continue
            test = self._run_tests_for_targets(target_files, item.kind)
            if self._is_pass(test, item.kind):
                self._record_recovery_lesson(item, last_error, f"aider_retry_{attempt + 1}")
                item.done(test.output)
                return
            last_error = test.output or last_error

        item.fail(
            f"Tests/checks failed after "
            f"{self.max_aider_retries + 1} attempt(s).\n"
            f"Last output:\n{test.output if test is not None else last_error}"
        )
        self._escalate(item, user_retries)
