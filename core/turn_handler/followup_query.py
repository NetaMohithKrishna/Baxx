"""Unified zero-LLM follow-up query resolver shared across research routes.

Turns bare search directives ("do that web search", "look it up") and
pronoun-dependent follow-ups ("How is the stock price of this compared to 3
years ago?") into self-contained queries using the recent conversation topic.
Standalone queries pass through unchanged in <1 ms with 0 LLM calls.
"""

from __future__ import annotations

import re
from typing import Any

_BARE_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+|ok(?:ay)?\s+|yes\s+)?(?:do|run|perform|try|make)\s+(?:that|the|a)?\s*(?:web\s+)?search\s*[.!?]*\s*$"
    r"|^\s*(?:please\s+)?(?:search|look\s+up|google|check)(?:\s+(?:that|it|this))?(?:\s+(?:online|on\s+the\s+web))?(?:\s+(?:and\s+then|and|then)\s+(?:tell\s+me|explain|answer|check|confirm|reply|show(?:\s+me)?))?\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_PRONOUN_REF_RE = re.compile(r"\b(?:this|that|it|its|these|those|them|the\s+same)\b", re.IGNORECASE)
_META_NOISE_RE = re.compile(
    r"^\s*(?:yes|ok|okay|sure|yep|yeah|no|nope|do\s+that\s+web\s+search|search\s+it|search\s+that|look\s+it\s+up)\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def _recent_user_messages(baxx: Any, *, max_items: int = 6) -> list[str]:
    conv = getattr(baxx, "conversation", None)
    msgs = getattr(conv, "messages", None)
    if not isinstance(msgs, list):
        return []
    out: list[str] = []
    for m in reversed(msgs):
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or m.get("who") or "").lower()
        if role != "user":
            continue
        txt = str(m.get("content") or m.get("text") or "").strip()
        if txt:
            out.append(txt)
        if len(out) >= max_items:
            break
    return out


def _pick_prior_topic(current_query: str, baxx: Any) -> str:
    cur_low = (current_query or "").strip().lower()
    for prev in _recent_user_messages(baxx):
        if prev.lower() == cur_low:
            continue
        if _META_NOISE_RE.match(prev):
            continue
        cleaned = re.sub(r"^(?:search\s+(?:about|for)\s+|tell\s+me\s+about\s+|what\s+is\s+|what\s+are\s+)", "", prev, flags=re.IGNORECASE).strip(" ?.!")
        if len(cleaned) >= 4:
            return cleaned[:120]
    return ""


def resolve_followup_query(query: str, baxx: Any) -> str:
    """Resolve bare/pronoun follow-up queries against recent user conversation topic."""
    q = str(query or "").strip()
    if not q or baxx is None:
        return q
    if _BARE_SEARCH_RE.match(q):
        topic = _pick_prior_topic(q, baxx)
        return topic if topic else q
    if _PRONOUN_REF_RE.search(q) and len(q.split()) <= 16:
        topic = _pick_prior_topic(q, baxx)
        if topic and topic.lower() not in q.lower():
            return f"{topic} — {q}"
    return q
