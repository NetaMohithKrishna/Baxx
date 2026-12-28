"""Extracted research-manager, provenance, and turn-recording helpers for Baxx."""

from __future__ import annotations

import logging
import re

from core.router import Router

logger = logging.getLogger(__name__)


def get_research_manager(self):
    if self._research_manager is None:
        from core.research.manager import ResearchManager
        acct_paths = getattr(self, "account_paths", None)
        cache_path = (acct_paths.root / "research.db") if acct_paths is not None else None
        rm = ResearchManager(cache_path=cache_path)
        wm = getattr(self, "web_api_manager", None)
        bm = getattr(self, "browser_manager", None)
        rm.web.web_api_manager = wm
        rm.web.browser_manager = bm
        if hasattr(rm, "hybrid"):
            if hasattr(rm.hybrid, "search"):
                rm.hybrid.search.web_api_manager = wm
                rm.hybrid.search.browser_manager = bm
            if hasattr(rm.hybrid, "client"):
                rm.hybrid.client.browser_manager = bm
        if getattr(self, "runtime", None) is not None and callable(getattr(self.runtime, "start", None)):
            rm.on_before_synthesize = self.runtime.start
        self._research_manager = rm
    return self._research_manager



def get_deep_research_manager(self):
    if self._deep_research_manager is None:
        from core.research.deep_research import DeepResearchManager
        drm = DeepResearchManager()
        wm = getattr(self, "web_api_manager", None)
        bm = getattr(self, "browser_manager", None)
        if hasattr(drm, "pipeline"):
            if hasattr(drm.pipeline, "search"):
                drm.pipeline.search.web_api_manager = wm
                drm.pipeline.search.browser_manager = bm
            if hasattr(drm.pipeline, "client"):
                drm.pipeline.client.browser_manager = bm
        self._deep_research_manager = drm
    return self._deep_research_manager



def try_answer_provenance_followup(self, user_input: str) -> tuple[bool, str]:
    """Answer web/search provenance follow-ups truthfully from _last_turn_trace."""
    raw = (user_input or "").strip()
    if not raw or not Router._is_provenance_followup(raw.lower()):
        return False, ""
    if not re.search(
        r"\b(?:internet|web\s*search|web|search|browser|online|fetch(?:ed)?|url|sources?|ready)\b",
        raw,
        re.IGNORECASE,
    ):
        return False, ""

    prev = getattr(self, "_last_turn_trace", None)
    if not isinstance(prev, dict) or not prev:
        return (
            True,
            "No prior turn trace is available in this active session, so I did not execute a background web search for an earlier turn.",
        )

    prev_route = str(prev.get("route") or "llm")
    prev_urls = [str(u) for u in (prev.get("fetched_urls") or []) if u]
    used_live = prev_route in ("research", "deep_research") or bool(prev_urls)
    if used_live:
        src_note = f" (fetched: {', '.join(prev_urls[:4])})" if prev_urls else ""
        return True, f"Yes — the previous turn used live lookup (route={prev_route}){src_note}."
    return (
        True,
        f"No — the previous turn ran locally on route '{prev_route}' without internet/web search or browser fetching.",
    )

def record_turn(
    self,
    user,
    assistant,
):

    if isinstance(getattr(self, "_current_trace", None), dict):
        self._current_trace["output"] = str(assistant or "")

    self.conversation.add_user(
        user
    )

    self.conversation.add_assistant(
        assistant
    )

    self.memory.add_turn(
        user,
        assistant,
    )

    if not getattr(self, "_suppress_chat_store", False):
        cs = getattr(self, "chat_store", None)
        if cs is not None:
            try:
                cs.append_turn(str(user or ""), str(assistant or ""))
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in baxx.py: %s", exc)

# ==================================================
# MEMORY
# ==================================================

