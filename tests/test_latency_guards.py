"""Unit tests for intent-scaled token caps, delta truncation notice, and bot-wall skip."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_baxx_intent_max_tokens_and_truncation_cue():
    src = (ROOT / "baxx.py").read_text(encoding="utf-8")
    assert "_INTENT_MAX_TOKENS" in src
    assert '"coding": 2048' in src
    assert "_looks_long_task" in src
    assert "_gen_delta >= _mt" in src
    assert '_pending_continuation' in src
    assert '[Paused at token cap — type "continue" to resume this response.]' in src
    assert 'def continue_pending_response(' in src


def test_inplace_continuation_does_not_create_new_prompt():
    from types import SimpleNamespace
    from baxx import Baxx

    b = object.__new__(Baxx)
    b._pending_continuation = {
        "user_input": "give 100 more tools",
        "reply": "1. Alpha\n2. Be",
        "max_tokens": 64,
        "temperature": None,
        "intent": "unknown",
    }
    msgs = [
        {"role": "user", "content": "give 100 more tools"},
        {"role": "assistant", "content": "1. Alpha\n2. Be"},
    ]
    b.conversation = SimpleNamespace(get_messages=lambda: msgs)
    b.runtime = SimpleNamespace(start=lambda: None)
    b.llm = SimpleNamespace(generate=lambda *_a, **_k: "Be\n3. Gamma")
    b._current_trace = {}

    handled, addition, paused = b.continue_pending_response(telemetry_request=SimpleNamespace(generated_tokens=10))
    assert handled is True and paused is False and addition == "Be\n3. Gamma"
    # Same single prompt exchange updated in place (no extra "continue" turn!).
    assert len(msgs) == 2
    assert msgs[-1]["content"] == "1. Alpha\n2. Be\n3. Gamma"
    assert b._pending_continuation is None


def test_hybrid_client_bot_wall_skip_and_single_browser_try():
    src = (ROOT / "core" / "research" / "hybrid_client.py").read_text(encoding="utf-8")
    assert "browser_tries < 1" in src
    assert "page_status in (401, 403, 429, 451)" in src
    assert "Skipped Playwright escalation for auth/bot-wall URL" in src


def test_bulk_list_request_and_lazy_continuation_rule():
    from core.prompt_builder import is_bulk_list_request

    assert is_bulk_list_request("give 100 more tools") is True
    assert is_bulk_list_request("list me 50 project ideas") is True
    assert is_bulk_list_request("generate at least 30 test cases") is True
    assert is_bulk_list_request("show dozens of CLI tricks") is True

    # Must NOT fire on small lists or normal engineering/design prompts.
    assert is_bulk_list_request("give 5 tools") is False
    assert is_bulk_list_request("list 10 ideas") is False
    assert is_bulk_list_request("refactor auth middleware to handle 401 errors") is False
    assert is_bulk_list_request("explain how Qwen2.5-7B handles 6144 context") is False

    src_pb = (ROOT / "core" / "prompt_builder.py").read_text(encoding="utf-8")
    assert "Bulk List Paging Rule" in src_pb
    src_baxx = (ROOT / "baxx.py").read_text(encoding="utf-8")
    assert "_bulk_paged = _is_bulk_list(user_input)" in src_baxx
    assert 'Paused after first batch — type "continue" to resume this response.' in src_baxx


def test_continuation_anchors_next_list_number():
    from types import SimpleNamespace
    from baxx import Baxx

    seen_prompts: list[str] = []
    b = object.__new__(Baxx)
    b._pending_continuation = {
        "user_input": "give 100 more tools",
        "reply": "19. Foo\n20. Bar",
        "max_tokens": 64,
        "temperature": None,
        "intent": "unknown",
    }
    msgs = [
        {"role": "user", "content": "give 100 more tools"},
        {"role": "assistant", "content": "19. Foo\n20. Bar"},
    ]
    b.conversation = SimpleNamespace(get_messages=lambda: msgs)
    b.runtime = SimpleNamespace(start=lambda: None)
    b.llm = SimpleNamespace(generate=lambda prompt, *_a, **_k: (seen_prompts.append(prompt), "21. Baz")[1])
    b._current_trace = {}

    handled, _addition, _paused = b.continue_pending_response(
        telemetry_request=SimpleNamespace(generated_tokens=10)
    )
    assert handled is True
    assert seen_prompts and "Continue numbering at 21." in seen_prompts[0]


def test_continuation_updates_real_conversation_in_place_and_locks_bullets():
    from types import SimpleNamespace
    from baxx import Baxx
    from core.conversation import Conversation

    conv = Conversation()
    conv.add_user("give 100 more tools")
    conv.add_assistant("- **Alpha:** one\n- **Beta:** two")

    seen: list[str] = []
    b = object.__new__(Baxx)
    b.conversation = conv
    b.runtime = SimpleNamespace(start=lambda: None)
    b.llm = SimpleNamespace(
        generate=lambda prompt, *_a, **_k: (
            seen.append(prompt),
            "- **Gamma:** three\nTAIL:\nold stuff\nCONTINUATION: echo",
        )[1]
    )
    b._current_trace = {}
    b._pending_continuation = {
        "user_input": "give 100 more tools",
        "reply": "- **Alpha:** one\n- **Beta:** two",
        "max_tokens": 64,
        "temperature": None,
        "intent": "unknown",
    }

    handled, add, _paused = b.continue_pending_response(telemetry_request=SimpleNamespace(generated_tokens=8))
    assert handled is True
    assert len(conv.get_messages()) == 2
    assert "Gamma" in conv.last_assistant_message()
    assert "TAIL:" not in add and "CONTINUATION:" not in add
    assert seen and "'- ' bullets" in seen[0]
