"""Target file scoping, cloud fallback/integration, failure reports, and lessons."""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from ..aider_backend import AiderBackend
from ..direct_backend import DirectCodeBackend
from ..todo import TodoItem, TodoKind, TodoList, TodoStatus

logger = logging.getLogger(__name__)


class _CloudReportsMixin:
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
        raw_plan_files = list(getattr(self, "_active_plan_files", []) or ())
        plan_files = [f for f in raw_plan_files if (self.workspace / f).exists()]
        if not plan_files and raw_plan_files:
            return raw_plan_files[:4]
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
        from ..lessons import CodingLessonsStore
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
