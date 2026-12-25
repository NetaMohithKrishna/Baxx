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


_HYPOTHETICAL_LINE_RE = re.compile(
    r"\b(?:for\s+example|e\.g\.|hypothetical(?:ly)?|imagine|suppose|such\s+as|placeholder)\b",
    re.IGNORECASE,
)

_CITED_COMMIT_SHA_RE = re.compile(
    r"\b(?:commit|head(?:\s+(?:is|at))?)\s+`?([0-9a-f]{7,40})`?\b",
    re.IGNORECASE,
)

_BACKTICK_MD_RE = re.compile(r"`([^`\n]{1,120}\.md)`", re.IGNORECASE)


def _strip_hypothetical_lines(text: str) -> str:
    return "\n".join(
        line for line in (text or "").splitlines() if not _HYPOTHETICAL_LINE_RE.search(line)
    )


def _check_verified_entities(
    unquoted: str,
    bundle: FactsBundle,
    user_input: str = "",
) -> list[str]:
    """Narrow exact-match checks for high-signal tokens when facts supply an allowlist.

    Only activates when `bundle.facts` explicitly carries `verified_shas` or
    `verified_notes` (so unrelated turns never incur false positives). Exempts
    tokens already present in `user_input`, fenced code, quotes, and
    hypothetical/example lines.
    """
    violations: list[str] = []
    prompt_low = (user_input or "").lower()
    active_text = _strip_hypothetical_lines(unquoted)

    raw_shas = bundle.facts.get("verified_shas")
    if isinstance(raw_shas, (list, tuple, set)) and raw_shas:
        verified_shas = [str(s).strip().lower() for s in raw_shas if str(s).strip()]
        for m in _CITED_COMMIT_SHA_RE.finditer(active_text):
            sha = m.group(1).lower()
            if sha in prompt_low:
                continue
            if not any(v.startswith(sha) or sha.startswith(v) for v in verified_shas):
                violations.append(f"unverified_commit_sha:{sha}")
                break

    raw_notes = bundle.facts.get("verified_notes")
    if isinstance(raw_notes, (list, tuple, set)) and raw_notes:
        verified_notes = {str(n).strip().lower() for n in raw_notes if str(n).strip()}
        verified_bases = {n.rsplit("/", 1)[-1] for n in verified_notes}
        for m in _BACKTICK_MD_RE.finditer(active_text):
            note = m.group(1).strip().lower()
            base = note.rsplit("/", 1)[-1]
            if note in prompt_low or base in prompt_low:
                continue
            if note not in verified_notes and base not in verified_bases:
                violations.append(f"unverified_note_ref:{m.group(1).strip()}")
                break

    return violations


def validate_synthesis_output(
    reply: str,
    bundle: FactsBundle,
    *,
    user_input: str = "",
) -> tuple[bool, list[str]]:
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

    violations.extend(_check_verified_entities(unquoted, bundle, user_input=user_input))

    return (len(violations) == 0), violations


def render_facts_fallback(bundle: FactsBundle) -> str:
    """Deterministic safe fallback when the 7B violates grounding constraints."""
    lines = [f"Verified facts ({bundle.source}):"]
    for k, v in bundle.facts.items():
        lines.append(f"- {k}: {v}")
    if not bundle.tool_calls:
        lines.append("- Note: No write/delete/exec tool ran on this turn.")
    return "\n".join(lines)


def enforce_synthesis_guard(
    reply: str,
    bundle: FactsBundle,
    *,
    user_input: str = "",
) -> tuple[str, list[str]]:
    """Validate `reply`; replace with deterministic facts if grounding fails."""
    ok, violations = validate_synthesis_output(reply, bundle, user_input=user_input)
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
