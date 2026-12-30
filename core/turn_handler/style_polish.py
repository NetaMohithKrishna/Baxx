"""Zero-filler output style polish removing robotic RAG/plumbing tells.

Eliminates phrases like "not explicitly stated in the provided evidence" and
throat-clearing preambles at 0 ms / 0 VRAM cost.
"""

from __future__ import annotations

import re

DIRECT_STYLE_CONTRACT = (
    "Lead directly with the answer. Never narrate your own steps ('Let me search...'). "
    "Never mention 'provided evidence', 'retrieved context', or internal tools."
)

_RAG_ECHO_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bnot\s+explicitly\s+stated\s+in\s+the\s+provided\s+evidence\b", re.I), "not confirmed in the latest sources"),
    (re.compile(r"\bin\s+the\s+provided\s+evidence\b", re.I), "in what I found"),
    (re.compile(r"\bbased\s+on\s+the\s+provided\s+(?:evidence|context|snippets)\b,?\s*", re.I), ""),
    (re.compile(r"^To\s+provide\s+you\s+with\s+[^,.]+,\s*", re.I), ""),
    (re.compile(r"^I\s+cannot\s+verify\s+this\s+live\s+repo\s+metric\s+without\s+live\s+structured\s+API\s+or\s+primary-source\s+evidence,\s*so\s*I\s*won'?t\s*guess\.?$", re.I), "I can't check live GitHub repo stats right now, so I won't guess."),
)


def strip_rag_plumbing_phrases(text: str) -> str:
    """Clean robotic RAG/meta-preamble phrasing without altering facts or numbers."""
    out = str(text or "")
    if not out.strip():
        return out
    for pat, repl in _RAG_ECHO_REPLACEMENTS:
        out = pat.sub(repl, out)
    return re.sub(r"[ \t]{2,}", " ", out).strip()
