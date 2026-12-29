"""Prompt-length-scaled context budgets for Baxx's 3-tier history window.

Short interactive turns stay tight (0 extra latency), while long or very long
prompts automatically unlock deeper multi-turn context within `n_ctx: 6144`.
"""

from __future__ import annotations

import re

_VERY_LONG_RE = re.compile(
    r"\b(?:very\s+detailed|comprehensive|full\s+(?:file|spec|report|analysis|audit)|entire\s+(?:codebase|project|plan))\b",
    re.IGNORECASE,
)
_LONG_RE = re.compile(
    r"\b(?:deep\s+dive|detailed|step[\s-]+by[\s-]+step|architecture|multi[\s-]+step|thorough|in[\s-]+depth)\b",
    re.IGNORECASE,
)


def history_budget_for_prompt(user_input: str, intent: str = "") -> dict[str, int]:
    """Return `build_three_tier_history()` kwargs scaled to prompt length & intent."""
    text = (user_input or "").strip()
    n = len(text)
    it = (intent or "").lower()

    if n >= 900 or _VERY_LONG_RE.search(text):
        return {
            "recent_messages": 12,
            "recent_total_chars": 5200,
            "recent_assistant_chars": 900,
            "max_summary_chars": 1000,
            "max_recall_turns": 6,
            "max_recall_chars": 1500,
        }

    if n >= 320 or it in ("coding", "explanation", "comparison") or _LONG_RE.search(text):
        return {
            "recent_messages": 8,
            "recent_total_chars": 3200,
            "recent_assistant_chars": 600,
            "max_summary_chars": 700,
            "max_recall_turns": 4,
            "max_recall_chars": 1000,
        }

    return {
        "recent_messages": 6,
        "recent_total_chars": 2000,
        "recent_assistant_chars": 500,
        "max_summary_chars": 500,
        "max_recall_turns": 3,
        "max_recall_chars": 700,
    }
