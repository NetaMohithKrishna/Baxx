"""Agent executor — walks a TodoList and executes each item.

For INFO items:       uses LLM to answer, no files touched.
For ASK_USER items:   prompts user for input.
For CODE/TEST/FIX:    aider edits -> pytest -> retry once if needed -> escalate.

Public API:
    AgentExecutor(workspace, ...).run(todo_list) -> ExecutionResult

Safety:
    - max_total_seconds (default 300) prevents runaway loops
    - max_aider_retries (default 1) caps repair attempts before escalation
    - dry_run=True short-circuits code/test items (for testing)
    - interactive=False skips user prompts, marks items needs_user
"""

from __future__ import annotations

import logging
import shlex
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .aider_backend import AiderBackend
from .test_runner import TestRunner
from .todo import TodoItem, TodoKind, TodoList, TodoStatus

logger = logging.getLogger(__name__)


DEFAULT_TEST_COMMAND = f"{sys.executable} -m pytest -v"
_MAX_USER_RETRIES = 3


@dataclass
class ExecutionResult:
    source_prompt: str
    items: list[TodoItem]
    success: bool
    elapsed_seconds: float
    summary: str
    aborted: bool = False

    def to_dict(self) -> dict:
        return {
            "source_prompt": self.source_prompt,
            "success": self.success,
            "aborted": self.aborted,
            "elapsed_seconds": self.elapsed_seconds,
            "summary": self.summary,
            "items": [i.to_dict() for i in self.items],
        }

    def format_human(self) -> str:
        icons = {
            TodoStatus.DONE: "✓",
            TodoStatus.SKIPPED: "-",
            TodoStatus.FAILED: "✗",
            TodoStatus.NEEDS_USER: "?",
            TodoStatus.ESCALATED: "!",
            TodoStatus.PENDING: " ",
            TodoStatus.IN_PROGRESS: "…",
        }
        lines = [
            f"Plan: {self.source_prompt}",
            f"Result: {'SUCCESS' if self.success else 'FAILED'}"
            + (" (aborted)" if self.aborted else ""),
            f"Elapsed: {self.elapsed_seconds:.1f}s",
            f"Summary: {self.summary}",
            "",
        ]
        for item in self.items:
            icon = icons.get(item.status, "?")
            lines.append(
                f"  [{icon}] {item.id}. {item.description}  "
                f"({item.status.value})"
            )
            if item.error:
                err_txt = item.error.strip()
                snippet = err_txt if len(err_txt) <= 280 else ("…" + err_txt[-280:])
                lines.append(f"      error: {snippet}")
        return "\n".join(lines)


class AgentExecutor:
    def __init__(
        self,
        workspace: str | Path,
        test_command: str = DEFAULT_TEST_COMMAND,
        max_aider_retries: int = 1,
        max_total_seconds: int = 300,
        interactive: bool = True,
        dry_run: bool = False,
        aider: AiderBackend | None = None,
        tester: TestRunner | None = None,
        chain_coding: str = "coding",
        chain_fix: str = "fix",
    ):
        self.workspace = Path(workspace).resolve()
        if not self.workspace.is_dir():
            raise ValueError(f"Workspace not found: {self.workspace}")

        self.aider = aider or AiderBackend()
        self.tester = tester or TestRunner(default_timeout=60)
        self._llm = None
        self.chain_coding = chain_coding
        self.chain_fix = chain_fix

        self.test_command = test_command
        self.max_aider_retries = max_aider_retries
        self.max_total_seconds = max_total_seconds
        self.interactive = interactive
        self.dry_run = dry_run

    def _get_llm(self):
        if self._llm is None:
            from core.llm import LLM
            self._llm = LLM()
        return self._llm

    # ------------------------------------------------------------------
    # Public entry
    # ------------------------------------------------------------------

    def run(self, todo_list: TodoList) -> ExecutionResult:
        if not todo_list.items:
            raise ValueError("TodoList has no items")

        start = time.time()
        aborted = False

        for item in todo_list.items:
            if time.time() - start > self.max_total_seconds:
                logger.warning(
                    "Executor exceeded max_total_seconds=%s; skipping remaining",
                    self.max_total_seconds,
                )
                self._skip_remaining(todo_list)
                aborted = True
                break

            self._execute_item(item)

            if item.status == TodoStatus.NEEDS_USER and self.interactive:
                if not self._confirm_continue(item):
                    self._skip_remaining(todo_list)
                    aborted = True
                    break

        elapsed = time.time() - start
        success = all(
            i.status in (TodoStatus.DONE, TodoStatus.SKIPPED)
            for i in todo_list.items
        )

        return ExecutionResult(
            source_prompt=todo_list.source_prompt,
            items=todo_list.items,
            success=success,
            elapsed_seconds=elapsed,
            summary=todo_list.summary(),
            aborted=aborted,
        )

    # ------------------------------------------------------------------
    # Per-item dispatch
    # ------------------------------------------------------------------

    def _execute_item(self, item: TodoItem) -> None:
        item.start()
        try:
            if item.kind == TodoKind.INFO:
                self._execute_info(item)
            elif item.kind == TodoKind.ASK_USER:
                self._execute_ask_user(item)
            elif item.kind == TodoKind.TEST:
                self._execute_test(item)
            elif item.kind == TodoKind.COMPLEX:
                self._execute_complex_coding(item)
            else:
                self._execute_coding(item)
        except KeyboardInterrupt:
            item.needs_user("Interrupted by user")
        except Exception as exc:
            logger.exception("Item %s raised: %s", item.id, exc)
            item.fail(f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------
    # INFO
    # ------------------------------------------------------------------

    def _execute_info(self, item: TodoItem) -> None:
        try:
            answer = self._get_llm().generate(
                f"Answer concisely and accurately:\n\n{item.description}",
                max_tokens=400,
            )
        except Exception as exc:
            item.fail(f"LLM error: {exc}")
            return
        item.done(answer)

    # ------------------------------------------------------------------
    # ASK_USER
    # ------------------------------------------------------------------

    def _execute_ask_user(self, item: TodoItem) -> None:
        if not self.interactive:
            item.needs_user(item.description)
            return
        print(f"\n[Q] {item.description}")
        try:
            reply = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            item.needs_user(item.description)
            return
        if not reply:
            item.needs_user(item.description)
            return
        item.done(reply)

    # ------------------------------------------------------------------
    # CODE / TEST / FIX
    # ------------------------------------------------------------------

    def _extract_target_files(
        self,
        description: str,
        kind: TodoKind | None = None,
    ) -> list[str]:
        """Find source/test paths mentioned in the description (including new
        files not yet created); include workspace context only when modifying
        existing files or writing tests; fall back to all *.py files.
        """
        import re as _re
        names = _re.findall(
            r"[A-Za-z0-9_./-]+\.(?:py|js|ts|jsx|tsx|html|css|sh|c|cpp|h|rs|go)\b",
            description or "",
        )
        valid: list[str] = []
        for n in names:
            clean = n.lstrip("/")
            if not clean:
                continue
            try:
                resolved = (self.workspace / clean).resolve()
                resolved.relative_to(self.workspace)
            except ValueError:
                continue
            if clean not in valid:
                valid.append(clean)

        if valid:
            is_test_task = (
                kind == TodoKind.TEST
                or any(
                    Path(v).name.startswith("test_") or v.endswith("_test.py")
                    for v in valid
                )
            )
            has_existing = any((self.workspace / v).exists() for v in valid)

            if is_test_task:
                # Prefer matching module under test (e.g. test_snake_game.py -> snake_game.py)
                matched_mods: list[str] = []
                for v in list(valid):
                    bn = Path(v).name
                    stem = bn[5:-3] if bn.startswith("test_") and bn.endswith(".py") else (bn[:-8] if bn.endswith("_test.py") else "")
                    if stem:
                        cand_mod = f"{stem}.py"
                        if (self.workspace / cand_mod).is_file() and cand_mod not in valid:
                            matched_mods.append(cand_mod)
                if matched_mods:
                    valid.extend(matched_mods)
                else:
                    for pattern in ("test_*.py", "*.py"):
                        for f in sorted(self.workspace.glob(pattern)):
                            if f.name not in valid:
                                valid.append(f.name)
            elif has_existing or kind in (TodoKind.FIX, TodoKind.COMPLEX):
                # Editing existing code: attach test files for verification context.
                for f in sorted(self.workspace.glob("test_*.py")):
                    if f.name not in valid:
                        valid.append(f.name)
            # Brand-new standalone module (e.g. baxx.py): do NOT pull unrelated
            # workspace files (like game.py) or the local model merges them.
            return valid[:8]

        # Fallback: all .py files in workspace root
        fallback = []
        for f in sorted(self.workspace.glob("*.py")):
            fallback.append(f.name)
            if len(fallback) >= 8:
                break
        return fallback

    @staticmethod
    def _record_aider_telemetry(result) -> None:
        from core.telemetry import telemetry
        cur = telemetry.get_current()
        if cur is None:
            return
        data = getattr(result, "data", None) or {}
        provider = data.get("provider")
        model = data.get("model")
        if provider and model:
            mode = "local" if str(provider).startswith("local") else "cloud"
            cur.record_ai_usage(mode, str(provider), str(model))

    def _aider_for_kind(self, kind: TodoKind) -> AiderBackend:
        """Choose chain based on item kind.

        fix  -> cloud-first chain (local 7B can't reason about failures)
        code/test -> local-first chain (fast, free, works for additive)
        """
        chain = self.chain_fix if kind == TodoKind.FIX else self.chain_coding
        return AiderBackend(chain=chain)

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

        result = self._run_tests()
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

        files = self._extract_target_files(item.description, kind=item.kind)
        logger.info("complex handoff, target files: %s", files)

        # ---- Stage 1: local scaffold ----
        aider_local = self._aider_for_kind(TodoKind.CODE)  # coding chain
        scaffold_task = (
            f"{item.description}\n\n"
            "PRODUCE STRUCTURAL DRAFT ONLY:\n"
            "- Function/class signatures\n"
            "- Docstrings\n"
            "- Import statements\n"
            "- TODO comments for implementation\n"
            "- 'return None' or 'pass' for stubs\n"
            "Do NOT implement the algorithm logic.\n"
        )
        scaffold = aider_local.run(
            task=scaffold_task,
            cwd=str(self.workspace),
            timeout=120,
            files=files,
        )
        self._record_aider_telemetry(scaffold)
        item.record_attempt(
            "local_scaffold", scaffold.output,
            "ok" if scaffold.ok else "fail",
        )

        if not scaffold.ok:
            logger.warning("local scaffold failed: %s", scaffold.error)
            # Fall back to single-stage cloud (regular coding flow)
            self._execute_coding(item)
            return

        # ---- Decide: does this need cloud? ----
        needs_cloud = self._has_unresolved_todos(files)
        if not needs_cloud:
            # Local actually completed it — just verify
            test = self._run_tests()
            if self._is_pass(test, item.kind):
                item.done("local completed full implementation")
                return
            logger.info("local completed but tests fail; escalating to cloud")

        # ---- Stage 2: cloud completes ----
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
            timeout=120,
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

        # Chain-aware aider: fix tasks use cloud-first, others local-first
        aider = self._aider_for_kind(item.kind)

        # FIX items get test failure context: run the test, capture
        # the failure, and pass it as part of the aider task. Without
        # this, aider receives only "Fix bug in X" which is too vague.
        aider_task = item.description
        if item.kind == TodoKind.CODE and any(f.endswith(".py") for f in self._extract_target_files(item.description, kind=item.kind)):
            low_desc = (item.description or "").lower()
            if "pygame" not in low_desc and "flask" not in low_desc and "fastapi" not in low_desc:
                aider_task = (
                    f"{item.description}\n\n"
                    "Use Python standard library only (no pygame or uninstalled third-party packages), "
                    "and guard interactive loops under `if __name__ == '__main__':` so unit tests can import cleanly."
                )
        if item.kind == TodoKind.FIX:
            pre_test = self._run_tests()
            pre_output = (pre_test.output or "").strip()
            if pre_output:
                aider_task = (
                    f"{item.description}\n\n"
                    f"Current test failure:\n"
                    f"{pre_output[-1500:]}"
                )

        target_files = self._extract_target_files(item.description, kind=item.kind)
        logger.info("aider target files: %s", target_files)

        # Initial attempt
        result = aider.run(
            task=aider_task,
            cwd=str(self.workspace),
            timeout=120,
            files=target_files,
        )
        self._record_aider_telemetry(result)
        item.record_attempt(
            "aider_initial", result.output, "ok" if result.ok else "fail",
        )

        if not result.ok:
            item.fail(result.error or "aider failed")
            self._escalate(item, user_retries)
            return

        test = self._run_tests_for_targets(target_files, item.kind)
        if self._is_pass(test, item.kind):
            item.done(test.output)
            return

        # Test failure — switch to FIX chain (cloud-first).
        # Retry with skip_local_on_retry so we don't fall back to the
        # same model that already produced the wrong answer.
        from .aider_backend import AiderBackend as _AB
        aider = _AB(chain=self.chain_fix, skip_local_on_retry=True)

        # Retry loop (with failure context)
        for attempt in range(self.max_aider_retries):
            repair_task = (
                f"Attempt {attempt + 2} for task: {item.description}\n\n"
                f"Previous attempt failed:\n{test.output}\n\n"
                f"Fix the implementation so tests pass."
            )
            retry = aider.run(
                task=repair_task,
                cwd=str(self.workspace),
                timeout=120,
                files=target_files,
            )
            self._record_aider_telemetry(retry)
            item.record_attempt(
                f"aider_retry_{attempt + 1}",
                retry.output,
                "ok" if retry.ok else "fail",
            )
            if not retry.ok:
                continue
            test = self._run_tests_for_targets(target_files, item.kind)
            if self._is_pass(test, item.kind):
                item.done(test.output)
                return

        item.fail(
            f"Tests failed after "
            f"{self.max_aider_retries + 1} attempt(s).\n"
            f"Last output:\n{test.output}"
        )
        self._escalate(item, user_retries)

    def _run_tests_for_targets(self, target_files: list[str], kind: TodoKind):
        """Scope default pytest to matching target tests so unrelated broken fixtures don't fail new tasks."""
        if self.test_command != DEFAULT_TEST_COMMAND or not target_files:
            return self._run_tests()

        def _is_test_name(rel: str) -> bool:
            name = Path(rel).name
            return name.startswith("test_") or name.endswith("_test.py")

        matched_tests: list[str] = []
        for f in target_files:
            if _is_test_name(f) and (self.workspace / f).is_file() and f not in matched_tests:
                matched_tests.append(f)
            elif f.endswith(".py") and not _is_test_name(f):
                cand_test = f"test_{Path(f).name}"
                if (self.workspace / cand_test).is_file() and cand_test not in matched_tests:
                    matched_tests.append(cand_test)

        if matched_tests:
            quoted = " ".join(shlex.quote(t) for t in matched_tests)
            return self.tester.run(
                command=f"{sys.executable} -m pytest -v {quoted}",
                cwd=str(self.workspace),
                timeout=60,
            )

        if kind == TodoKind.CODE:
            existing_py = [
                f for f in target_files
                if f.endswith(".py") and not _is_test_name(f) and (self.workspace / f).is_file()
            ]
            if existing_py:
                quoted_py = " ".join(shlex.quote(f) for f in existing_py)
                return self.tester.run(
                    command=f"{sys.executable} -m py_compile {quoted_py}",
                    cwd=str(self.workspace),
                    timeout=30,
                )
            from .test_runner import TestResult
            return TestResult(passed=True, command="noop", output="Non-Python artifact created.", returncode=0)

        return self._run_tests()

    def _run_tests(self):
        return self.tester.run(
            command=self.test_command,
            cwd=str(self.workspace),
            timeout=60,
        )

    @staticmethod
    def _is_pass(test, kind: TodoKind) -> bool:
        if test.timed_out:
            return False
        if test.passed:
            return True
        # pytest exit 5 = no tests collected
        if test.returncode == 5:
            return kind != TodoKind.TEST  # TEST items must find tests
        lower = (test.output or "").lower()
        if "no tests ran" in lower or "collected 0 items" in lower:
            return kind != TodoKind.TEST
        return False

    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------

    def _escalate(self, item: TodoItem, user_retries: int) -> None:
        if not self.interactive:
            item.needs_user(item.error or "failed")
            return

        print(f"\n[!] Task {item.id} failed: {item.description}")
        print(f"    {item.error or '(no error message)'}")
        print()
        print("  [r] Retry")
        print("  [s] Skip this item")
        print("  [a] Abort plan")
        print("  [q] Quit")

        try:
            choice = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            item.needs_user(item.error or "interrupted")
            return

        if choice == "r":
            self._execute_coding(item, user_retries + 1)
        elif choice == "s":
            item.status = TodoStatus.SKIPPED
        elif choice == "a":
            item.needs_user("aborted")
        elif choice == "q":
            item.needs_user("user quit")
        else:
            item.needs_user(item.error or "unhandled")

    def _confirm_continue(self, item: TodoItem) -> bool:
        try:
            choice = input(
                f"\nTask {item.id} needs input. "
                f"Continue? [c]ontinue / [s]top: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return choice in ("c", "continue", "y", "yes")

    def _skip_remaining(self, todo_list: TodoList) -> None:
        for item in todo_list.items:
            if item.status == TodoStatus.PENDING:
                item.status = TodoStatus.SKIPPED
