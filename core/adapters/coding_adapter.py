"""Narrow, lazy-loaded CodingAdapter contract decoupling Aider/DirectCodeBackend from the core."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from core.contracts import CodingRequest, CodingResultContract

logger = logging.getLogger(__name__)


@runtime_checkable
class CodingAdapter(Protocol):
    """Any swappable coding backend (DirectCodeBackend, isolated Aider subprocess, MCP coder, etc.)."""

    def execute(self, request: CodingRequest) -> CodingResultContract: ...


class DefaultCodingAdapter:
    """Lazy, workspace-isolated wrapper around Baxx's decomposer/executor (zero imports when idle)."""

    def __init__(self, baxx: Any) -> None:
        self.baxx = baxx

    def execute(self, request: CodingRequest) -> CodingResultContract:
        # Strict workspace safety check before loading any coding modules.
        ws_resolved = Path(request.workspace).expanduser().resolve()
        home_resolved = Path.home().resolve()
        if ws_resolved in (Path("/"), home_resolved) or str(ws_resolved).startswith(("/etc", "/root", "/usr", "/bin")):
            return CodingResultContract(
                ok=False,
                blocked=True,
                workspace=str(ws_resolved),
                error=f"unsafe coding workspace {ws_resolved}",
                output=f"Execution blocked: unsafe coding workspace {ws_resolved}",
            )

        # ToolGate enforcement (honors one-shot approval when explicitly granted).
        gate = getattr(self.baxx, "tool_gate", None)
        approved_once = {str(x).strip() for x in (getattr(self.baxx, "_approved_tools_once", None) or []) if str(x).strip()}
        if gate is not None and "coding_agent" not in approved_once:
            allowed, reason = gate.check("coding_agent", detail=request.task[:80])
            if not allowed and getattr(gate, "mode", "enforce") == "enforce":
                return CodingResultContract(
                    ok=False,
                    blocked=True,
                    workspace=request.workspace,
                    error=str(reason),
                    output=f"Execution blocked: coding_agent ({reason})",
                )

        # Lazy imports so coding packages are never touched until a coding task actually runs.
        from core.agents.agent_executor import AgentExecutor
        from core.agents.decomposer import TaskDecomposer

        rt = getattr(self.baxx, "runtime", None)
        if rt is not None:
            try:
                if callable(getattr(rt, "is_using_worker_model", None)) and rt.is_using_worker_model():
                    rt.restore_primary_model()
                if not rt.is_healthy():
                    print("[agent] starting 7B llama-server for task segmentation...")
                    rt.start()
            except Exception as exc:
                print(f"[agent] warning: llama-server not startable: {exc}")

        print("[agent] decomposing on 7B (with past coding lessons)...")
        try:
            todo = TaskDecomposer(
                report_manager=getattr(self.baxx, "report_manager", None),
            ).decompose(request.task)
        except Exception as exc:
            return CodingResultContract(
                ok=False,
                workspace=request.workspace,
                error=str(exc),
                output=f"[agent] decomposer failed: {exc}",
            )

        print(f"[agent] plan: {len(todo.items)} item(s)")
        try:
            from core.trace_store import emit_trace_step
            emit_trace_step(
                "coding",
                "core/agents/decomposer.py:TaskDecomposer.decompose",
                f"Decomposed coding plan into {len(todo.items)} task(s)",
                why="Split coding goal into ordered subtasks before execution",
                details={
                    "items": [
                        {"id": it.id, "kind": it.kind.value, "files": list(getattr(it, "files", []) or [])}
                        for it in todo.items
                    ]
                },
            )
        except Exception as exc:
            logger.debug("Coding decompose trace skipped: %s", exc)
        for item in todo.items:
            deps_str = f" deps={item.depends_on}" if getattr(item, "depends_on", None) else ""
            files_str = f" files={item.files}" if getattr(item, "files", None) else ""
            print(f"  [{item.id}] ({item.kind.value}{deps_str}{files_str}) {item.description}")

        from core.installer.guard import autonomous_turn_guard

        interactive = (
            sys.stdin.isatty()
            and not getattr(self.baxx, "_in_web_ui", False)
            and getattr(self.baxx, "_ui_server", None) is None
        )
        print(f"[agent] executing (interactive={interactive})...")
        use_low_res_worker = os.environ.get("BAXX_LOW_RESOURCE", "").strip().lower() in ("1", "true", "yes")
        try:
            _ap = getattr(self.baxx, "account_paths", None)
            _ckpt_dir = (Path(_ap.data_dir) / "coding_checkpoints") if (_ap is not None and getattr(_ap, "data_dir", None)) else None
            with autonomous_turn_guard():
                ex = AgentExecutor(
                    workspace=request.workspace,
                    interactive=interactive,
                    max_aider_retries=2,
                    max_total_seconds=420,
                    max_workers=3 if use_low_res_worker else 1,
                    runtime=rt,
                    use_worker_instruct=use_low_res_worker,
                    baxx=self.baxx,
                    report_manager=getattr(self.baxx, "report_manager", None),
                    checkpoint_dir=_ckpt_dir,
                )
                result = ex.run(todo)
        except Exception as exc:
            return CodingResultContract(
                ok=False,
                workspace=request.workspace,
                error=str(exc),
                output=f"[agent] executor failed: {exc}",
            )
        finally:
            if rt is not None and callable(getattr(rt, "is_using_worker_model", None)) and rt.is_using_worker_model():
                try:
                    rt.restore_primary_model()
                except Exception as exc:
                    logger.debug("Primary model restore skipped: %s", exc)

        if getattr(result, "report_id", None):
            print(f"[agent] failure report stashed: {result.report_id} (check `/report show {result.report_id}` or Debug Reports UI)")
        try:
            from core.trace_store import emit_trace_step
            emit_trace_step(
                "coding",
                "core/agents/agent_executor.py:AgentExecutor.run",
                f"Coding execution finished (success={result.success}, elapsed={result.elapsed_seconds:.1f}s)",
                why="Completed coding worker steps & test verification",
                details={"success": bool(result.success), "summary": result.summary, "report_id": getattr(result, "report_id", None)},
            )
        except Exception as exc:
            logger.debug("Coding execution trace skipped: %s", exc)
        return CodingResultContract(
            ok=bool(result.success),
            workspace=request.workspace,
            output=result.format_human(),
            route="coding_agent",
        )
