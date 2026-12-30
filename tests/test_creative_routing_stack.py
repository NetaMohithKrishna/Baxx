"""Unit tests for the 5-part creative routing, caching, speculative search, style, and entity stack."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.research.entity_verify import extract_primary_entities, verify_evidence_matches_entities
from core.research.semantic_cache import SemanticSearchCache, classify_ttl_seconds
from core.turn_handler.logit_router import build_logit_prompt, classify_with_logits, parse_logit_probs
from core.turn_handler.speculative_search import SpeculativeSearch, should_speculate
from core.turn_handler.style_polish import strip_rag_plumbing_phrases


def test_logit_router_extracts_calibrated_probabilities() -> None:
    parsed = parse_logit_probs({
        "content": "S",
        "completion_probabilities": [{
            "probs": [
                {"tok_str": "S", "prob": 0.85},
                {"tok_str": "D", "prob": 0.12},
                {"tok_str": "C", "prob": 0.03},
            ]
        }],
    })
    assert parsed["label"] == "S"
    assert parsed["action"] == "web_search"
    assert parsed["p_search"] == 0.85

    b = SimpleNamespace(llm=SimpleNamespace(_build_completion_payload=lambda *a, **kw: {}))
    res = classify_with_logits(b, "What is a CVE?", call_fn=lambda _p: {"content": "D"})
    assert res is not None and res["label"] == "D" and res["p_search"] == 0.0
    assert "ONE letter ONLY" in build_logit_prompt("What is a CVE?")


def test_semantic_search_cache_ttl_and_roundtrip(tmp_path: Path) -> None:
    assert classify_ttl_seconds("Remember my city is Hyderabad") == 0
    assert classify_ttl_seconds("NVIDIA stock price today") == 600
    assert classify_ttl_seconds("Python 3.12 tomllib official docs") == 7 * 24 * 3600

    cache = SemanticSearchCache(db_path=tmp_path / "cache.db", dim=4)
    if not cache.enabled:
        pytest.skip("optional sqlite-vec not installed in this environment")
    assert cache.put("python tomllib docs", [1.0, 0.0, 0.0, 0.0], {"answer": "Added in 3.11"}) is True
    hit = cache.get([0.99, 0.01, 0.0, 0.0], max_distance=0.25)
    assert hit is not None and hit["payload"]["answer"] == "Added in 3.11"
    assert cache.get([0.0, 1.0, 0.0, 0.0], max_distance=0.25) is None
    assert cache.put("my name is Mohith", [0.5, 0.5, 0.0, 0.0], {"answer": "private"}) is False


def test_speculative_search_runs_and_returns_result() -> None:
    assert should_speculate(0.55) is True
    assert should_speculate(0.10) is False
    assert should_speculate(0.95) is False

    class _RM:
        def research(self, query: str, max_sources: int = 5):
            return SimpleNamespace(answer=f"result:{query}")

    b = SimpleNamespace(_get_research_manager=lambda: _RM())
    spec = SpeculativeSearch(b, "pytest latest release")
    try:
        assert spec.take(timeout_s=2.0) == "result:pytest latest release"
    finally:
        spec.close()


def test_style_polish_strips_rag_plumbing_phrases() -> None:
    raw = "The price is not explicitly stated in the provided evidence."
    polished = strip_rag_plumbing_phrases(raw)
    assert "provided evidence" not in polished.lower()
    assert "not confirmed in the latest sources" in polished.lower()

    raw2 = "To provide you with the latest answer, Python 3.11 added tomllib."
    assert not strip_rag_plumbing_phrases(raw2).lower().startswith("to provide you with")


def test_entity_verify_catches_servicenow_vs_nvidia_mismatch() -> None:
    ents = extract_primary_entities("How is the NVIDIA stock price now compared to 3 years ago?")
    assert "NVIDIA" in ents and "now" not in [e.lower() for e in ents]

    ok, missing, retry_q = verify_evidence_matches_entities(
        "NVIDIA stock price now",
        "ServiceNow, Inc. (NOW) 3-year return is 43.82%.",
    )
    assert ok is False
    assert "NVIDIA" in missing
    assert "NVIDIA" in retry_q and "stock price" in retry_q

    ok2, _, _ = verify_evidence_matches_entities(
        "NVIDIA stock price now",
        "NVIDIA Corporation (NVDA) closed at $140.11.",
    )
    assert ok2 is True


def test_research_answer_accepts_from_cache_flag() -> None:
    from core.research.synthesizer import ResearchAnswer

    a = ResearchAnswer(answer="cached reply", evidence=tuple(), from_cache=True)
    assert a.from_cache is True
    assert ResearchAnswer(answer="fresh reply", evidence=tuple()).from_cache is False
