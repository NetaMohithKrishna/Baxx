"""Wikipedia query candidate, relevance filtering, and fallback search mixin."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import quote, quote_plus
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

_STOPWORDS = frozenset({
    "what", "who", "when", "where", "why", "how", "which", "whom", "whose",
    "is", "are", "was", "were", "be", "been", "being", "am", "do", "does", "did",
    "the", "a", "an", "of", "to", "in", "on", "for", "with", "at", "by", "from",
    "as", "into", "about", "and", "or", "but", "if", "then", "than", "so", "no",
    "not", "it", "its", "this", "that", "these", "those", "my", "your", "our",
    "their", "his", "her", "me", "you", "us", "them", "can", "could", "should",
    "would", "will", "shall", "may", "might", "must", "please", "tell", "give",
    "show", "find", "search", "look", "explain", "define", "mean", "meaning",
    "latest", "current", "recent", "today", "now", "new", "vs", "versus",
})


class _WikipediaSearchMixin:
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
            return False
        query_years = re.findall(r"\b(?:19|20)\d{2}\b", query or "")
        needed = len(terms) if len(terms) <= 2 else max(2, (len(terms) * 3 + 4) // 5)
        for r in results:
            title_low = str(r.get("title") or "").lower()
            haystack = title_low + " " + str(r.get("body") or r.get("snippet") or "").lower()
            if query_years and not any(yr in haystack for yr in query_years):
                continue
            matched = sum(1 for term in terms if term in haystack)
            title_hits = sum(1 for term in terms if term in title_low)
            if matched >= needed and (title_hits >= 1 or matched == len(terms)):
                return True
        return False

    @classmethod
    def _wikipedia_query_candidates(cls, query: str) -> list[str]:
        q = query.strip()
        if not q:
            return []

        # site: is DDGS syntax; local paths/files shouldn't query Wikipedia
        if "site:" in q.lower() or re.search(r"(?:^|\s)\.?/(?:[\w.-]+/)+[\w.-]+|\bnonexistent_\w+", q, re.I):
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
            req = Request(url, headers={"User-Agent": self._USER_AGENT})
            with urlopen(req, timeout=8) as resp:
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
        # Never substitute Wikipedia encyclopedia articles for live weather/finance/GitHub/ArXiv,
        # version/release lookups, or fictional/unverified package doc queries.
        if re.search(
            r"\b(?:open[- ]?meteo|weather|forecast|temperature|stock\s+price|ticker|arxiv|github|"
            r"latest\s+(?:stable\s+)?(?:release|version)|release\s+(?:version|notes)|fictional|nonexistent|official\s+docs?)\b|"
            r"\b[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\b",
            query,
            re.IGNORECASE,
        ):
            return []
        candidates = self._wikipedia_query_candidates(query)
        if not candidates:
            logger.debug(
                "Wikipedia fallback: skipping %r (no viable candidates)",
                query,
            )
            return []

        for candidate in candidates:
            results = self._wikipedia_search(candidate, max_results)
            if not results:
                continue
            if not self._wikipedia_results_are_relevant(query, results):
                logger.debug(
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

        logger.debug(
            "Wikipedia fallback: no relevant results for %r "
            "(tried %d candidates)", query, len(candidates),
        )
        return []

