"""Entity-match verification for retrieved web evidence (kills ticker collisions).

Checks whether fetched snippets actually mention the target entity from the
user's question (e.g. 'NVIDIA' instead of 'ServiceNow' triggered by the word
'now'). Returns a clean entity-focused retry query when mismatched.
"""

from __future__ import annotations

import re

_STOPWORDS = {
    "what", "when", "where", "which", "who", "how", "why", "this", "that", "these",
    "those", "their", "there", "about", "with", "from", "into", "over", "under",
    "now", "today", "latest", "current", "currently", "recent", "stock", "price",
    "prices", "share", "shares", "compared", "previous", "years", "year", "last",
    "give", "find", "show", "tell", "check", "search", "credible", "sources", "urls",
    "movie", "ratings", "reviews", "please", "does", "have", "many", "best", "good",
}


def extract_primary_entities(query: str) -> list[str]:
    """Extract likely subject/entity tokens from a query, skipping filler & 'now' traps."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9._-]{2,}", str(query or ""))
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        low = tok.lower()
        if low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        out.append(tok)
    return out[:4]


def verify_evidence_matches_entities(
    query: str,
    evidence_text: str,
) -> tuple[bool, list[str], str]:
    """Return `(matched, missing_entities, retry_query)` for retrieved snippets."""
    entities = extract_primary_entities(query)
    if not entities:
        return True, [], ""
    ev_low = str(evidence_text or "").lower()
    if not ev_low.strip():
        return False, entities, " ".join(entities)
    hits = [e for e in entities if e.lower() in ev_low]
    if hits:
        return True, [], ""
    # No primary entity appeared in the fetched snippets -> suggest clean retry query.
    suffix = " stock price" if re.search(r"\b(?:stock|price|shares?)\b", str(query or ""), re.I) else ""
    return False, entities, (" ".join(entities[:2]) + suffix).strip()
