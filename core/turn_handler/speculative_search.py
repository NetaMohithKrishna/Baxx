"""Parallel speculative web search for borderline routing uncertainty.

When 0.40 <= P(search) <= 0.72, start research on a background daemon thread
in parallel with the primary LLM call. If the LLM answers cleanly without
needing search, discard it with 0 ms wait; if needed, the result is already
waiting in memory.
"""

from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FuturesTimeout
from typing import Any

logger = logging.getLogger(__name__)


def should_speculate(p_search: float, *, low: float = 0.40, high: float = 0.72) -> bool:
    return float(low) <= float(p_search) <= float(high)


class SpeculativeSearch:
    """Single-shot background research future with safe non-blocking take/cancel."""

    def __init__(self, baxx: Any, query: str, *, max_sources: int = 5) -> None:
        self._query = str(query or "").strip()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="baxx-spec-search")
        self._future: Future[str | None] | None = None
        if self._query:
            self._future = self._executor.submit(self._run, baxx, self._query, max_sources)

    @staticmethod
    def _run(baxx: Any, query: str, max_sources: int) -> str | None:
        get_rm = getattr(baxx, "_get_research_manager", None)
        if not callable(get_rm):
            return None
        try:
            rm = get_rm()
            if rm is None:
                return None
            res = rm.research(query, max_sources=max_sources)
            if res is None:
                return None
            if isinstance(res, dict):
                txt = res.get("answer") or res.get("text") or ""
            else:
                txt = getattr(res, "answer", None) or getattr(res, "text", None) or str(res)
            clean = str(txt or "").strip()
            return clean or None
        except Exception as exc:
            logger.debug("Speculative search failed cleanly: %s", exc)
            return None

    def take(self, *, timeout_s: float = 0.0) -> str | None:
        if self._future is None:
            return None
        try:
            return self._future.result(timeout=max(0.0, float(timeout_s)))
        except (FuturesTimeout, Exception):
            return None

    def close(self) -> None:
        if self._future is not None and not self._future.done():
            self._future.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
