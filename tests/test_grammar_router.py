"""Unit tests for Approach 6: GBNF Grammar-Constrained JSON Router (Tier 3)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.grammar_router import (
    ROUTER_GBNF_GRAMMAR,
    ROUTER_ROUTES,
    GrammarRouter,
    parse_grammar_decision,
)
from core.llm import LLM


def test_grammar_contains_all_routes():
    for r in ROUTER_ROUTES:
        assert f'\\"{r}\\"' in ROUTER_GBNF_GRAMMAR
    assert "needs_clarification" in ROUTER_GBNF_GRAMMAR
    assert "needs_llm_synthesis" in ROUTER_GBNF_GRAMMAR


def test_parse_grammar_decision_valid_and_invalid():
    ok = parse_grammar_decision('{"route":"mcp_status","needs_clarification":false,"needs_llm_synthesis":false}')
    assert ok.valid is True
    assert ok.route == "mcp_status"
    assert ok.needs_clarification is False
    assert ok.needs_llm_synthesis is False

    bad_enum = parse_grammar_decision('{"route":"hack_planet","needs_clarification":false,"needs_llm_synthesis":false}')
    assert bad_enum.valid is False
    assert bad_enum.route == "llm_synthesis"

    corrupt = parse_grammar_decision("NOT_JSON <<<corrupt>>>")
    assert corrupt.valid is False


def test_grammar_router_uses_complete_fn_and_handles_error():
    seen = {}

    def _fake_complete(prompt: str, grammar: str) -> str:
        seen["prompt"] = prompt
        seen["grammar"] = grammar
        return '{"route":"repo_provenance","needs_clarification":false,"needs_llm_synthesis":false}'

    dec = GrammarRouter(complete_fn=_fake_complete).route("which commit hash is running?")
    assert dec.valid is True and dec.route == "repo_provenance"
    assert "which commit hash is running?" in seen["prompt"]
    assert seen["grammar"] == ROUTER_GBNF_GRAMMAR

    def _boom(_p: str, _g: str) -> str:
        raise RuntimeError("llama-server offline")

    fb = GrammarRouter(complete_fn=_boom).route("anything")
    assert fb.valid is False and fb.route == "llm_synthesis"


def test_llm_build_completion_payload_grammar_optional():
    p_no_g = LLM._build_completion_payload("hello", max_tokens=16, temperature=0.0)
    assert "grammar" not in p_no_g

    p_g = LLM._build_completion_payload("hello", max_tokens=16, temperature=0.0, grammar=ROUTER_GBNF_GRAMMAR)
    assert p_g["grammar"] == ROUTER_GBNF_GRAMMAR
    assert p_g["n_predict"] == 16
    assert p_g["temperature"] == 0.0


def test_grammar_router_bounded_single_retry():
    calls = []

    def _flaky(_p: str, grammar: str) -> str:
        calls.append(bool(grammar))
        if len(calls) == 1:
            return "NOT_JSON"
        return '{"route":"privacy_and_cloud","needs_clarification":false,"needs_llm_synthesis":false}'

    dec = GrammarRouter(complete_fn=_flaky).route("check privacy")
    assert dec.valid is True and dec.route == "privacy_and_cloud"
    assert calls == [True, False]


def test_turn_handler_triggers_tier3_only_on_tier2_clarify(monkeypatch):
    import types
    import core.grammar_router as gr_mod
    import core.semantic_router as sr_mod
    from core.turn_handler import _resolve_route_and_prechecks

    tier3_calls = []

    class _FakeGrammarRouter:
        def __init__(self, llm=None, **_kw):
            pass

        def route(self, text: str):
            tier3_calls.append(text)
            return gr_mod.GrammarRouteDecision(
                route="clarify",
                needs_clarification=True,
                needs_llm_synthesis=False,
                valid=True,
            )

    class _FakeRouter:
        def route(self, _text, previous_user="", previous_intent=None):
            return "llm", {"intent": "general"}

    class _FakeBaxx:
        _enable_semantic_router = True
        _enable_grammar_router = False
        _pending_continuation = None
        llm = object()
        router = _FakeRouter()
        trace_bus = None

        def _check_safety_guard(self, _text):
            return None

        def _try_explicit_mcp(self, _text):
            return False, "", ""

        def _looks_like_coding_task(self, _text):
            return False

        def _trace_step(self, *_a, **_kw):
            pass

        def _record_turn(self, *_a, **_kw):
            pass

    monkeypatch.setattr(gr_mod, "GrammarRouter", _FakeGrammarRouter)

    # Tier 2 returns "none" -> Tier 3 must NOT run (0 ms tax on normal chat).
    monkeypatch.setattr(
        sr_mod,
        "get_semantic_router",
        lambda: types.SimpleNamespace(
            route=lambda _t: sr_mod.SemanticRouteMatch("", 0.1, 0.0, 0.1, "none")
        ),
    )
    req1 = types.SimpleNamespace(route="")
    dec_none = _resolve_route_and_prechecks(_FakeBaxx(), "tell me a joke about cats", "", None, req1, False)
    assert dec_none.handled_early is False
    assert tier3_calls == []

    # Tier 2 returns "clarify" -> Tier 3 MUST run.
    monkeypatch.setattr(
        sr_mod,
        "get_semantic_router",
        lambda: types.SimpleNamespace(
            route=lambda _t: sr_mod.SemanticRouteMatch("privacy_and_cloud", 0.48, 0.44, 0.04, "clarify")
        ),
    )
    req2 = types.SimpleNamespace(route="")
    dec_clar = _resolve_route_and_prechecks(_FakeBaxx(), "can stuff leave here?", "", None, req2, False)
    assert dec_clar.handled_early is True
    assert dec_clar.route == "closed_world_guard"
    assert tier3_calls == ["can stuff leave here?"]
