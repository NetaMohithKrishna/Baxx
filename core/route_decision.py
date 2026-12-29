"""Typed single-pass RouteDecision contract for Baxx turn routing.

Provides one explicit decision object shared across routing tiers (tier0 ->
tier1 -> tier2 -> fallback) so every turn records its exact action, tier,
evidence requirement, and human-readable reason in one consistent shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from core.turn_telemetry import record_route_decision

RouteTier = Literal["tier0", "tier1", "tier2", "tier3", "fallback"]
EvidenceKind = Literal["none", "runtime_state", "tool_verified", "live_api_or_web", "memory"]


@dataclass(frozen=True)
class RouteDecision:
    action: str
    tier: RouteTier
    reason: str
    target: str = ""
    evidence_required: EvidenceKind = "none"
    handled_early: bool = False

    def emit_telemetry(self) -> None:
        """Record this decision into the active per-turn telemetry context."""
        record_route_decision(self.tier, self.reason)


def make_decision(
    action: str,
    tier: RouteTier,
    reason: str,
    *,
    target: str = "",
    evidence_required: EvidenceKind = "none",
    handled_early: bool = False,
) -> RouteDecision:
    """Construct a RouteDecision and immediately emit its telemetry."""
    decision = RouteDecision(
        action=action,
        tier=tier,
        reason=reason,
        target=target,
        evidence_required=evidence_required,
        handled_early=handled_early,
    )
    decision.emit_telemetry()
    return decision
