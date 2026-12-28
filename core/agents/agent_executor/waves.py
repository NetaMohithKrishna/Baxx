"""Initialization, parallel wave scheduling, checkpointing, and dispatch loop."""

from __future__ import annotations
from core.output import emit

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..aider_backend import AiderBackend
from ..direct_backend import DirectCodeBackend
from ..test_runner import TestRunner
from ..todo import TodoItem, TodoKind, TodoList, TodoStatus
from .models import DEFAULT_TEST_COMMAND, ExecutionResult

logger = logging.getLogger(__name__)


class _WavesMixin:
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
        from ..decomposer import TaskDecomposer as _TD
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

    def _execute_ask_user(self, item: TodoItem) -> None:
        if not self.interactive:
            item.needs_user(item.description)
            return
        emit(f"\n[Q] {item.description}")
        try:
            reply = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            item.needs_user(item.description)
            return
        if not reply:
            item.needs_user(item.description)
            return
        item.done(reply)
