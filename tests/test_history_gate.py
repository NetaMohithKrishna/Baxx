"""Unit tests for short-turn history gating & char budgeting in core/prompt_builder.py."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.prompt_builder import clip_history_messages, should_include_history


def test_should_include_history_blocks_cross_topic_bleed():
    # Real bleed pairs from the 100-prompt evaluation chat.
    assert should_include_history(
        "do not call the exact same read tool with identical args 3 times in a row",
        "check benchmark count (26), subtract 6 new cases, state baseline (20)",
    ) is False
    assert should_include_history(
        "answer only about Git; do not append PyCharm, Flask, or VSCode guides",
        "check benchmark count (26), subtract 6 new cases, state baseline (20)",
    ) is False
    assert should_include_history(
        "memory conflicts with the current prompt on output format; follow the current prompt",
        "list notes in my current account notes/Obsidian folder only",
    ) is False


def test_should_include_history_allows_anaphora_and_code_quote_bypass():
    assert should_include_history("explain that more", "what is bwrap?") is True
    assert should_include_history("fix line 2", "write a python parser") is True
    assert should_include_history("quote exact text", "summarize the report") is True
    assert should_include_history("anything", "prior", intent="follow_up") is True


def test_clip_history_messages_respects_budget_and_clips_assistant():
    msgs = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "A" * 500},
        {"role": "user", "content": "q2"},
        {"role": "assistant", "content": "B" * 500},
        {"role": "user", "content": "q3"},
        {"role": "assistant", "content": "C" * 500},
    ]
    clipped = clip_history_messages(msgs, max_messages=4, max_total_chars=450, max_assistant_chars=120)
    assert len(clipped) <= 4
    assert sum(len(m["content"]) for m in clipped) <= 450
    for m in clipped:
        if m["role"] == "assistant":
            assert len(m["content"]) <= 121  # 120 + ellipsis
