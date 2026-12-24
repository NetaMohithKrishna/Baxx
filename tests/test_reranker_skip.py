"""Unit tests verifying IntentEngine._should_rerank skips tiny/non-routing prompts."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.intent_engine import IntentEngine


def test_should_rerank_skips_tiny_and_formatting_prompts():
    ie = object.__new__(IntentEngine)
    for q in (
        "give 100 more tools",
        'return strictly valid JSON: {"ok": true, "count": 3}',
        "write a 4-line status summary without repeating any sentence",
        "do not export this failed/noisy turn into LoRA training_pairs.jsonl",
        "ok",
        "hello world today",
    ):
        assert ie._should_rerank(q, "unknown") is False, f"Expected skip for {q!r}"


def test_should_rerank_keeps_real_ambiguous_unknown_prompts():
    ie = object.__new__(IntentEngine)
    assert ie._should_rerank("can you explain how these two systems interact together", "unknown") is True
    assert ie._should_rerank("tell me the difference between A and B", "unknown") is True
    assert ie._should_rerank("just an ordinary random sentence without cues", "unknown") is False
