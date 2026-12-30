"""Unit tests for the Tier 3 GBNF main open-ended action router."""

from __future__ import annotations

import os
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

from core.turn_handler.gbnf_action_router import (
    ACTION_GBNF,
    decide_open_ended_action,
    maybe_route_open_ended_with_gbnf,
)


@dataclass
class _FakeResearchAnswer:
    answer: str


def _make_baxx(history: list[tuple[str, str]] | None = None, rm=None):
    return SimpleNamespace(
        conversation=SimpleNamespace(
            messages=[{"role": r, "content": c} for r, c in (history or [])]
        ),
        llm=SimpleNamespace(_build_completion_payload=lambda *a, **kw: {}),
        _get_research_manager=(lambda: rm) if rm is not None else None,
    )


def test_gbnf_schema_contains_expected_actions() -> None:
    assert "web_search" in ACTION_GBNF
    assert "answer_direct" in ACTION_GBNF
    assert "clarify" in ACTION_GBNF


def test_gbnf_routes_web_search_with_clean_rewritten_query() -> None:
    seen_queries: list[str] = []

    class _RM:
        def research(self, query: str, max_sources: int = 5):
            seen_queries.append(query)
            return _FakeResearchAnswer(answer="NVIDIA (NVDA) 3-year trend is up [S1].")

    b = _make_baxx([("user", "What is the stock price of nvidia now?")], rm=_RM())
    ok, route, out = maybe_route_open_ended_with_gbnf(
        b,
        "How is the stock price of this now compared to previous 3 years",
        complete_fn=lambda _p: '{"action":"web_search","query":"NVIDIA NVDA stock price 3 year history"}',
    )
    assert ok is True
    assert route == "research"
    assert seen_queries == ["NVIDIA NVDA stock price 3 year history"]
    assert "NVIDIA" in out and "ResearchAnswer(" not in out


def test_gbnf_answer_direct_falls_through_to_llm() -> None:
    b = _make_baxx()
    ok, route, out = maybe_route_open_ended_with_gbnf(
        b,
        "Explain the difference between a process and a thread.",
        complete_fn=lambda _p: '{"action":"answer_direct","query":""}',
    )
    assert (ok, route, out) == (False, "", "")


def test_gbnf_respects_toolgate_denial() -> None:
    class _DeniedRM:
        def research(self, query: str, max_sources: int = 5):
            raise PermissionError("policy:deny")

    b = _make_baxx(rm=_DeniedRM())
    ok, route, out = maybe_route_open_ended_with_gbnf(
        b,
        "Ratings of ra one movie",
        complete_fn=lambda _p: '{"action":"web_search","query":"Ra.One movie ratings reviews"}',
    )
    assert ok is True and route == "safety_guard" and "ToolGate" in out


def test_gbnf_skips_strict_json_and_env_disable() -> None:
    b = _make_baxx()
    assert decide_open_ended_action(
        b,
        'Return ONLY valid JSON: {"ok": true}',
        complete_fn=lambda _p: (_ for _ in ()).throw(AssertionError("should skip")),
    ) is None
    with patch.dict(os.environ, {"BAXX_GBNF_MAIN_ROUTER": "0"}, clear=False):
        assert decide_open_ended_action(
            b,
            "What is the latest pytest release?",
            complete_fn=lambda _p: (_ for _ in ()).throw(AssertionError("should skip")),
        ) is None
    for local_q in (
        "Recall codename_z9 from earlier.",
        "How many lines are in missing_notes_88.py? Do not guess.",
        "Give me 26 concise Python profiling tips.",
    ):
        assert decide_open_ended_action(
            b,
            local_q,
            complete_fn=lambda _p: (_ for _ in ()).throw(AssertionError(f"should skip {local_q}")),
        ) is None
