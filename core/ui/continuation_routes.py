"""Web UI endpoints for interactive in-place continuation (Continue / Skip)."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any


def handle_continuation_post(handler: Any, app: Any, path: str, data: dict[str, Any]) -> bool:
    """Handle POST `/api/chat/continue` and `/api/chat/skip`."""
    if path not in ("/api/chat/continue", "/api/chat/skip"):
        return False

    baxx = getattr(app, "baxx", None)
    if baxx is None:
        handler._send_json({"ok": False, "error": "Baxx runtime unavailable."}, HTTPStatus.SERVICE_UNAVAILABLE)
        return True

    if path == "/api/chat/skip":
        baxx._pending_continuation = None
        handler._send_json({"ok": True, "skipped": True, "continuation_pending": False})
        return True

    # POST /api/chat/continue
    if getattr(baxx, "_pending_continuation", None) is None:
        handler._send_json({"ok": True, "handled": False, "addition": "", "continuation_pending": False})
        return True

    from core.telemetry import telemetry

    req = telemetry.start_request()
    with app.chat_lock:
        handled, addition, paused_again = baxx.continue_pending_response(telemetry_request=req)
    req.route = "continuation"
    if not handled:
        handler._send_json({"ok": True, "handled": False, "addition": "", "continuation_pending": False})
        return True

    # Persist the updated assistant reply inside the active chat file.
    combined = ""
    conv = getattr(baxx, "conversation", None)
    if conv is not None and callable(getattr(conv, "last_assistant_message", None)):
        combined = str(conv.last_assistant_message() or "")
    try:
        active_chat = app.chats.get_active_chat()
        msgs = active_chat.get("messages") or []
        if msgs and msgs[-1].get("role") == "assistant" and combined:
            msgs[-1]["content"] = combined
            app.chats._save_chat(active_chat)
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        pass

    app.notify_change()
    handler._send_json({
        "ok": True,
        "handled": True,
        "addition": addition,
        "reply": combined,
        "continuation_pending": bool(paused_again),
    })
    return True
