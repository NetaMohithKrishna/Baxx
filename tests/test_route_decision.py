"""Tests for Slice 1 of the unified RouteDecision pipeline & strict handler acceptance."""

from __future__ import annotations

from types import SimpleNamespace

from core.deterministic_handlers import dispatch_by_category
from core.route_decision import RouteDecision, make_decision
from core.turn_telemetry import capture_turn_telemetry, snapshot_turn_telemetry


def test_route_decision_emits_telemetry():
    with capture_turn_telemetry():
        dec = make_decision(
            "safety_guard",
            "tier0",
            "safety_guard",
            evidence_required="none",
            handled_early=True,
        )
        assert isinstance(dec, RouteDecision)
        assert dec.action == "safety_guard"
        assert dec.tier == "tier0"
        assert dec.handled_early is True
        snap = snapshot_turn_telemetry()
        assert snap["route_tier"] == "tier0"
        assert snap["route_reason"] == "safety_guard"


def test_strict_handler_acceptance_never_substitutes_fallback_prompt():
    baxx = SimpleNamespace(tool_gate=SimpleNamespace(mode="enforce"), mcp_manager=None)
    # Previously hijacked by fallback_prompt when MiniLM picked the wrong category.
    for category, prompt in (
        ("mcp_status", "Fetch http://localhost:8080/api/status"),
        ("mcp_status", "Search GitHub for Model Context Protocol"),
        ("mcp_status", "Call disabled tool mcp:srv1:noop."),
        ("security_contract", "Check official documentation for bubblewrap --unshare-net isolation."),
        ("mcp_status", "Completely unrelated prompt about cooking pasta"),
    ):
        assert dispatch_by_category(baxx, category, prompt) is None, (category, prompt)
