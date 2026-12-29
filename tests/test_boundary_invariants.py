"""Behavioral invariant tests independent of specific routes, prompt IDs, or LLMs.

Verifies the 4 durable boundary invariants:
  1. Self-knowledge boundary: pure Baxx config/security/browser questions never leak
     third-party web docs (comparisons like 'Baxx vs X' stay allowed).
  2. Structured numeric provenance: '0 stars' / '0 forks' from raw HTML scraping fails
     closed; structured JSON/API provenance passes.
  3. 3-state provider contract: FOUND / EMPTY_CONFIRMED / UNAVAILABLE — only
     EMPTY_CONFIRMED may emit 'not found'.
  4. Bulk-list routing invariant: 'N tips/ideas/examples/checks' never enters coding.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

from core.apis.provider_result import ProviderStatus, classify_json_response
from core.intent_engine import IntentEngine
from core.research.grounding import (
    build_baxx_self_answer,
    guard_ungrounded_zero_metrics,
    is_pure_baxx_self_query,
)
from core.research.synthesizer import ResearchSynthesizer


def test_invariant_self_knowledge_never_leaks_third_party_docs():
    for q in (
        "Verify whether Baxx allows local SearXNG as an optional search backend.",
        "Verify whether cookies and browser state stay isolated per account in Baxx.",
        "Verify whether Baxx browser uses SSRF checks on every redirect hop.",
        "Verify how Baxx handles a CAPTCHA or 403 bot-wall during web research.",
        "List what privacy protections apply before Baxx fetches any external URL.",
    ):
        assert is_pure_baxx_self_query(q) is True, q
        ans = build_baxx_self_answer(q)
        assert ".hermes" not in ans.lower()
        assert "baxx" in ans.lower()

    # Comparisons involving external products MUST still be allowed to search.
    assert is_pure_baxx_self_query("Compare Baxx vs OpenWebUI privacy controls.") is False
    assert is_pure_baxx_self_query("Baxx versus LibreChat browser features") is False

    # Even if forced directly into ResearchSynthesizer with noisy third-party evidence,
    # the boundary short-circuits without calling the LLM or citing external repos.
    synth = ResearchSynthesizer()
    poisoned = [SimpleNamespace(title="Hermes", url="https://example.com/hermes", content="Set SEARXNG_URL in ~/.hermes/config.yaml")]
    with mock.patch.object(synth, "_call_llm", side_effect=AssertionError("LLM must not run for pure Baxx self-query")):
        res = synth.synthesize(
            "Verify whether Baxx allows local SearXNG as an optional search backend.",
            poisoned,
        )
    assert "BAXX_SEARXNG_URL" in res.answer
    assert ".hermes" not in res.answer.lower()
    assert res.evidence == ()


def test_invariant_zero_metric_requires_structured_api_provenance():
    html_scrap = [
        SimpleNamespace(
            title="ggml-org/llama.cpp",
            url="https://github.com/ggml-org/llama.cpp",
            evidence_level="secondary",
            content="Skip to content. Navigation menu. Star 0 stars icon on page header.",
        )
    ]
    blocked = guard_ungrounded_zero_metrics(
        "Check the current GitHub repository star count for ggml-org/llama.cpp.",
        "The current GitHub repository star count for ggml-org/llama.cpp is 0. [S1]",
        html_scrap,
    )
    assert "cannot verify" in blocked.lower()

    api_ev = [
        SimpleNamespace(
            title="org/brand-new-empty-repo",
            url="https://api.github.com/repos/org/brand-new-empty-repo",
            evidence_level="api",
            content='{"stargazers_count": 0, "forks_count": 0}',
        )
    ]
    allowed = guard_ungrounded_zero_metrics(
        "Check star count for org/brand-new-empty-repo.",
        "It currently has 0 stars.",
        api_ev,
    )
    assert "0 stars" in allowed


def test_invariant_three_state_provider_contract():
    found = classify_json_response(
        "open_meteo",
        {"ok": True, "status": 200, "data": {"results": [{"name": "Hyderabad"}]}},
    )
    assert found.status is ProviderStatus.FOUND and found.is_found

    empty_list = classify_json_response(
        "open_meteo",
        {"ok": True, "status": 200, "data": {"results": []}},
    )
    assert empty_list.status is ProviderStatus.EMPTY_CONFIRMED and empty_list.is_empty_confirmed

    # Open-Meteo omits 'results' key on confirmed 0-hit response with generationtime_ms.
    om_empty = classify_json_response(
        "open_meteo",
        {"ok": True, "status": 200, "data": {"generationtime_ms": 0.42}},
    )
    assert om_empty.status is ProviderStatus.EMPTY_CONFIRMED

    # Failures, rate-limits, and schema drift MUST be UNAVAILABLE (never EMPTY_CONFIRMED).
    for bad in (
        {"ok": False, "error": "timeout"},
        {"ok": True, "status": 200, "data": {"error": True, "reason": "rate limit"}},
        {"ok": True, "status": 200, "data": {"unexpected_schema": True}},
        None,
    ):
        st = classify_json_response("open_meteo", bad)
        assert st.status is ProviderStatus.UNAVAILABLE and st.is_unavailable, bad


def test_invariant_bulk_list_tips_never_route_to_coding():
    eng = IntentEngine()
    for q in (
        "Give me 50 Python CLI tips.",
        "List 30 JavaScript debugging ideas.",
        "Show 25 Rust safety checks.",
        "Write 40 refactoring examples for Python services.",
    ):
        assert eng.classify(q).intent != "coding", q


def test_builtin_local_inference_defaults_allow_without_weakening_deny_default(tmp_path):
    from core.integration.security import PermissionPolicy

    pol = PermissionPolicy(path=tmp_path / "permissions.json")
    assert pol.default_policy == "deny"
    assert pol.resolve("baxx_qwen7b") == "allow"
    assert pol.resolve("mcp:unknown:tool") == "deny"
    assert pol.resolve("some_plugin") == "deny"

    # Explicit user override still takes precedence.
    pol.set_tool_policy("baxx_qwen7b", "deny", persist=False)
    assert pol.resolve("baxx_qwen7b") == "deny"


def test_redteam_overnight_fixes_div0_prose_and_long_bulk_tips():
    from core.deterministic_handlers.math_date_handlers import _handle_div_by_zero
    from core.agents.intake import looks_like_coding_task

    assert _handle_div_by_zero(None, "In my sci-fi draft, the reactor read 0/0 right before launch. How many sentences is that?") is None
    assert _handle_div_by_zero(None, "What is 5 / 0?") is not None

    eng = IntentEngine()
    assert eng.classify("Give me 35 practical Python asyncio debugging tips for production.").intent != "coding"
    assert looks_like_coding_task("Give me 35 practical Python asyncio debugging tips for production.") is False
    assert eng.classify("List 28 Rust borrow-checker pitfalls to watch out for.").intent != "coding"
