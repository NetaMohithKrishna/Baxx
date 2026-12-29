"""Unit tests for the Python-owned bulk-list paging cursor in core/baxx_llm.py."""

from __future__ import annotations

from types import SimpleNamespace

from core.baxx_llm import (
    _compute_paging_cursor,
    _extract_requested_total,
    continue_pending_response,
)


def test_extract_requested_total_and_cursor():
    assert _extract_requested_total("Give me 100 CLI tool ideas") == 100
    assert _extract_requested_total("List 25 tips for Python") == 25
    assert _extract_requested_total("Give me 3 tips") is None

    cur = _compute_paging_cursor("1. Alpha\n2. Beta\n3. Gamma", 30)
    assert cur == {"items_shown": 3, "next_start_index": 4, "requested_total": 30}


def test_continue_pending_response_advances_cursor_and_clears_at_total():
    seen_prompts: list[str] = []
    replies = iter([
        "16. Item sixteen\n17. Item seventeen\n20. Item twenty",
        "21. Item twenty-one\n30. Item thirty",
    ])

    def _fake_generate(prompt, telemetry_request=None, max_tokens=None, temperature=None):
        seen_prompts.append(prompt)
        return next(replies)

    baxx = SimpleNamespace(
        _pending_continuation={
            "user_input": "Give me 30 tips",
            "reply": "1. One\n15. Fifteen",
            "max_tokens": 512,
            "temperature": 0.2,
            "intent": "llm",
            "items_shown": 15,
            "next_start_index": 16,
            "requested_total": 30,
        },
        runtime=SimpleNamespace(start=lambda: None),
        llm=SimpleNamespace(generate=_fake_generate),
        conversation=SimpleNamespace(replace_last_assistant=lambda _txt: None),
        _current_trace={},
    )

    handled, _add, paused_again = continue_pending_response(baxx)
    assert handled is True and paused_again is True
    assert "Continue numbering at 16." in seen_prompts[-1]
    assert "items 16-30 of 30" in seen_prompts[-1]
    assert baxx._pending_continuation["items_shown"] == 20
    assert baxx._pending_continuation["next_start_index"] == 21

    handled2, _add2, paused_again2 = continue_pending_response(baxx)
    assert handled2 is True and paused_again2 is False
    assert "Continue numbering at 21." in seen_prompts[-1]
    assert baxx._pending_continuation is None
