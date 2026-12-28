"""Tests for the per-turn ContextVar telemetry accumulator (all 6 diagnostic fields)."""

from __future__ import annotations

from core.turn_telemetry import (
    capture_turn_telemetry,
    record_coding_phase,
    record_evidence_funnel,
    record_guard_event,
    record_memory_hits,
    record_provider_outcome,
    record_route_decision,
    snapshot_turn_telemetry,
)


def test_turn_telemetry_noop_outside_context():
    record_route_decision("tier1", "handler:privacy")
    record_guard_event("self_knowledge_intercept")
    record_evidence_funnel(fetched=3, dropped_noise=1, kept=2)
    record_provider_outcome("open_meteo", "unavailable", "timeout")
    record_memory_hits(["codename"])
    record_coding_phase("pytest", 42.5)
    assert snapshot_turn_telemetry() == {}


def test_turn_telemetry_captures_all_six_fields_and_resets():
    with capture_turn_telemetry() as bag:
        record_route_decision("tier1", "handler:mcp_status")
        record_guard_event("lora_disambiguated")
        record_guard_event("lora_disambiguated")  # deduplicated
        record_evidence_funnel(fetched=4, dropped_noise=2, kept=2)
        record_provider_outcome("open_meteo", "empty_confirmed")
        record_memory_hits(["proj_alpha", "port_cfg"])
        record_coding_phase("static_check", 12.3)
        record_coding_phase("pytest", 180.7)

        snap = snapshot_turn_telemetry()
        assert snap["route_tier"] == "tier1"
        assert snap["route_reason"] == "handler:mcp_status"
        assert snap["guard_events"] == ["lora_disambiguated"]
        assert snap["evidence_funnel"] == {"fetched": 4, "dropped_noise": 2, "kept": 2}
        assert snap["provider_outcomes"] == ["open_meteo:empty_confirmed"]
        assert snap["memory_hit_count"] == 2
        assert snap["memory_hit_keys"] == ["proj_alpha", "port_cfg"]
        assert snap["coding_phase_ms"] == {"static_check": 12.3, "pytest": 180.7}
        assert bag["route_tier"] == "tier1"

    assert snapshot_turn_telemetry() == {}
