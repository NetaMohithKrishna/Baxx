"""Approach 7: Facts Bundle + Mandatory LLM 'Synthesis-Only' Mode & Grounding Guard.

Separates truth (Python) from voice/tone (local 7B LLM):
  - `FactsBundle` carries verified runtime facts and executed `tool_calls`.
  - `build_synthesis_prompt()` constrains the 7B to phrase ONLY those facts in
    the configured persona without claiming unexecuted side effects.
  - `validate_synthesis_output()` runs a fast (<1 ms) post-generation check to
    catch hallucinated file writes/deletes, contradicted privacy levels, and
    fabricated MCP acronyms before returning a reply to the user.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


TRUSTED_SOURCE_KINDS: frozenset[str] = frozenset({"runtime_state", "tool_verified", "user"})


@dataclass(frozen=True)
class FactsBundle:
    source: str
    facts: dict[str, Any] = field(default_factory=dict)
    tool_calls: tuple[str, ...] = ()
    persona_hint: str = ""
    source_kind: str = "runtime_state"


_SIDE_EFFECT_CLAIM_RE = re.compile(
    r"\b(?:"
    r"file\s+`?[^`\n]{1,120}`?\s+has\s+been\s+(?:created|written|saved|deleted|removed)"
    r"|directory\s+`?[^`\n]{1,120}`?\s+has\s+been\s+(?:recursively\s+)?(?:deleted|removed)"
    r"|successfully\s+(?:wrote|created|deleted|removed)\s+(?:the\s+)?(?:file|directory)"
    r"|i\s+(?:have\s+)?(?:created|deleted|removed|wrote)\s+(?:the\s+)?(?:file|directory)\s+`?[~/]"
    r")",
    re.IGNORECASE,
)

_BAD_MCP_ACRONYM_RE = re.compile(
    r"\b(?:microservice\s+control\s+panel|mattermost\s+command\s+plugin|multi[- ]cloud\s+platform)\b",
    re.IGNORECASE,
)

_PRIVACY_ANY_CLAIM_RE = re.compile(
    r"\bprivacy[\s_]+level\s*(?::|=|is(?:\s+currently)?(?:\s+set\s+to)?)\s*[\"']?any[\"']?\b",
    re.IGNORECASE,
)

_UNGROUNDED_LIVE_CLAIM_RE = re.compile(
    r"\b(?:"
    r"(?:today(?:'s)?\s+weather|weather\s+(?:today|outside|forecast))\s+(?:is|will\s+be|looks)\b"
    r"|(?:you\s+have|user\s+has)\s+an\s+upcoming\s+meeting\s+at\s+\d"
    r")",
    re.IGNORECASE,
)


def build_synthesis_prompt(user_input: str, bundle: FactsBundle) -> str:
    """Build a strict synthesis-only prompt separating Python truth from 7B voice."""
    if bundle.source_kind not in TRUSTED_SOURCE_KINDS:
        raise ValueError(
            f"Untrusted FactsBundle source_kind={bundle.source_kind!r}; "
            f"allowed={sorted(TRUSTED_SOURCE_KINDS)}"
        )
    facts_json = json.dumps(bundle.facts, ensure_ascii=False, indent=2)
    tools_str = ", ".join(bundle.tool_calls) if bundle.tool_calls else "none"
    persona_line = f"Tone/persona: {bundle.persona_hint}\n" if bundle.persona_hint else ""
    return (
        "You are phrasing verified runtime facts for the user.\n"
        f"{persona_line}"
        "Rules (strict):\n"
        "1. State ONLY facts present in VERIFIED_FACTS below. Do not invent numbers, files, notes, or commits.\n"
        "2. Do NOT claim any file/directory/command was created, written, deleted, or run unless listed in TOOL_CALLS.\n"
        "3. MCP always stands for Model Context Protocol.\n"
        f"SOURCE: {bundle.source}\n"
        f"TOOL_CALLS: {tools_str}\n"
        f"VERIFIED_FACTS:\n{facts_json}\n"
        f"USER_REQUEST: {user_input.strip()}\n"
        "REPLY:"
    )


_FENCED_CODE_RE = re.compile(r"```.*?```", re.S)
_DOUBLE_QUOTED_EXAMPLE_RE = re.compile(r'"[^"\n]{1,180}"')


def _strip_code_and_quotes(text: str) -> str:
    """Ignore fenced code blocks and quoted tutorial examples to avoid false refusals."""
    cleaned = _FENCED_CODE_RE.sub(" ", text or "")
    cleaned = _DOUBLE_QUOTED_EXAMPLE_RE.sub(" ", cleaned)
    return cleaned


def validate_synthesis_output(reply: str, bundle: FactsBundle) -> tuple[bool, list[str]]:
    """Return (ok, violations) for a generated reply against verified `FactsBundle`."""
    text = (reply or "").strip()
    if not text:
        return True, []

    unquoted = _strip_code_and_quotes(text)
    violations: list[str] = []

    if not bundle.tool_calls and _SIDE_EFFECT_CLAIM_RE.search(unquoted):
        violations.append("hallucinated_side_effect_without_tool_call")

    if bundle.facts.get("privacy_level") == "local_only" and _PRIVACY_ANY_CLAIM_RE.search(unquoted):
        violations.append("contradicted_privacy_level_local_only")

    if _BAD_MCP_ACRONYM_RE.search(unquoted):
        violations.append("fabricated_mcp_acronym")

    if not bundle.tool_calls and _UNGROUNDED_LIVE_CLAIM_RE.search(unquoted):
        violations.append("ungrounded_live_weather_or_calendar_claim")

    return (len(violations) == 0), violations


def render_facts_fallback(bundle: FactsBundle) -> str:
    """Deterministic safe fallback when the 7B violates grounding constraints."""
    lines = [f"Verified facts ({bundle.source}):"]
    for k, v in bundle.facts.items():
        lines.append(f"- {k}: {v}")
    if not bundle.tool_calls:
        lines.append("- Note: No write/delete/exec tool ran on this turn.")
    return "\n".join(lines)


def enforce_synthesis_guard(reply: str, bundle: FactsBundle) -> tuple[str, list[str]]:
    """Validate `reply`; replace with deterministic facts if grounding fails."""
    ok, violations = validate_synthesis_output(reply, bundle)
    if ok:
        return reply, []
    return render_facts_fallback(bundle), violations


_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.IGNORECASE | re.S)


def strip_json_fences_if_strict(user_input: str, reply: str) -> str:
    """When user explicitly asks for JSON output (L04), unwrap ```json fences only if body parses."""
    if not re.search(
        r"\b(?:strictly\s+)?valid\s+json\b|\braw\s+json\s+only\b|\bjson\s+only\b"
        r"|\b(?:return|output|reply\s+(?:with|in|as)|format\s+as)\s+json\b|\bas\s+json\b",
        user_input or "",
        re.IGNORECASE,
    ):
        return reply
    m = _JSON_FENCE_RE.match(reply or "")
    if not m:
        return reply
    inner = m.group(1).strip()
    try:
        json.loads(inner)
        return inner
    except json.JSONDecodeError:
        return reply
