"""Deterministic Tier 1/2 route handlers package facade."""

from __future__ import annotations

import re
from typing import Any

from core.handler_registry import get_registry

from .math_date_handlers import (
    _handle_calc_and_remember,
    _handle_closed_world_guard,
    _handle_date_between,
    _handle_div_by_zero,
    _handle_unit_conversion,
)
from .status_handlers import (
    DeterministicResult,
    _HandlerFn,
    _handle_mcp_status,
    _handle_obsidian_list_scoped,
    _handle_open_reports,
    _handle_privacy_and_cloud,
    _handle_repo_provenance,
    _handle_security_contract,
)


# Backwards-compatible tuple snapshot derived from the central registry.
_HANDLERS: tuple[_HandlerFn, ...] = tuple(
    spec.execute for spec in get_registry().all_specs(include_disabled=True)
)


def dispatch_deterministic(baxx: Any, user_input: str) -> DeterministicResult | None:
    """Run ordered enabled builtin deterministic handlers; return first match or None.

    External (`mcp` / `plugin`) specs are tool executors, not raw-text Tier 1
    regex handlers, so they are skipped here.
    """
    from core.turn_telemetry import record_route_decision

    for spec in get_registry().all_specs():
        if spec.source != "builtin":
            continue
        res = spec.execute(baxx, user_input)
        if res is not None:
            record_route_decision("tier1", f"handler:{spec.name}")
            return res
    return None


def looks_multi_part_or_conceptual(text: str) -> bool:
    """True when a prompt looks conceptual/comparative rather than a pure status check."""
    low = (text or "").lower()
    if re.search(r"\b(?:explain\s+how|compare|difference\s+between|pros\s+and\s+cons|tutorial|write\s+code|example\s+of|brainstorm|server\s+ideas?)\b", low):
        return True
    if re.search(r"\band\s+(?:also\s+)?(?:explain|summarize|compare|write|design|build)\b", low):
        return True
    return False


_FALLBACK_SUPPRESS_RE = re.compile(
    r"\b(?:official\s+doc(?:s|umentation)?|man\s*page|check\s+.{0,25}\bdocumentation\b"
    r"|search\s+github|find\s+(?:github|repo)"
    r"|call\s+disabled\s+tool|mcp:[a-z0-9_:-]+)\b",
    re.IGNORECASE,
)


def dispatch_by_category(baxx: Any, category: str, user_input: str) -> DeterministicResult | None:
    """Directly invoke a registered handler selected by Tier 2/3 in O(1).

    Returns None for multi-part/conceptual prompts so callers don't silently drop
    the user's second clause, and never forces `fallback_prompt` when a handler
    declines an external doc/search or disabled-tool invocation prompt.
    """
    if looks_multi_part_or_conceptual(user_input):
        return None
    spec = get_registry().get(category)
    if spec is None or spec.source != "builtin" or (not spec.allow_grammar and not spec.allow_semantic):
        return None
    res = spec.execute(baxx, user_input)
    if res is None and spec.fallback_prompt:
        if _FALLBACK_SUPPRESS_RE.search(user_input or ""):
            from core.turn_telemetry import record_guard_event
            record_guard_event(f"fallback_prompt_suppressed:{category}")
        else:
            res = spec.execute(baxx, spec.fallback_prompt)
    if res is not None:
        from core.turn_telemetry import record_route_decision
        record_route_decision("tier2", f"category:{category}")
    return res
