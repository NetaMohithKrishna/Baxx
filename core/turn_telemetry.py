"""Per-turn structured telemetry accumulator via ContextVar (zero VRAM, thread-safe).

Collects 6 lightweight diagnostic fields without coupling subsystems together:
  1. route_tier & route_reason (tier0/tier1/tier2/tier3/fallback + why)
  2. guard_events (list of boundary/grounding guards that fired)
  3. evidence_funnel (fetched -> dropped_noise -> kept counts)
  4. provider_outcomes (provider -> found / empty_confirmed / unavailable:reason)
  5. memory_hits (retrieved memory count & short keys)
  6. coding_phase_ms (static_ruff, pytest, etc. durations in ms)
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

_CURRENT_TELEMETRY: ContextVar[dict[str, Any] | None] = ContextVar(
    "baxx_turn_telemetry",
    default=None,
)


def _fresh_bag() -> dict[str, Any]:
    return {
        "route_tier": "",
        "route_reason": "",
        "guard_events": [],
        "evidence_funnel": {"fetched": 0, "dropped_noise": 0, "kept": 0},
        "provider_outcomes": [],
        "memory_hit_count": 0,
        "memory_hit_keys": [],
        "coding_phase_ms": {},
    }


@contextmanager
def capture_turn_telemetry() -> Iterator[dict[str, Any]]:
    """Scope a fresh per-turn telemetry bag; yields the mutable dict."""
    bag = _fresh_bag()
    token = _CURRENT_TELEMETRY.set(bag)
    try:
        yield bag
    finally:
        _CURRENT_TELEMETRY.reset(token)


def get_turn_telemetry() -> dict[str, Any] | None:
    return _CURRENT_TELEMETRY.get()


def snapshot_turn_telemetry() -> dict[str, Any]:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None:
        return {}
    return {
        "route_tier": bag["route_tier"],
        "route_reason": bag["route_reason"],
        "guard_events": list(bag["guard_events"]),
        "evidence_funnel": dict(bag["evidence_funnel"]),
        "provider_outcomes": list(bag["provider_outcomes"]),
        "memory_hit_count": int(bag["memory_hit_count"]),
        "memory_hit_keys": list(bag["memory_hit_keys"]),
        "coding_phase_ms": dict(bag["coding_phase_ms"]),
    }


def record_route_decision(tier: str, reason: str) -> None:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None:
        return
    bag["route_tier"] = str(tier or "")
    bag["route_reason"] = str(reason or "")[:160]


def record_guard_event(event: str) -> None:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None or not event:
        return
    ev = str(event)[:120]
    if ev not in bag["guard_events"] and len(bag["guard_events"]) < 40:
        bag["guard_events"].append(ev)


def record_evidence_funnel(*, fetched: int, dropped_noise: int, kept: int) -> None:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None:
        return
    bag["evidence_funnel"] = {
        "fetched": int(fetched),
        "dropped_noise": int(dropped_noise),
        "kept": int(kept),
    }


def record_provider_outcome(provider: str, status: str, reason: str = "") -> None:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None:
        return
    entry = f"{provider}:{status}" + (f"({reason[:60]})" if reason else "")
    if len(bag["provider_outcomes"]) < 24:
        bag["provider_outcomes"].append(entry)


def record_memory_hits(keys: list[str] | tuple[str, ...]) -> None:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None:
        return
    clean = [str(k)[:48] for k in keys if k]
    bag["memory_hit_count"] = len(clean)
    bag["memory_hit_keys"] = clean[:12]


def record_coding_phase(phase: str, ms: float) -> None:
    bag = _CURRENT_TELEMETRY.get()
    if bag is None or not phase:
        return
    prev = float(bag["coding_phase_ms"].get(phase, 0.0))
    bag["coding_phase_ms"][phase] = round(prev + max(0.0, float(ms)), 1)
