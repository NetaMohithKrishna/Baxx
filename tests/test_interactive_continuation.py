"""Tests for interactive Continue / Skip UI endpoints and CLI skip handling."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

from core.conversation import Conversation
from core.ui.continuation_routes import handle_continuation_post


def test_cli_skip_clears_pending_continuation():
    from core.turn_handler import _resolve_route_and_prechecks

    called = {"cont": 0}

    class _FakeBaxx:
        _pending_continuation = {"reply": "partial"}
        trace_bus = None

        def _check_safety_guard(self, _text):
            return None

        def continue_pending_response(self, telemetry_request=None):
            called["cont"] += 1
            return True, "more", False

        def _trace_step(self, *_a, **_kw):
            pass

        def _record_turn(self, *_a, **_kw):
            pass

    b = _FakeBaxx()
    req = SimpleNamespace(route="")
    dec = _resolve_route_and_prechecks(b, "skip", "", None, req, False)
    assert dec.handled_early is True
    assert dec.route == "continuation_skip"
    assert b._pending_continuation is None
    assert called["cont"] == 0


def test_ui_continuation_continue_and_skip_endpoints():
    sent: list[tuple[dict, int]] = []

    class _FakeHandler:
        def _send_json(self, payload, status=200):
            sent.append((payload, int(status)))

    conv = Conversation()
    conv.add_user("give 100 more tools")
    conv.add_assistant("- Alpha")

    saved_chat = {"messages": [{"role": "user", "content": "give 100 more tools"}, {"role": "assistant", "content": "- Alpha"}]}
    saved_flag = {"count": 0}

    def _cont(telemetry_request=None):
        conv.replace_last_assistant("- Alpha\n- Beta")
        baxx._pending_continuation = None
        return True, "- Beta", False

    baxx = SimpleNamespace(
        _pending_continuation={"reply": "- Alpha"},
        conversation=conv,
        continue_pending_response=_cont,
    )
    app = SimpleNamespace(
        baxx=baxx,
        chat_lock=threading.Lock(),
        chats=SimpleNamespace(
            get_active_chat=lambda: saved_chat,
            _save_chat=lambda _c: saved_flag.__setitem__("count", saved_flag["count"] + 1),
        ),
        notify_change=lambda: None,
    )

    h = _FakeHandler()
    assert handle_continuation_post(h, app, "/api/chat/other", {}) is False

    # Continue updates conversation + active chat in place.
    assert handle_continuation_post(h, app, "/api/chat/continue", {}) is True
    payload, status = sent[-1]
    assert status == 200 and payload["handled"] is True
    assert payload["reply"] == "- Alpha\n- Beta"
    assert payload["continuation_pending"] is False
    assert saved_chat["messages"][-1]["content"] == "- Alpha\n- Beta"
    assert saved_flag["count"] == 1

    # Skip clears pending state cleanly.
    baxx._pending_continuation = {"reply": "paused"}
    assert handle_continuation_post(h, app, "/api/chat/skip", {}) is True
    skip_payload, skip_status = sent[-1]
    assert skip_status == 200 and skip_payload["skipped"] is True
    assert baxx._pending_continuation is None


def test_app_js_exposes_interactive_continue_and_skip_buttons():
    js = (Path(__file__).resolve().parents[1] / "core" / "ui" / "static" / "app.js").read_text(encoding="utf-8")
    assert "function renderContinuationActions(" in js
    assert '"/api/chat/continue"' in js
    assert '"/api/chat/skip"' in js
    assert "continuation_pending" in js
