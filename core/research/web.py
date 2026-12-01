"""Web search with DDGS primary + Wikipedia fallback.

Provides WebSearchProvider.search(query, max_results) which returns
SearchResult objects. Primary path is DDGS with a 7-backend fallback.
If DDGS fails (all backends exhausted) or returns zero results, falls
back to the Wikipedia search API with progressive query simplification
and a relevance filter to avoid garbage results.
"""

from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from .types import SearchResult


logger = logging.getLogger(__name__)


# Cooldown-bounded DDGS circuit breaker. After consecutive failures, pause DDGS
# briefly instead of disabling web search permanently in long-running sessions.
_ddgs_failure_count = 0
_ddgs_open_until = 0.0
_DDGS_FAILURE_THRESHOLD = 4
_DDGS_COOLDOWN_SECONDS = 30.0


_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "why", "how",
    "does", "do", "did", "is", "are", "was", "were",
    "the", "a", "an", "and", "or", "of", "for", "to", "in",
    "on", "at", "by", "with", "about", "between", "through",
    "into", "from", "that", "this", "these", "those",
    "can", "will", "would", "should", "could",
    "decide", "balance", "explain", "describe",
    "search", "find", "lookup", "look", "show", "tell",
    "information", "info", "browse", "google",
})


class WebSearchProvider:
    """
    Thin abstraction around DDGS with Wikipedia fallback.

    Baxx does not depend on DDGS directly anywhere else.
    This lets us replace it later with SearXNG or another provider.
    """

    BACKENDS = (
        "bing",
        "brave",
        "duckduckgo",
        "mojeek",
        "startpage",
        "yahoo",
        "google",
    )

    def __init__(self) -> None:
        self.timeout = 6

    # ------------------------------------------------------------------
    # DDGS layer (unchanged behavior)
    # ------------------------------------------------------------------

    _NEWS_QUERY_RE = re.compile(
        r"\b(?:news|newest|latest|breaking|recent|today|headline|headlines|updates?)\b",
        re.IGNORECASE,
    )

    def _search_backend(
        self,
        backend: str,
        query: str,
        max_results: int,
    ) -> list[dict]:
        client = DDGS(timeout=self.timeout)
        if backend == self.BACKENDS[0] and self._NEWS_QUERY_RE.search(query) and hasattr(client, "news"):
            try:
                news_res = client.news(query, max_results=max_results)
                if news_res:
                    return news_res
            except Exception:
                pass
        return client.text(query, max_results=max_results, backend=backend)

    def _search_with_fallback(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        """Try DDGS backends in parallel; return first successful result.

        Uses daemon threads so slow/unresponsive sockets never block Python
        exit. Latency is capped at the fastest successful backend rather
        than the sum of sequential failures.
        """
        import queue
        import threading
        import time as _time

        results_queue: queue.Queue[tuple[str, list[dict] | Exception]] = queue.Queue()

        def _worker(backend: str):
            try:
                res = self._search_backend(backend, query, max_results)
                results_queue.put((backend, res or []))
            except (TimeoutException, DDGSException, Exception) as exc:
                results_queue.put((backend, exc))

        for b in self.BACKENDS:
            threading.Thread(target=_worker, args=(b,), daemon=True).start()

        deadline = _time.monotonic() + self.timeout + 0.5
        last_error: Exception | None = None
        collected = 0

        while collected < len(self.BACKENDS):
            remaining = max(0.0, deadline - _time.monotonic())
            if remaining <= 0:
                logger.warning(
                    "DDGS parallel search timed out after %.1fs",
                    self.timeout + 0.5,
                )
                break
            try:
                backend, outcome = results_queue.get(timeout=remaining)
                collected += 1
            except queue.Empty:
                break

            if isinstance(outcome, Exception):
                last_error = outcome
                logger.warning("DDGS backend failed: %s: %s", backend, outcome)
            elif outcome:
                logger.info(
                    "DDGS search succeeded: backend=%s results=%d",
                    backend, len(outcome),
                )
                return outcome
            else:
                logger.warning("DDGS backend returned no results: %s", backend)

        if last_error is not None:
            raise last_error
        return []

    # ------------------------------------------------------------------
    # Wikipedia fallback helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _significant_terms(query: str) -> set[str]:
        tokens = re.findall(r"[A-Za-z0-9_]+", query.lower())
        return {
            t for t in tokens
            if len(t) >= 4 and t not in _STOPWORDS
        }

    @classmethod
    def _wikipedia_results_are_relevant(
        cls,
        query: str,
        results: list[dict],
    ) -> bool:
        if not results:
            return False
        terms = cls._significant_terms(query)
        if not terms:
            return True
        needed = min(2, len(terms))
        for r in results:
            haystack = (
                str(r.get("title") or "")
                + " "
                + str(r.get("body") or "")
            ).lower()
            matched = sum(1 for term in terms if term in haystack)
            if matched >= needed:
                return True
        return False

    @classmethod
    def _wikipedia_query_candidates(cls, query: str) -> list[str]:
        q = query.strip()
        if not q:
            return []

        # site: is DDGS syntax; Wikipedia can't match it
        if "site:" in q.lower():
            return []

        candidates: list[str] = [q]

        # Strip trailing punctuation
        clean = re.sub(r"[?!.,;:]+$", "", q).strip()
        if clean and clean != q and clean not in candidates:
            candidates.append(clean)

        # Word forms
        words = re.findall(r"[A-Za-z0-9_.]+", clean)
        meaningful = [w for w in words if w.lower() not in _STOPWORDS]

        if meaningful:
            stripped = " ".join(meaningful)
            if stripped and stripped not in candidates:
                candidates.append(stripped)
            for n in (3, 2, 1):
                if len(meaningful) >= n:
                    prefix = " ".join(meaningful[:n])
                    if prefix and prefix not in candidates:
                        candidates.append(prefix)

        return candidates

    def _wikipedia_search(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        if not query.strip():
            return []
        try:
            limit = max(1, min(max_results, 10))
            url = (
                "https://en.wikipedia.org/w/api.php"
                "?action=query&format=json&origin=*"
                "&generator=search&gsrsearch=" + quote(query)
                + "&gsrlimit=" + str(limit)
                + "&prop=extracts|info"
                + "&exintro=1&explaintext=1&inprop=url"
            )
            req = Request(
                url,
                headers={
                    "User-Agent": (
                        "Baxx/3.0 (local research assistant; "
                        "https://github.com/NetaMohithKrishna/Baxx)"
                    ),
                },
            )
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            logger.debug("Wikipedia search failed for %r: %s", query, exc)
            return []

        pages = (data.get("query") or {}).get("pages") or {}
        ordered = sorted(pages.values(), key=lambda p: p.get("index", 999))

        out: list[dict] = []
        for page in ordered[:limit]:
            title = str(page.get("title") or "").strip()
            fullurl = str(page.get("fullurl") or "").strip()
            extract = str(page.get("extract") or "").strip()
            if not title or not fullurl:
                continue
            out.append({
                "title": title,
                "href": fullurl,
                "body": (
                    extract[:500]
                    if extract
                    else "Wikipedia article: " + title
                ),
            })
        return out

    def _wikipedia_fallback(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        candidates = self._wikipedia_query_candidates(query)
        if not candidates:
            logger.info(
                "Wikipedia fallback: skipping %r (no viable candidates)",
                query,
            )
            return []

        for candidate in candidates:
            results = self._wikipedia_search(candidate, max_results)
            if not results:
                continue
            if not self._wikipedia_results_are_relevant(query, results):
                logger.info(
                    "Wikipedia fallback: %r -> %r returned %d results "
                    "but not relevant; trying next candidate",
                    query, candidate, len(results),
                )
                continue
            logger.info(
                "Wikipedia fallback: %r -> %r returned %d relevant results",
                query, candidate, len(results),
            )
            return results

        logger.warning(
            "Wikipedia fallback: no relevant results for %r "
            "(tried %d candidates)", query, len(candidates),
        )
        return []

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        max_results: int = 5,
    ) -> list[SearchResult]:
        global _ddgs_failure_count, _ddgs_open_until

        query = query.strip()
        if not query:
            return []

        raw_results: list[dict] = []

        now = time.monotonic()
        if _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD and now >= _ddgs_open_until:
            _ddgs_failure_count = 0
            _ddgs_open_until = 0.0

        # Circuit breaker: skip DDGS only during temporary cooldown window
        if _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD:
            logger.debug(
                "DDGS circuit breaker open (%d failures, %.1fs left); "
                "skipping DDGS for %r",
                _ddgs_failure_count, max(0.0, _ddgs_open_until - now), query,
            )
        else:
            try:
                raw_results = self._search_with_fallback(query, max_results)
                if raw_results:
                    _ddgs_failure_count = 0
                    _ddgs_open_until = 0.0
                else:
                    # empty = failure (all backends returned 0 results)
                    _ddgs_failure_count += 1
                    if _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD:
                        _ddgs_open_until = time.monotonic() + _DDGS_COOLDOWN_SECONDS
                    logger.debug(
                        "DDGS returned 0 results (failures=%d)",
                        _ddgs_failure_count,
                    )
            except Exception as exc:
                _ddgs_failure_count += 1
                if _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD:
                    _ddgs_open_until = time.monotonic() + _DDGS_COOLDOWN_SECONDS
                logger.warning(
                    "All DDGS backends failed (%s); trying Wikipedia "
                    "fallback (consecutive failures=%d)",
                    exc, _ddgs_failure_count,
                )

        if not raw_results:
            logger.info(
                "DDGS returned 0 results for %r; trying Wikipedia fallback",
                query,
            )
            raw_results = self._wikipedia_fallback(query, max_results)

        results: list[SearchResult] = []
        for item in raw_results:
            title = str(item.get("title") or "").strip()
            url = str(item.get("href") or item.get("url") or "").strip()
            snippet = str(item.get("body") or item.get("snippet") or "").strip()
            if not title or not url:
                continue
            source = "wikipedia" if "wikipedia.org" in url else "ddgs"
            results.append(SearchResult(
                title=title,
                url=url,
                snippet=snippet,
                source=source,
            ))
        return results
