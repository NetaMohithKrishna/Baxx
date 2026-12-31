"""Output-side fake-search recovery guard for ungrounded LLM turns.

When a local 7B model skips tool routing and emits pretend-search prose
(e.g. `[Researching: ...]`, "let me conduct a web search") without having
retrieved any real sources, this guard intercepts the fake draft once,
runs live research via Baxx's configured research manager (SearXNG -> Obscura),
and returns the real grounded answer instead of a hallucination.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from core.turn_telemetry import record_guard_event

logger = logging.getLogger(__name__)

_FAKE_SEARCH_RE = re.compile(
    r"(?:\[\s*researching\b[^\]]*\]"
    r"|^\s*/research\s+\S+"
    r"|\b(?:let\s+me|i\s+will|i['’]ll|let['’]s)\s+(?:conduct|perform|run|do)\s+a\s+(?:web\s+)?search\b"
    r"|\bi\s+would\s+need\s+to\s+(?:conduct|perform|run|do)\s+a\s+(?:web\s+)?search\b"
    r"|\bwould\s+you\s+like\s+me\s+to\s+(?:proceed\s+with|do|perform|run|conduct)?\s*(?:a\s+|that\s+)?(?:web\s+)?search\b"
    r"|\bi\s+will\s+use\s+the\s+`?/research`?\s+command\b"
    r"|\bi\s+(?:will|would\s+need\s+to)\s+search\s+the\s+web\b"
    r"|\blet\s+me\s+search\s+(?:the\s+web|online)\s+for\b)",
    re.IGNORECASE | re.MULTILINE,
)


def looks_like_fake_search(text: str) -> bool:
    """Return True if an ungrounded LLM draft pretends or offers to run a web search."""
    raw = str(text or "").strip()
    if not raw:
        return False
    return bool(_FAKE_SEARCH_RE.search(raw))


def recover_with_live_research(
    baxx: Any,
    user_input: str,
    draft_output: str,
    *,
    max_sources: int = 5,
) -> str | None:
    """Intercept a fake/deferred search draft and route it through unified live research + ToolGate.

    Returns the grounded answer string (or ToolGate block message) on success,
    or None if research is unavailable.
    """
    if not looks_like_fake_search(draft_output):
        return None
    from core.turn_handler.followup_query import resolve_followup_query

    query = resolve_followup_query(user_input, baxx)
    if not query:
        return None
    get_rm = getattr(baxx, "_get_research_manager", None)
    if not callable(get_rm):
        return None
    try:
        rm = get_rm()
        if rm is None:
            return None
        record_guard_event("fake_search_recovered")
        res = rm.research(query, max_sources=max_sources)
        if res is None:
            return None
        if isinstance(res, dict):
            text = res.get("answer") or res.get("text") or ""
        else:
            text = getattr(res, "answer", None) or getattr(res, "text", None) or str(res)
        clean = str(text or "").strip()
        return clean if clean else None
    except PermissionError as exc:
        record_guard_event("fake_search_gate_denied")
        return f"Web search blocked by ToolGate: {exc}"
    except Exception as exc:
        logger.debug("Fake-search recovery skipped: %s", exc)
        return None
