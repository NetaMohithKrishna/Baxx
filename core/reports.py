"""Debug & issue reporting engine for Baxx.

Captures structured diagnostics alongside any reported incorrect output, error,
or unwanted behavior:
  - exact prompt, NLU parse, LLM prompt preview, MCP calls, output, and error trace
  - request telemetry (route, tokens, timings, AI provider/model usage)
  - active account, persona state, systems/runtime status, ToolGate/sandbox state
  - all active/integrated tools, MCP servers, permissions, and recent audit events
"""

from __future__ import annotations

import json
import os
import platform
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from core.integration.security import is_bwrap_available, redact_secrets
from core.telemetry import telemetry as global_telemetry

DEFAULT_REPORTS_PATH = BASE_DIR / "data" / "reports.jsonl"

VALID_REPORT_REASONS = (
    "incorrect_output",
    "error",
    "unwanted_behavior",
    "formatting",
    "other",
)


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, list):
        return [_redact_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return [_redact_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _redact_obj(v) for k, v in obj.items()}
    return obj


def build_debug_snapshot(
    baxx: Any,
    *,
    reason: str = "incorrect_output",
    note: str = "",
    trace: dict[str, Any] | None = None,
    prompt_override: str | None = None,
    output_override: str | None = None,
    error_override: str | None = None,
    auto: bool = False,
) -> dict[str, Any]:
    """Assemble a full debugging report snapshot from Baxx, telemetry, tools, and systems."""
    tr = dict(trace or {})
    user_prompt = prompt_override if prompt_override is not None else str(tr.get("user_prompt") or "")
    output_text = output_override if output_override is not None else str(tr.get("output") or "")
    err_text = error_override if error_override is not None else tr.get("error")

    # Account & Persona
    am_acct = getattr(baxx, "account_manager", None)
    active_acct = am_acct.get_active().to_dict() if am_acct and hasattr(am_acct, "get_active") else None
    persona_mgr = getattr(baxx, "persona", None)
    persona_dict = persona_mgr.state.to_dict() if persona_mgr and hasattr(persona_mgr, "state") else None

    # Telemetry
    tel_summary = tr.get("telemetry")
    if not tel_summary:
        cur = global_telemetry.get_current()
        tel_summary = cur.summary() if cur is not None else None

    # Runtime & Systems
    rt = getattr(baxx, "runtime", None)
    rt_running = False
    if rt is not None:
        try:
            rt_running = bool(rt.is_healthy()) if hasattr(rt, "is_healthy") else bool(getattr(rt, "_process", None))
        except Exception:
            rt_running = False

    gate = getattr(baxx, "tool_gate", None)
    pol = getattr(gate, "policy", None) if gate else None
    im = getattr(baxx, "integration_manager", None)
    cr = getattr(baxx, "capability_registry", None)
    act_mgr = getattr(baxx, "activation_manager", None)
    mcp_mgr = getattr(baxx, "mcp_manager", None)
    conv = getattr(baxx, "conversation", None)

    tools_state: list[dict[str, Any]] = []
    if im is not None and getattr(im, "registry", None) is not None:
        try:
            for rec in sorted(im.registry.all(), key=lambda r: r.name):
                tools_state.append({
                    "name": rec.name,
                    "state": rec.state.value,
                    "active": bool(act_mgr and act_mgr.is_active(rec.name)),
                    "policy": pol.resolve(rec.name) if pol else "unknown",
                    "capabilities": list(rec.capabilities or []),
                })
        except Exception:
            pass

    mcp_state: list[dict[str, Any]] = []
    if mcp_mgr is not None:
        try:
            for srv in mcp_mgr.list_servers():
                mcp_state.append({
                    "name": srv.name,
                    "enabled": bool(srv.enabled),
                    "connected": bool(mcp_mgr.is_connected(srv.name)),
                    "allow_network": bool(srv.allow_network),
                    "tools": [t.name for t in mcp_mgr.all_tools(srv.name)],
                })
        except Exception:
            pass

    audit_tail: list[Any] = []
    acct_paths = getattr(baxx, "account_paths", None)
    audit_path = getattr(getattr(gate, "audit", None), "path", None) or (
        acct_paths.audit_file if acct_paths is not None else None
    )
    if audit_path is not None and Path(audit_path).exists():
        try:
            lines = Path(audit_path).read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
            for ln in lines:
                try:
                    audit_tail.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass

    now_utc = datetime.now(timezone.utc)
    report_id = f"rpt_{now_utc.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
    clean_reason = (reason or "incorrect_output").strip().lower()
    if clean_reason not in VALID_REPORT_REASONS:
        clean_reason = "other"

    llm_prompt = str(tr.get("llm_prompt") or "")
    if len(llm_prompt) > 2500:
        llm_prompt = llm_prompt[:2500] + "\n...[truncated]"

    payload: dict[str, Any] = {
        "report_id": report_id,
        "timestamp_utc": now_utc.isoformat(),
        "timestamp_local": datetime.now().astimezone().isoformat(),
        "auto_captured": bool(auto),
        "reason": clean_reason,
        "note": str(note or "")[:600],
        "prompt": user_prompt,
        "output": output_text[:6000],
        "route": tr.get("route") or (tel_summary.get("route") if isinstance(tel_summary, dict) else None),
        "intent": tr.get("intent"),
        "nlu": tr.get("nlu"),
        "llm_prompt_preview": llm_prompt,
        "mcp_calls": list(tr.get("mcp_calls") or []),
        "error": err_text,
        "traceback": tr.get("traceback"),
        "telemetry": tel_summary,
        "account": active_acct,
        "persona": persona_dict,
        "systems": {
            "runtime": {
                "running": rt_running,
                "server_path": str(getattr(rt, "server_path", "")) if rt else "",
                "model_path": str(getattr(rt, "model_path", "")) if rt else "",
                "context_size": getattr(rt, "context_size", None) if rt else None,
                "threads": getattr(rt, "threads", None) if rt else None,
            },
            "tool_gate": {
                "mode": getattr(gate, "mode", "unknown") if gate else "none",
                "default_policy": getattr(pol, "default_policy", "unknown") if pol else "unknown",
                "wrapped_count": getattr(gate, "_wrapped_count", 0) if gate else 0,
            },
            "sandbox": {
                "bwrap_available": is_bwrap_available(),
                "sandbox_mode": os.environ.get("BAXX_MCP_SANDBOX", "auto"),
            },
            "subsystems": {
                "integrations_total": len(im.registry.all()) if im and getattr(im, "registry", None) else 0,
                "capabilities_total": len(cr.all()) if cr else 0,
                "active_records_total": len(act_mgr.all_records()) if act_mgr and hasattr(act_mgr, "all_records") else 0,
                "conversation_messages": len(conv.get_messages()) if conv and hasattr(conv, "get_messages") else 0,
            },
            "platform": {
                "os": platform.system(),
                "release": platform.release(),
                "python_version": platform.python_version(),
            },
        },
        "tools": tools_state,
        "mcp_servers": mcp_state,
        "recent_audit": audit_tail,
    }
    return _redact_obj(payload)


class ReportManager:
    """Stores and retrieves JSONL debugging reports with 0600 permissions."""

    def __init__(self, path: str | Path | None = None) -> None:
        env_path = os.environ.get("BAXX_REPORTS_FILE")
        self.path = Path(path) if path else (Path(env_path) if env_path else DEFAULT_REPORTS_PATH)

    def save_report(self, entry: dict[str, Any]) -> dict[str, Any]:
        clean = _redact_obj(dict(entry))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(clean, ensure_ascii=False) + "\n"
        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        return clean

    def list_reports(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        items: list[dict[str, Any]] = []
        for ln in reversed(lines):
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    items.append(obj)
            except json.JSONDecodeError:
                continue
            if len(items) >= limit:
                break
        return items

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        target = (report_id or "").strip()
        if not target or not self.path.exists():
            return None
        for item in self.list_reports(limit=500):
            if item.get("report_id") == target:
                return item
        return None

    def clear_reports(self) -> bool:
        if not self.path.exists():
            return False
        self.path.write_text("", encoding="utf-8")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        return True
