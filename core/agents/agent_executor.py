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
import os
import re
import shlex
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .aider_backend import AiderBackend
from .direct_backend import DirectCodeBackend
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
    report_id: str | None = None
    report_path: str | None = None

    def to_dict(self) -> dict:
        return {
            "source_prompt": self.source_prompt,
            "success": self.success,
            "aborted": self.aborted,
            "elapsed_seconds": self.elapsed_seconds,
            "summary": self.summary,
            "items": [i.to_dict() for i in self.items],
            "report_id": self.report_id,
            "report_path": self.report_path,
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
        ]
        if self.report_id:
            lines.append(f"Report: {self.report_id} ({self.report_path})")
        lines.append("")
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
        max_workers: int = 1,
        runtime: Any = None,
        use_worker_instruct: bool = True,
        baxx: Any = None,
        report_manager: Any = None,
        cloud_code_fetcher: Any = None,
        lessons_store: Any = None,
        checkpoint_dir: str | Path | None = None,
    ):
        self.workspace = Path(workspace).resolve()
        if not self.workspace.is_dir():
            raise ValueError(f"Workspace not found: {self.workspace}")

        self._custom_aider = aider
        self.aider = aider or DirectCodeBackend()
        self.tester = tester or TestRunner(default_timeout=60)
        self._llm = None
        self.chain_coding = chain_coding
        self.chain_fix = chain_fix

        self.test_command = test_command
        self.max_aider_retries = max_aider_retries
        self.max_total_seconds = max_total_seconds
        self.interactive = interactive
        self.dry_run = dry_run
        self.max_workers = max(1, int(max_workers or 1))
        self.runtime = runtime
        self.use_worker_instruct = bool(use_worker_instruct)
        self.baxx = baxx
        self.report_manager = report_manager
        self.cloud_code_fetcher = cloud_code_fetcher
        self.lessons_store = lessons_store
        self.checkpoint_dir = Path(checkpoint_dir) if checkpoint_dir else None
        self.task_state: Any = None
        self._file_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._rt_lock = threading.Lock()
        self._active_plan_files: list[str] = []
        self._excluded_plan_files: set[str] = set()

    def _get_llm(self):
        if self._llm is None:
            from core.llm import LLM
            self._llm = LLM()
        return self._llm

    # ------------------------------------------------------------------
    # Public entry
    # ------------------------------------------------------------------

    def _resolve_item_files(self, item: TodoItem) -> set[str]:
        explicit = getattr(item, "files", None) or []
        names = list(explicit) + self._extract_target_files(
            item.description,
            kind=item.kind,
            explicit_files=explicit,
        )
        return {n for n in names if n}

    def _build_dependency_map(self, items: list[TodoItem]) -> dict[int, set[int]]:
        deps: dict[int, set[int]] = {}
        item_files = {it.id: self._resolve_item_files(it) for it in items}
        for idx, it in enumerate(items):
            d = set(getattr(it, "depends_on", None) or ())
            if not d:
                if it.kind in (TodoKind.TEST, TodoKind.FIX):
                    for prev in items[:idx]:
                        if prev.kind in (TodoKind.CODE, TodoKind.COMPLEX, TodoKind.FIX):
                            d.add(prev.id)
                for prev in items[:idx]:
                    if item_files[it.id] and (item_files[it.id] & item_files[prev.id]):
                        d.add(prev.id)
            d.discard(it.id)
            deps[it.id] = d
        return deps

    def _select_parallel_wave(self, ready: list[TodoItem]) -> list[TodoItem]:
        """Select a conflict-free wave of ready items that can safely run concurrently."""
        if len(ready) <= 1 or self.max_workers <= 1:
            return ready[:1]

        first = ready[0]
        if first.kind in (TodoKind.ASK_USER, TodoKind.COMPLEX, TodoKind.FIX):
            return [first]
        if first.kind == TodoKind.TEST and not self._needs_test_authoring(first.description):
            return [first]

        wave: list[TodoItem] = [first]
        used_files = set(self._resolve_item_files(first))
        for cand in ready[1:]:
            if len(wave) >= self.max_workers:
                break
            if cand.kind in (TodoKind.ASK_USER, TodoKind.COMPLEX, TodoKind.FIX):
                continue
            if cand.kind == TodoKind.TEST and not self._needs_test_authoring(cand.description):
                continue
            cfiles = self._resolve_item_files(cand)
            # Only parallelize coding/test-authoring items if both have explicit disjoint target files,
            # or pure INFO items which do not mutate workspace files.
            if cand.kind != TodoKind.INFO and (not cfiles or (cfiles & used_files)):
                continue
            if wave[0].kind != TodoKind.INFO and cand.kind != TodoKind.INFO and not used_files:
                continue
            wave.append(cand)
            used_files |= cfiles
        return wave

    def _acquire_files_lock(self, files: list[str]):
        """Return ordered per-file locks to avoid concurrent writes to the same file."""
        locks: list[threading.Lock] = []
        with self._locks_guard:
            for rel in sorted(set(files)):
                lk = self._file_locks.get(rel)
                if lk is None:
                    lk = threading.Lock()
                    self._file_locks[rel] = lk
                locks.append(lk)
        return locks

    def _maybe_enter_worker_instruct(self, todo_list: TodoList) -> bool:
        if self.dry_run or self.runtime is None or not self.use_worker_instruct:
            return False
        has_worker_tasks = any(
            it.kind in (TodoKind.CODE, TodoKind.TEST, TodoKind.COMPLEX)
            for it in todo_list.items
        )
        if not has_worker_tasks:
            return False
        switch_fn = getattr(self.runtime, "switch_to_worker_instruct", None)
        if not callable(switch_fn):
            return False
        try:
            with self._rt_lock:
                return bool(switch_fn(slots=min(self.max_workers, 3)))
        except Exception as exc:
            logger.debug("Worker instruct swap skipped: %s", exc)
            return False

    def _maybe_restore_primary_7b(self) -> None:
        if self.runtime is None:
            return
        restore_fn = getattr(self.runtime, "restore_primary_model", None)
        if callable(restore_fn):
            try:
                with self._rt_lock:
                    restore_fn()
            except Exception as exc:
                logger.debug("Primary 7B restore skipped: %s", exc)

    def _init_task_state(self, todo_list: TodoList) -> Any:
        """Initialize or resume atomic TaskState checkpointing when checkpoint_dir is set."""
        if self.checkpoint_dir is None or self.dry_run:
            return None
        from core.task_state import TaskState, TaskStateScopeError

        ap = getattr(self.baxx, "account_paths", None) if self.baxx is not None else None
        cur_scope = {
            "account_id": str(getattr(ap, "account_id", "") or "account_1"),
            "workspace_root": str(self.workspace),
            "privacy_level": str(os.environ.get("BAXX_PRIVACY_LEVEL", "local_only")),
        }
        state_path = self.checkpoint_dir / "task_state.json"
        if state_path.is_file():
            try:
                ts = TaskState.load(
                    state_path,
                    artifacts_dir=self.checkpoint_dir / "artifacts",
                    expected_scope=cur_scope,
                )
            except TaskStateScopeError:
                raise
            except (OSError, ValueError, KeyError, TypeError):
                ts = TaskState(
                    state_path,
                    goal=todo_list.source_prompt,
                    artifacts_dir=self.checkpoint_dir / "artifacts",
                    scope=cur_scope,
                )
        else:
            ts = TaskState(
                state_path,
                goal=todo_list.source_prompt,
                artifacts_dir=self.checkpoint_dir / "artifacts",
                scope=cur_scope,
            )

        existing_ids = {s.step_id: s for s in ts.steps}
        for it in todo_list.items:
            sid = str(it.id)
            if sid in existing_ids:
                if existing_ids[sid].status == "done" and it.status == TodoStatus.PENDING:
                    it.status = TodoStatus.DONE
            else:
                ts.add_step(sid, str(it.description), max_retries=max(1, int(self.max_aider_retries or 2)))
        ts.save()
        self.task_state = ts
        return ts

    def _checkpoint_wave(self, wave: list[TodoItem]) -> None:
        ts = getattr(self, "task_state", None)
        if ts is None:
            return
        by_sid = {s.step_id: s for s in ts.steps}
        for it in wave:
            step = by_sid.get(str(it.id))
            if step is None:
                continue
            if it.status == TodoStatus.DONE:
                step.status = "done"
            elif it.status == TodoStatus.SKIPPED:
                step.status = "done"
            elif it.status == TodoStatus.NEEDS_USER:
                step.status = "blocked"
            elif it.status == TodoStatus.FAILED:
                step.status = "failed"
            else:
                step.status = "pending"
            step.updated_at = time.time()
            detail = str(getattr(it, "final_output", "") or getattr(it, "error", "") or "")
            if len(detail) > 200:
                ref = ts.record_artifact(f"item_{it.id}", detail, tag=f"{it.status}: {str(it.description)[:60]}")
                if ref.artifact_id not in step.artifact_ids:
                    step.artifact_ids.append(ref.artifact_id)
        ts.save()

    @staticmethod
    def continue_coding_output(
        generate_fn: Any,
        prompt: str,
        *,
        fmt: str = "markdown",
        max_continuations: int = 3,
    ) -> Any:
        """Bounded continuation-anchor helper for long coding/markdown outputs."""
        from core.continuation import generate_with_continuation

        return generate_with_continuation(
            generate_fn,
            prompt,
            fmt=fmt,
            max_continuations=max_continuations,
        )

    def run(self, todo_list: TodoList) -> ExecutionResult:
        if not todo_list.items:
            raise ValueError("TodoList has no items")

        start = time.time()
        aborted = False
        prev_plan_files = list(getattr(self, "_active_plan_files", []))
        prev_excluded = set(getattr(self, "_excluded_plan_files", set()))
        from .decomposer import TaskDecomposer as _TD
        self._excluded_plan_files = _TD._extract_excluded_files(todo_list.source_prompt)
        self._active_plan_files = self._collect_plan_filenames(todo_list)
        self._init_task_state(todo_list)
        switched_worker = self._maybe_enter_worker_instruct(todo_list)
        deps_map = self._build_dependency_map(todo_list.items)
        by_id = {it.id: it for it in todo_list.items}

        try:
            while True:
                pending = [i for i in todo_list.items if i.status == TodoStatus.PENDING]
                if not pending:
                    break
                if time.time() - start > self.max_total_seconds:
                    logger.warning(
                        "Executor exceeded max_total_seconds=%s; skipping remaining",
                        self.max_total_seconds,
                    )
                    self._skip_remaining(todo_list)
                    aborted = True
                    break

                ready = []
                for it in pending:
                    dep_ids = deps_map.get(it.id, set())
                    if all(
                        by_id[d].status in (TodoStatus.DONE, TodoStatus.SKIPPED)
                        for d in dep_ids if d in by_id
                    ):
                        ready.append(it)

                if not ready:
                    # Remaining items depend on failed/aborted predecessors -> skip cleanly
                    self._skip_remaining(todo_list)
                    break

                wave = self._select_parallel_wave(ready)
                if len(wave) == 1:
                    self._execute_item(wave[0])
                else:
                    logger.info("Executing parallel coding wave (%d items)", len(wave))
                    with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                        list(pool.map(self._execute_item, wave))

                self._checkpoint_wave(wave)

                for it in wave:
                    if it.status == TodoStatus.NEEDS_USER and self.interactive:
                        if not self._confirm_continue(it):
                            self._skip_remaining(todo_list)
                            aborted = True
                            break
                if aborted:
                    break
        finally:
            self._active_plan_files = prev_plan_files
            self._excluded_plan_files = prev_excluded
            if switched_worker or (
                self.runtime is not None
                and callable(getattr(self.runtime, "is_using_worker_model", None))
                and self.runtime.is_using_worker_model()
            ):
                self._maybe_restore_primary_7b()

        elapsed = time.time() - start
        success = all(
            i.status in (TodoStatus.DONE, TodoStatus.SKIPPED)
            for i in todo_list.items
        )
        report_id: str | None = None
        report_path: str | None = None
        if not success and not self.dry_run:
            report_id, report_path = self._stash_failure_report(todo_list, elapsed)

        return ExecutionResult(
            source_prompt=todo_list.source_prompt,
            items=todo_list.items,
            success=success,
            elapsed_seconds=elapsed,
            summary=todo_list.summary(),
            aborted=aborted,
            report_id=report_id,
            report_path=report_path,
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

    def _extract_filenames_from_text(self, text: str) -> list[str]:
        """Extract validated workspace-relative code/test filenames from text."""
        import re as _re
        out: list[str] = []
        for n in _re.findall(
            r"[A-Za-z0-9_./-]+\.(?:py|js|ts|jsx|tsx|html|css|sh|c|cpp|h|rs|go)\b",
            text or "",
        ):
            clean = n.lstrip("/")
            if not clean:
                continue
            try:
                resolved = (self.workspace / clean).resolve()
                resolved.relative_to(self.workspace)
            except ValueError:
                continue
            if clean not in out:
                out.append(clean)
        return out

    def _collect_plan_filenames(self, todo_list: TodoList) -> list[str]:
        """Collect all explicitly scoped filenames across the TodoList and source prompt."""
        excluded = getattr(self, "_excluded_plan_files", set())
        out: list[str] = []
        for fn in self._extract_filenames_from_text(todo_list.source_prompt):
            if fn.lower() in excluded or Path(fn).name.lower() in excluded:
                continue
            if fn not in out:
                out.append(fn)
        for it in todo_list.items:
            for fn in list(getattr(it, "files", None) or ()) + self._extract_filenames_from_text(it.description):
                clean = str(fn or "").lstrip("/")
                if clean and clean.lower() not in excluded and Path(clean).name.lower() not in excluded and clean not in out:
                    out.append(clean)
        return out

    def _extract_target_files(
        self,
        description: str,
        kind: TodoKind | None = None,
        explicit_files: list[str] | None = None,
    ) -> list[str]:
        """Find source/test paths mentioned in the description or explicit_files;
        include workspace context only when modifying existing files or writing tests.
        """
        excluded = getattr(self, "_excluded_plan_files", set())
        names = list(explicit_files or []) + self._extract_filenames_from_text(description or "")
        valid: list[str] = []
        for n in names:
            clean = n.lstrip("/")
            if not clean:
                continue
            if clean.lower() in excluded or Path(clean).name.lower() in excluded:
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
                has_explicit_src = any(
                    not Path(v).name.startswith("test_") and not v.endswith("_test.py")
                    for v in valid
                )
                matched_mods: list[str] = []
                for v in list(valid):
                    bn = Path(v).name
                    stem = bn[5:-3] if bn.startswith("test_") and bn.endswith(".py") else (bn[:-8] if bn.endswith("_test.py") else "")
                    if stem:
                        cand_mod = f"{stem}.py"
                        if (self.workspace / cand_mod).is_file():
                            matched_mods.append(cand_mod)
                            if cand_mod not in valid:
                                valid.append(cand_mod)
                if not matched_mods and not has_explicit_src:
                    for pattern in ("test_*.py", "*.py"):
                        for f in sorted(self.workspace.glob(pattern)):
                            if f.name not in valid:
                                valid.append(f.name)
            elif has_existing or kind in (TodoKind.FIX, TodoKind.COMPLEX):
                # Editing existing code: attach ONLY relevant test files (matching target stem or importing target module),
                # so unrelated broken workspace tests (e.g. test_utils.py) don't block changes to stats_cli.py.
                stems = {Path(v).stem for v in valid if not Path(v).name.startswith("test_") and not v.endswith("_test.py")}
                for f in sorted(self.workspace.glob("test_*.py")):
                    if f.name in valid:
                        continue
                    f_stem = f.stem[5:] if f.stem.startswith("test_") else f.stem
                    relevant = f_stem in stems
                    if not relevant and stems:
                        try:
                            txt = f.read_text(encoding="utf-8", errors="replace")
                            relevant = any(__import__("re").search(rf"\b{__import__('re').escape(st)}\b", txt) for st in stems)
                        except OSError:
                            relevant = False
                    if relevant or not stems:
                        valid.append(f.name)
            # Brand-new standalone module (e.g. baxx.py): do NOT pull unrelated
            # workspace files (like game.py) or the local model merges them.
            return valid[:8]

        # If this plan item omitted filenames (e.g. "Run command-line test on '10 20 30 40'"),
        # inherit the scoped plan files + their matching tests before falling back to all workspace files.
        plan_files = [f for f in getattr(self, "_active_plan_files", []) if (self.workspace / f).exists()]
        if plan_files:
            scoped = list(plan_files)
            for pf in plan_files:
                bn = Path(pf).name
                if pf.endswith(".py") and not bn.startswith("test_") and not pf.endswith("_test.py"):
                    cand_test = f"test_{bn}"
                    if (self.workspace / cand_test).is_file() and cand_test not in scoped:
                        scoped.append(cand_test)
            return scoped[:8]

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

    def _aider_for_kind(self, kind: TodoKind, *, skip_local_on_retry: bool = False):
        """Choose chain & coding backend based on item kind."""
        if self._custom_aider is not None:
            return self._custom_aider
        chain = self.chain_fix if kind == TodoKind.FIX else self.chain_coding
        if os.environ.get("BAXX_CODING_BACKEND", "direct").strip().lower() == "aider":
            return AiderBackend(chain=chain, skip_local_on_retry=skip_local_on_retry)
        return DirectCodeBackend(chain=chain, skip_local_on_retry=skip_local_on_retry)

    def _read_context_for_cloud(self, files: list[str], read_files: list[str]) -> str:
        """Collect bounded workspace file contents for segregated cloud code generation."""
        chunks: list[str] = []
        seen: set[str] = set()
        for rel in [*(files or []), *(read_files or [])]:
            if not rel or rel in seen:
                continue
            seen.add(rel)
            fp = self.workspace / rel
            if not fp.is_file():
                continue
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            chunks.append(f"### EXISTING FILE: {rel}\n```\n{text[:4000]}\n```")
        return "\n\n".join(chunks)

    @staticmethod
    def _record_cloud_usage(provider: str, model: str) -> None:
        from core.telemetry import telemetry
        cur = telemetry.get_current()
        if cur is not None and provider and model:
            cur.record_ai_usage("cloud", str(provider), str(model))

    def _fetch_cloud_code_for_item(
        self,
        item: TodoItem,
        target_files: list[str],
        failure_summary: str,
        read_files: list[str] | None = None,
    ) -> str | None:
        """Request reference code from configured cloud APIs for one segregated coding task."""
        if self.cloud_code_fetcher is not None:
            try:
                fetched = self.cloud_code_fetcher(
                    item=item,
                    files=list(target_files),
                    failure=failure_summary,
                    read_files=list(read_files or []),
                )
            except Exception as exc:
                logger.warning("Injected cloud_code_fetcher failed: %s", exc)
                item.record_attempt("cloud_api_code", str(exc), "fail")
                return None
            provider_name = "cloud-api"
            model_name = "external"
            if isinstance(fetched, tuple) and len(fetched) >= 2:
                code_text = str(fetched[0] or "").strip()
                label = str(fetched[1] or "")
                if ":" in label:
                    provider_name, model_name = label.split(":", 1)
                elif label:
                    provider_name = label
            else:
                code_text = str(fetched or "").strip()
            if code_text:
                self._record_cloud_usage(provider_name, model_name)
                item.record_attempt("cloud_api_code", code_text[:600], "ok")
                return code_text
            item.record_attempt("cloud_api_code", "empty response", "fail")
            return None

        try:
            resolver = DirectCodeBackend()._get_resolver()
        except Exception as exc:
            logger.debug("Cloud resolver unavailable: %s", exc)
            return None

        candidates = []
        seen_pairs: set[tuple[str, str]] = set()
        for chain_name in (self.chain_fix, "reasoning", self.chain_coding):
            try:
                resolution = resolver.resolve(chain_name)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                continue
            for entry in resolution.entries:
                if entry.provider.api_key_env is None:
                    continue
                pair = (entry.provider.name, entry.model.id)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    candidates.append(entry)

        if not candidates:
            return None

        ctx_block = self._read_context_for_cloud(target_files, read_files or [])
        contract_note = f"\nShared Contract:\n{item.contract}\n" if getattr(item, "contract", "") else ""
        files_csv = ", ".join(target_files) if target_files else "main.py"
        user_msg = (
            f"Segregated coding task:\n{item.description}\n"
            f"{contract_note}\n"
            f"Target file(s): {files_csv}\n\n"
            f"Local instruct model failure context:\n{failure_summary[:1800]}\n"
        )
        if ctx_block:
            user_msg += f"\nCurrent workspace files:\n{ctx_block}\n"
        user_msg += (
            "\nReturn complete working code using `### FILE: <relative_path>` headers "
            "and fenced code blocks for each target file."
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a senior software engineer supplying clean, bug-free reference code "
                    "for one small isolated subtask. Output complete working code using `### FILE: path` blocks."
                ),
            },
            {"role": "user", "content": user_msg},
        ]

        errors: list[str] = []
        for entry in candidates:
            api_key = os.environ.get(entry.provider.api_key_env or "", "").strip()
            if not api_key:
                continue
            try:
                content = DirectCodeBackend._chat_completion(
                    base_url=entry.provider.base_url,
                    api_key=api_key,
                    model_id=entry.model.id,
                    messages=messages,
                    timeout=45,
                    max_tokens=2048,
                    temperature=0.1,
                )
            except Exception as exc:
                errors.append(f"{entry.provider.name}:{entry.model.id} ({exc})")
                continue
            if content and content.strip():
                try:
                    resolver.quota.record(entry.provider.name)
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                    logger.debug("Fallback skipped in core/agents/agent_executor.py: %s", exc)
                self._record_cloud_usage(entry.provider.name, entry.model.id)
                item.record_attempt("cloud_api_code", content[:600], "ok")
                return content.strip()

        if errors:
            item.record_attempt("cloud_api_code", "; ".join(errors), "fail")
        return None

    def _try_cloud_then_instruct_integration(
        self,
        item: TodoItem,
        aider_task: str,
        aider_files: list[str],
        target_files: list[str],
        read_files: list[str],
        failure_summary: str,
    ):
        """Fetch cloud code for a failed instruct subtask, let instruct integrate it, and test/debug."""
        if item.kind not in (TodoKind.CODE, TodoKind.TEST, TodoKind.COMPLEX):
            return False, None

        cloud_code = self._fetch_cloud_code_for_item(
            item=item,
            target_files=aider_files or target_files,
            failure_summary=failure_summary,
            read_files=read_files,
        )
        if not cloud_code:
            return False, None

        instruct_kind = TodoKind.CODE if item.kind == TodoKind.COMPLEX else item.kind
        instruct_aider = self._aider_for_kind(instruct_kind)
        run_kwargs = {"read_files": read_files} if isinstance(instruct_aider, DirectCodeBackend) and read_files else {}
        files_label = ", ".join(aider_files or target_files)
        integrate_task = (
            f"Integrate the Cloud API reference code below into: {files_label}.\n"
            f"Preserve all required function signatures, imports, and contracts.\n\n"
            f"Task:\n{aider_task}\n\n"
            f"Previous failure:\n{self._summarize_test_failure(failure_summary)}\n\n"
            f"Cloud API Reference Code:\n{cloud_code}"
        )

        last_test = None
        locks = self._acquire_files_lock(aider_files or target_files)
        for lk in locks:
            lk.acquire()
        try:
            integ = instruct_aider.run(
                task=integrate_task,
                cwd=str(self.workspace),
                timeout=120,
                files=aider_files,
                **run_kwargs,
            )
            self._record_aider_telemetry(integ)
            item.record_attempt("instruct_integrate_cloud", integ.output, "ok" if integ.ok else "fail")
            if not integ.ok:
                return False, None

            last_test = self._run_tests_for_targets(target_files, item.kind)
            passed = self._is_pass(last_test, item.kind)
            item.record_attempt("test_after_instruct_integrate", last_test.output, "pass" if passed else "fail")
            if passed:
                return True, last_test

            # One focused instruct debug pass after integration before 7B escalation
            debug_task = (
                f"Debug and fix the integrated code in {files_label} so tests/checks pass.\n\n"
                f"Original task: {item.description}\n\n"
                f"Failure output:\n{self._summarize_test_failure(last_test.output)}"
            )
            dbg = instruct_aider.run(
                task=debug_task,
                cwd=str(self.workspace),
                timeout=120,
                files=aider_files,
                **run_kwargs,
            )
            self._record_aider_telemetry(dbg)
            item.record_attempt("instruct_debug_cloud", dbg.output, "ok" if dbg.ok else "fail")
            if dbg.ok:
                last_test = self._run_tests_for_targets(target_files, item.kind)
                passed = self._is_pass(last_test, item.kind)
                item.record_attempt("test_after_instruct_debug", last_test.output, "pass" if passed else "fail")
                if passed:
                    return True, last_test
        finally:
            for lk in reversed(locks):
                lk.release()

        return False, last_test

    def _resolve_report_manager(self):
        if self.report_manager is not None:
            return self.report_manager
        baxx_rm = getattr(self.baxx, "report_manager", None) if self.baxx is not None else None
        if baxx_rm is not None:
            return baxx_rm
        from core.reports import ReportManager
        acct_paths = getattr(self.baxx, "account_paths", None) if self.baxx is not None else None
        reports_file = getattr(acct_paths, "reports_file", None) if acct_paths is not None else None
        return ReportManager(path=reports_file)

    def _stash_failure_report(self, todo_list: TodoList, elapsed: float) -> tuple[str | None, str | None]:
        """Persist a structured debug report when coding execution still fails after escalation."""
        try:
            from core.reports import build_debug_snapshot

            failed_items = [
                it for it in todo_list.items
                if it.status not in (TodoStatus.DONE, TodoStatus.SKIPPED)
            ]
            item_reports: list[dict] = []
            err_lines: list[str] = []
            for it in failed_items:
                item_reports.append({
                    "id": it.id,
                    "kind": it.kind.value,
                    "description": it.description,
                    "files": list(getattr(it, "files", []) or []),
                    "status": it.status.value,
                    "error": (it.error or "")[-1500:],
                    "attempts": [
                        {
                            "stage": a.get("stage", ""),
                            "notes": a.get("notes", ""),
                            "result_preview": str(a.get("result") or "")[:600],
                        }
                        for a in (it.attempts or [])
                    ],
                })
                err_lines.append(
                    f"[{it.id}] ({it.kind.value}, {it.status.value}) {it.description}: {(it.error or '')[:400]}"
                )

            combined_error = "\n".join(err_lines) or "Coding execution failed."
            trace = {
                "route": "coding_agent",
                "intent": "coding_task",
                "error": combined_error,
                "coding_execution": {
                    "workspace": str(self.workspace),
                    "elapsed_seconds": round(elapsed, 2),
                    "summary": todo_list.summary(),
                    "failed_items": item_reports,
                },
            }
            snap = build_debug_snapshot(
                self.baxx,
                reason="error",
                note=(
                    f"Auto-captured coding failure after instruct, cloud fallback, and retry escalation "
                    f"({len(failed_items)}/{len(todo_list.items)} item(s) unresolved)."
                ),
                trace=trace,
                prompt_override=todo_list.source_prompt,
                output_override=todo_list.summary(),
                error_override=combined_error,
                auto=True,
            )
            snap["coding_execution"] = trace["coding_execution"]
            mgr = self._resolve_report_manager()
            saved = mgr.save_report(snap)
            try:
                store = self._resolve_lessons_store()
                if store is not None:
                    store.record_from_report(saved)
            except Exception as exc:
                logger.debug("Lesson extraction skipped: %s", exc)
            return saved.get("report_id"), str(getattr(mgr, "path", ""))
        except Exception as exc:
            logger.warning("Failed to stash failure report: %s", exc)
            return None, None

    def _resolve_lessons_store(self):
        if self.lessons_store is not None:
            return self.lessons_store
        from .lessons import CodingLessonsStore
        mgr = self._resolve_report_manager()
        self.lessons_store = CodingLessonsStore(report_manager=mgr)
        return self.lessons_store

    def _lessons_block_for_item(self, item: TodoItem, target_files: list[str]) -> str:
        try:
            store = self._resolve_lessons_store()
            if store is None:
                return ""
            return store.format_for_prompt(item.description, files=target_files, limit=4)
        except Exception as exc:
            logger.debug("Lessons lookup skipped: %s", exc)
            return ""

    def _record_recovery_lesson(self, item: TodoItem, failure_summary: str, stage: str) -> None:
        if not (failure_summary or "").strip():
            return
        try:
            store = self._resolve_lessons_store()
            if store is not None:
                store.record_recovery(item, failure_summary, stage)
        except Exception as exc:
            logger.debug("Recovery lesson skipped: %s", exc)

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
                timeout=120,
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
                timeout=120,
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
                timeout=120,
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

    def _run_tests_for_targets(self, target_files: list[str], kind: TodoKind):
        """Scope default pytest to matching target tests so unrelated broken fixtures don't fail new tasks."""
        if self.test_command != DEFAULT_TEST_COMMAND or not target_files:
            return self._run_tests()

        def _is_test_name(rel: str) -> bool:
            name = Path(rel).name
            return name.startswith("test_") or name.endswith("_test.py")

        matched_tests: list[str] = []
        excluded = getattr(self, "_excluded_plan_files", set())
        for f in target_files:
            if _is_test_name(f) and (self.workspace / f).is_file() and f not in matched_tests:
                matched_tests.append(f)
            elif f.endswith(".py") and not _is_test_name(f):
                cand_test = f"test_{Path(f).name}"
                if (self.workspace / cand_test).is_file() and cand_test not in matched_tests and cand_test.lower() not in excluded:
                    matched_tests.append(cand_test)
                mod_stem = Path(f).stem
                if mod_stem:
                    for tf in sorted(self.workspace.glob("test_*.py")):
                        if tf.name in matched_tests or tf.name.lower() in excluded:
                            continue
                        try:
                            txt = tf.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        if re.search(rf"\b{re.escape(mod_stem)}\b", txt):
                            matched_tests.append(tf.name)

        if matched_tests:
            quoted = " ".join(shlex.quote(t) for t in matched_tests)
            return self.tester.run(
                command=f"{sys.executable} -m pytest --tb=short -v {quoted}",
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
                compile_res = self.tester.run(
                    command=f"{sys.executable} -m py_compile {quoted_py}",
                    cwd=str(self.workspace),
                    timeout=30,
                )
                if not compile_res.passed:
                    return compile_res
                return self._check_python_static(existing_py)
            from .test_runner import TestResult
            return TestResult(passed=True, command="noop", output="Non-Python artifact created.", returncode=0)

        if getattr(self, "_excluded_plan_files", None):
            from .test_runner import TestResult
            return TestResult(passed=False, command="pytest (scoped)", output="collected 0 items", returncode=5)

        return self._run_tests()

    @staticmethod
    def _summarize_test_failure(raw_output: str, limit: int = 2200) -> str:
        """Extract concise failure lines and exact file:line errors for repair prompts."""
        txt = (raw_output or "").strip()
        if not txt:
            return ""
        idx = txt.find("FAILURES")
        if idx == -1:
            idx = txt.find("ERRORS")
        body = txt[idx:] if idx != -1 else txt
        kept = [
            ln for ln in body.splitlines()
            if ln.strip() and not set(ln.strip()) <= {"_", "="}
        ]
        return "\n".join(kept)[:limit]

    def _summarize_python_signatures(self, src_files: list[str]) -> str:
        """Return compact top-level function/class signatures for test authoring."""
        import ast

        lines: list[str] = []
        for rel in src_files[:3]:
            p = self.workspace / rel
            if not p.is_file():
                continue
            try:
                src = p.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(src)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                continue
            sigs: list[str] = []
            for node in tree.body:
                if isinstance(node, ast.FunctionDef):
                    args = [a.arg for a in node.args.args]
                    sigs.append(f"def {node.name}({', '.join(args)})")
                elif isinstance(node, ast.ClassDef):
                    methods = [
                        f"{m.name}({', '.join(a.arg for a in m.args.args)})"
                        for m in node.body if isinstance(m, ast.FunctionDef)
                    ]
                    sigs.append(f"class {node.name}: {', '.join(methods[:6])}")
            if sigs:
                lines.append(f"{rel}: " + "; ".join(sigs))
        return "\n".join(lines)

    def _check_python_static(self, py_files: list[str], task: str = ""):
        """Validate AST safety guardrails and undefined names in Python files."""
        from .guardrails import validate_generated_python
        from .test_runner import TestResult

        all_issues: list[str] = []
        for rel in py_files:
            fp = self.workspace / rel
            if not fp.is_file():
                continue
            code = fp.read_text(encoding="utf-8", errors="replace")
            ok_g, issues = validate_generated_python(
                code,
                task=task,
                filename=rel,
                check_undefined=True,
            )
            if not ok_g:
                all_issues.extend(issues)

        if all_issues:
            return TestResult(
                passed=False,
                command="guardrails+pyflakes",
                output="\n".join(all_issues),
                returncode=1,
            )
        return TestResult(passed=True, command="guardrails+pyflakes", output="Static checks OK.", returncode=0)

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
