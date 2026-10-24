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
from urllib.parse import quote
from urllib.request import Request, urlopen

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from .types import SearchResult


logger = logging.getLogger(__name__)


# Request-scoped DDGS circuit breaker. Once 3 searches in a row fail,
# skip DDGS for the rest of the process to avoid burning ~15s per
# query when DDGS is rate-limited. Reset on any successful DDGS call.
_ddgs_failure_count = 0
_DDGS_FAILURE_THRESHOLD = 3


_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "why", "how",
    "does", "do", "did", "is", "are", "was", "were",
    "the", "a", "an", "and", "or", "of", "for", "to", "in",
    "on", "at", "by", "with", "about", "between", "through",
    "into", "from", "that", "this", "these", "those",
    "can", "will", "would", "should", "could",
    "decide", "balance", "explain", "describe",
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
        self.timeout = 10

    # ------------------------------------------------------------------
    # DDGS layer (unchanged behavior)
    # ------------------------------------------------------------------

    def _search_backend(
        self,
        backend: str,
        query: str,
        max_results: int,
    ) -> list[dict]:
        client = DDGS(timeout=self.timeout)
        return client.text(query, max_results=max_results, backend=backend)

    def _search_with_fallback(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        last_error: Exception | None = None

        for backend in self.BACKENDS:
            try:
                logger.info("DDGS search: backend=%s query=%r", backend, query)
                raw_results = self._search_backend(backend, query, max_results)
                if raw_results:
                    logger.info(
                        "DDGS search succeeded: backend=%s results=%d",
                        backend, len(raw_results),
                    )
                    return raw_results
                logger.warning("DDGS backend returned no results: %s", backend)
            except TimeoutException as exc:
                last_error = exc
                logger.warning("DDGS backend timed out: %s: %s", backend, exc)
            except DDGSException as exc:
                last_error = exc
                logger.warning("DDGS backend failed: %s: %s", backend, exc)
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Unexpected DDGS backend error: %s: %s", backend, exc,
                )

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
        for r in results:
            haystack = (
                str(r.get("title") or "")
                + " "
                + str(r.get("body") or "")
            ).lower()
            for term in terms:
                if term in haystack:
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
        global _ddgs_failure_count

        query = query.strip()
        if not query:
            return []

        raw_results: list[dict] = []

        # Circuit breaker: skip DDGS when it's been failing repeatedly
        if _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD:
            logger.debug(
                "DDGS circuit breaker open (%d failures); "
                "skipping DDGS for %r",
                _ddgs_failure_count, query,
            )
        else:
            try:
                raw_results = self._search_with_fallback(query, max_results)
                if raw_results:
                    _ddgs_failure_count = 0
                else:
                    # empty = failure (all backends returned 0 results)
                    _ddgs_failure_count += 1
                    logger.debug(
                        "DDGS returned 0 results (failures=%d)",
                        _ddgs_failure_count,
                    )
            except Exception as exc:
                _ddgs_failure_count += 1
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
            url = str(item.get("href") or "").strip()
            snippet = str(item.get("body") or "").strip()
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
