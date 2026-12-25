"""Calm, accessible CLI presentation helpers for Baxx (stdlib-only, zero VRAM).

Design invariants:
  - Color-blind-safe ASCII badges: [ok], [warn], [gate], [tool], [paused], [error].
  - Automatically disables ANSI styling when stdout is not a TTY or `NO_COLOR` is set.
  - Emits strings only (callers route through `core.output.emit()`).
"""

from __future__ import annotations

import os
import socket
import sys
from typing import Any

from core.config import APP_NAME, APP_VERSION

# Color-blind-safe muted ANSI codes (only used on interactive TTY without NO_COLOR).
_CODES: dict[str, str] = {
    "reset": "\033[0m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "ok": "\033[36m",      # cyan (distinct from red/green confusion)
    "warn": "\033[33m",    # amber/yellow
    "gate": "\033[35m",    # magenta
    "tool": "\033[34m",    # blue
    "paused": "\033[33m",  # amber
    "error": "\033[31m",   # red
}

BADGE_LABELS: dict[str, str] = {
    "ok": "[ok]",
    "warn": "[warn]",
    "gate": "[gate]",
    "tool": "[tool]",
    "paused": "[paused]",
    "error": "[error]",
}


def ansi_enabled(*, stream: Any = None) -> bool:
    """Return True only for an interactive TTY when `NO_COLOR` is unset."""
    if os.environ.get("NO_COLOR", "") != "":
        return False
    target = stream if stream is not None else sys.stdout
    isatty = getattr(target, "isatty", None)
    return bool(callable(isatty) and isatty())


def _style(text: str, tone: str, *, use_ansi: bool | None = None) -> str:
    enabled = ansi_enabled() if use_ansi is None else bool(use_ansi)
    if not enabled:
        return text
    code = _CODES.get(tone, "")
    return f"{code}{text}{_CODES['reset']}" if code else text


def badge(kind: str, *, use_ansi: bool | None = None) -> str:
    """Format a consistent, color-blind-safe status badge."""
    key = kind if kind in BADGE_LABELS else "ok"
    return _style(BADGE_LABELS[key], key, use_ansi=use_ansi)


def _port_listening(host: str = "127.0.0.1", port: int = 8080, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _detect_model_label(baxx: Any) -> str:
    llm = getattr(baxx, "llm", None)
    for attr in ("model_name", "model", "name"):
        val = getattr(llm, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return os.environ.get("BAXX_MODEL_NAME", "qwen2.5-7b (local)")


def _detect_privacy_mode() -> str:
    raw = os.environ.get("BAXX_PRIVACY_LEVEL", "").strip()
    if raw:
        return raw
    try:
        from core.setup_wizard import cloud_fallback_status
        st = cloud_fallback_status()
        return str(st.get("privacy_level") or "local_only")
    except (ImportError, OSError, ValueError, RuntimeError):
        return "local_only"


def _detect_handler_count() -> int:
    try:
        from core.handler_registry import get_registry
        return len(get_registry().all_specs())
    except (ImportError, ValueError, RuntimeError):
        return 0


def _detect_mcp_count(baxx: Any) -> int:
    mgr = getattr(baxx, "mcp_manager", None)
    if mgr is None or not callable(getattr(mgr, "list_servers", None)):
        return 0
    try:
        return len(mgr.list_servers())
    except (OSError, ValueError, RuntimeError):
        return 0


def render_startup_banner(baxx: Any, *, use_ansi: bool | None = None) -> str:
    """Render a calm, high-signal startup banner with zero noisy dumps."""
    model = _detect_model_label(baxx)
    privacy = _detect_privacy_mode()
    handlers = _detect_handler_count()
    mcp_count = _detect_mcp_count(baxx)
    rt_up = _port_listening()
    rt_state = "running (:8080)" if rt_up else "standby (on-demand)"

    title = _style(f"{APP_NAME} v{APP_VERSION}", "bold", use_ansi=use_ansi)
    priv_badge = badge("ok" if privacy == "local_only" else "warn", use_ansi=use_ansi)
    meta = _style(
        f"model={model}  privacy={privacy} {priv_badge}  "
        f"handlers={handlers}  mcp={mcp_count}  runtime={rt_state}",
        "dim",
        use_ansi=use_ansi,
    )
    hint = _style(
        "Type /help for commands (Tab completes `/`). Ctrl+C cancels stream; /exit quits.",
        "dim",
        use_ansi=use_ansi,
    )
    return "\n".join((title, meta, hint, ""))


def render_continuation_cue(reason: str = "batch", *, use_ansi: bool | None = None) -> str:
    """Format the inline continuation cue without polluting stored history."""
    msg = (
        'Paused at token cap — type "continue" or "skip".'
        if reason == "cap"
        else 'Paused after batch — type "continue" or "skip".'
    )
    return f"{badge('paused', use_ansi=use_ansi)} {msg}"


def render_approval_prompt(
    action: str,
    target: str,
    reason: str,
    *,
    action_hash: str = "",
    use_ansi: bool | None = None,
) -> str:
    """Render a structured ToolGate approval prompt with exact action & target."""
    lines = [
        f"{badge('gate', use_ansi=use_ansi)} Approval required",
        f"  action : {action}",
        f"  target : {target}",
        f"  reason : {reason}",
    ]
    if action_hash:
        lines.append(f"  hash   : {action_hash[:16]}")
    lines.append("  options: [y] approve  [n] deny  [d] details")
    return "\n".join(lines)


def _route_to_tier(route: str) -> str:
    low = (route or "").lower()
    if low in ("deterministic", "calculation", "date_time", "closed_world_guard", "greeting", "thanks", "memory_write", "memory_recall"):
        return "T1"
    if "semantic" in low:
        return "T2"
    if "grammar" in low:
        return "T3"
    if low.startswith("mcp"):
        return "TOOL"
    return "LLM"


def render_turn_footer(
    telemetry_request: Any,
    *,
    handler_name: str = "",
    tier: str = "",
    use_ansi: bool | None = None,
) -> str:
    """One-line muted footer: elapsed time, routing tier, and handler/route."""
    elapsed_ms = float(getattr(telemetry_request, "total_time_ms", 0.0) or 0.0)
    route = str(getattr(telemetry_request, "route", "") or "unknown")
    resolved_tier = tier or _route_to_tier(route)
    label = handler_name or route
    raw = f"[{elapsed_ms:.0f} ms | {resolved_tier} | {label}]"
    return _style(raw, "dim", use_ansi=use_ansi)
