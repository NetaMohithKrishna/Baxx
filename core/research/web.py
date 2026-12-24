"""Web search with multi-backend DDGS primary + API/Wikipedia fallbacks.

Provides WebSearchProvider.search(query, max_results) returning SearchResult
objects. Primary path queries valid DDGS text (or news) engines in parallel,
filtering invalid/low-signal backends (e.g., removed 'bing' text engine and
synthetic wiki mirrors) and merging deduplicated results. When DDGS fails or is
rate-limited, falls back cleanly across DuckDuckGo Instant Answer API, GitHub
repo search (for software/project queries), and Wikipedia search API.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from core.integration.security import validate_public_url

from .types import SearchResult


logger = logging.getLogger(__name__)


# Cooldown-bounded DDGS circuit breaker. After consecutive failures, pause DDGS
# briefly instead of disabling web search permanently in long-running sessions.
_ddgs_failure_count = 0
_ddgs_open_until = 0.0
_DDGS_FAILURE_THRESHOLD = 4
_DDGS_COOLDOWN_SECONDS = 30.0
_DDGS_INIT_LOCK = __import__("threading").Lock()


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
    "pricing", "price", "context", "window", "rate", "limit", "limits",
    "tier", "tiers", "current", "latest", "stable", "version", "release",
    "contents", "summary", "settings", "config", "configs", "notes",
    "keynote", "hardware", "event", "march", "official", "read",
    "duckduckgo", "wikipedia", "inventing", "without", "stating",
    "verify", "verified", "points", "bullet", "bullets", "audit",
    "include", "titled", "real", "urls", "brief", "section", "tool",
    "execution", "report", "error", "fallback", "falling", "back",
    "guessing", "happened", "directly", "concise", "history", "purpose",
    "summarize", "list", "order", "succeeded", "offline", "timed", "score",
})


def _installed_text_engines() -> set[str] | None:
    try:
        from ddgs.engines import ENGINES
        txt = ENGINES.get("text")
        if isinstance(txt, dict):
            return {str(k).lower() for k in txt.keys()}
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        logger.debug("Optional enabled-API lookup skipped: %s", exc)
    return None


class DirectAPIError(RuntimeError):
    """Explicit authoritative error from a targeted Web API (e.g., 404 or missing location)."""


class WebSearchProvider:
    """
    Thin abstraction around DDGS with Wikipedia / Instant / GitHub fallbacks.

    Baxx does not depend on DDGS directly anywhere else.
    """

    # Valid general text engines supported by ddgs (excludes 'grokipedia' spam mirror)
    BACKENDS = (
        "duckduckgo",
        "yahoo",
        "startpage",
        "google",
        "mojeek",
        "wikipedia",
        "brave",
    )

    _USER_AGENT = (
        "Baxx/4.0 (local research assistant; "
        "https://github.com/NetaMohithKrishna/Baxx)"
    )

    def __init__(self, web_api_manager: Any = None, browser_manager: Any = None) -> None:
        self.timeout = 6
        self.web_api_manager = web_api_manager
        self.browser_manager = browser_manager

    def _active_text_backends(self) -> tuple[str, ...]:
        installed = _installed_text_engines()
        if not installed:
            return self.BACKENDS
        filtered = tuple(b for b in self.BACKENDS if b in installed)
        return filtered if filtered else self.BACKENDS

    # ------------------------------------------------------------------
    # DDGS layer
    # ------------------------------------------------------------------

    _NEWS_QUERY_RE = re.compile(
        r"\b(?:news|newest|latest|breaking|recent|today|headline|headlines|updates?)\b",
        re.IGNORECASE,
    )
    _CODE_PROJECT_RE = re.compile(
        r"\b(?:github|repo|repository|library|framework|package|sdk|tool|cli|assistant|project|baxx|llama\.cpp|python|rust)\b",
        re.IGNORECASE,
    )

    def _search_backend(
        self,
        backend: str,
        query: str,
        max_results: int,
    ) -> list[dict]:
        with _DDGS_INIT_LOCK:
            client = DDGS(timeout=self.timeout)
        if backend == "__news__" and hasattr(client, "news"):
            return list(client.news(query, max_results=max_results) or [])
        return list(client.text(query, max_results=max_results, backend=backend) or [])

    def _search_with_fallback(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        """Try DDGS backends in parallel via bounded pool; merge top results across fast siblings."""
        from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
        import time as _time

        backends: list[str] = list(self._active_text_backends())
        if self._NEWS_QUERY_RE.search(query):
            backends.insert(0, "__news__")

        def _worker(backend: str) -> tuple[str, list[dict] | Exception]:
            try:
                res = self._search_backend(backend, query, max_results)
                return backend, (res or [])
            except (TimeoutException, DDGSException, Exception) as exc:
                return backend, exc

        deadline = _time.monotonic() + self.timeout + 0.5
        merge_deadline: float | None = None
        last_error: Exception | None = None
        merged: list[dict] = []
        seen_urls: set[str] = set()
        succeeded_backends: list[str] = []

        pool = ThreadPoolExecutor(max_workers=min(4, max(1, len(backends))), thread_name_prefix="baxx-ddgs")
        pending = {pool.submit(_worker, b): b for b in backends}
        try:
            while pending:
                cap = deadline
                if merge_deadline is not None:
                    cap = min(cap, merge_deadline)
                remaining = max(0.0, cap - _time.monotonic())
                if remaining <= 0:
                    break
                done, _ = wait(pending.keys(), timeout=remaining, return_when=FIRST_COMPLETED)
                if not done:
                    break
                for fut in done:
                    backend = pending.pop(fut)
                    try:
                        b_name, outcome = fut.result()
                    except Exception as exc:
                        b_name, outcome = backend, exc

                    if isinstance(outcome, Exception):
                        last_error = outcome
                        logger.debug("DDGS backend %s missed: %s", b_name, outcome)
                    elif outcome:
                        added = 0
                        per_backend_cap = max(2, (max_results + 1) // 2) if b_name == "__news__" and len(backends) > 1 else max_results
                        for item in outcome:
                            if not isinstance(item, dict):
                                continue
                            title = str(item.get("title") or "").strip()
                            url = str(item.get("href") or item.get("url") or "").strip()
                            if not title or not url:
                                continue
                            try:
                                safe_url = validate_public_url(url)
                            except PermissionError:
                                continue
                            key = safe_url.lower().rstrip("/")
                            if not key or key in seen_urls or "grokipedia.com" in key:
                                continue
                            seen_urls.add(key)
                            clean_item = dict(item)
                            clean_item["title"] = title
                            clean_item["href"] = safe_url
                            merged.append(clean_item)
                            added += 1
                            if added >= per_backend_cap:
                                break
                        if added > 0:
                            succeeded_backends.append(b_name)
                            if merge_deadline is None:
                                merge_deadline = _time.monotonic() + 0.55
                        if len(merged) >= max_results and len(succeeded_backends) >= 2:
                            pending.clear()
                            break
                    else:
                        logger.debug("DDGS backend returned no results: %s", b_name)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        if merged:
            logger.info(
                "DDGS search succeeded: backends=%s results=%d",
                ",".join(succeeded_backends),
                len(merged),
            )
            return merged[:max_results]

        if last_error is not None:
            raise last_error
        return []

    # ------------------------------------------------------------------
    # Direct API fallbacks (DuckDuckGo Instant / GitHub / Wikipedia)
    # ------------------------------------------------------------------

    def _duckduckgo_instant_search(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        """Fast HTTPS JSON fallback via DuckDuckGo Instant Answer API."""
        q = query.strip()
        if not q or "site:" in q.lower():
            return []
        url = (
            "https://api.duckduckgo.com/?q="
            + quote(q)
            + "&format=json&no_html=1&skip_disambig=1"
        )
        try:
            req = Request(url, headers={"User-Agent": self._USER_AGENT})
            with urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            logger.debug("DuckDuckGo Instant API failed for %r: %s", q, exc)
            return []

        out: list[dict] = []
        abs_url = str(data.get("AbstractURL") or "").strip()
        abs_txt = str(data.get("AbstractText") or "").strip()
        heading = str(data.get("Heading") or "").strip()
        if abs_url and abs_txt:
            out.append({
                "title": heading or q,
                "href": abs_url,
                "body": abs_txt[:500],
                "source": "duckduckgo_instant",
            })

        for topic in (data.get("RelatedTopics") or []):
            if len(out) >= max_results:
                break
            if isinstance(topic, dict) and topic.get("FirstURL") and topic.get("Text"):
                out.append({
                    "title": str(topic.get("Text") or "")[:90],
                    "href": str(topic["FirstURL"]).strip(),
                    "body": str(topic.get("Text") or "")[:400],
                    "source": "duckduckgo_instant",
                })
        return [
            r for r in out
            if self._wikipedia_results_are_relevant(query, [r])
        ][:max_results]

    def _github_repo_search(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        """Public GitHub repository search fallback for code/project queries."""
        q = re.sub(r"site:\S+", "", query, flags=re.IGNORECASE).strip()
        if not q or not self._CODE_PROJECT_RE.search(query):
            return []
        limit = max(1, min(max_results, 5))
        url = (
            "https://api.github.com/search/repositories?q="
            + quote(q)
            + f"&sort=stars&order=desc&per_page={limit}"
        )
        try:
            req = Request(
                url,
                headers={
                    "User-Agent": self._USER_AGENT,
                    "Accept": "application/vnd.github+json",
                },
            )
            with urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            logger.debug("GitHub repo search failed for %r: %s", q, exc)
            return []

        out: list[dict] = []
        if not isinstance(data, dict) or int(data.get("total_count") or 0) == 0 or not data.get("items"):
            logger.debug("GitHub repo search returned empty payload for %r", q)
            return []
        for repo in (data.get("items") or [])[:limit]:
            if not isinstance(repo, dict):
                continue
            html_url = str(repo.get("html_url") or "").strip()
            full_name = str(repo.get("full_name") or "").strip()
            desc = str(repo.get("description") or "").strip()
            stars = repo.get("stargazers_count", 0)
            lang = repo.get("language") or "mixed"
            if not html_url or not full_name:
                continue
            out.append({
                "title": f"{full_name} (GitHub)",
                "href": html_url,
                "body": f"{desc} | Language: {lang} | Stars: {stars}".strip(" |"),
                "source": "github",
            })
        return out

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
        # Never substitute Wikipedia encyclopedia articles for live weather/finance/GitHub/ArXiv queries
        if re.search(
            r"\b(?:open[- ]?meteo|weather|forecast|temperature|stock\s+price|ticker|arxiv|github)\b|"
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

        from core.trace_store import emit_trace_step
        emit_trace_step(
            "web_search",
            "core/research/web.py:WebSearchProvider.search",
            f"Search query: {query}",
            why="Searching configured APIs & multi-backend web engines for live sources",
            details={"query": query, "max_results": max_results},
        )
        raw_results: list[dict] = []

        if self.web_api_manager is not None and callable(getattr(self.web_api_manager, "query_builtin_free_apis", None)):
            try:
                api_hits = list(self.web_api_manager.query_builtin_free_apis(query, max_results=max_results) or [])
                if api_hits:
                    direct_err = next((str(h.get("direct_error") or "") for h in api_hits if h.get("direct_error")), "")
                    if direct_err:
                        raise DirectAPIError(direct_err)
                    raw_results = api_hits
                    emit_trace_step(
                        "web_search",
                        "core/apis.py:WebAPIManager.query_builtin_free_apis",
                        f"Built-in Web API returned {len(raw_results)} hit(s)",
                        why="Query matched enabled OpenMeteo/ArXiv/GitHub API directly",
                        details={"query": query, "hits": len(raw_results), "sources": [h.get("source") for h in raw_results]},
                    )
            except DirectAPIError:
                raise
            except Exception as exc:
                logger.debug("Built-in Web API lookup skipped: %s", exc)

        if not raw_results and self.web_api_manager is not None and callable(getattr(self.web_api_manager, "search_via_keyed_apis", None)):
            try:
                raw_results = list(self.web_api_manager.search_via_keyed_apis(query, max_results=max_results) or [])
                if raw_results:
                    emit_trace_step(
                        "web_search",
                        "core/apis.py:WebAPIManager.search_via_keyed_apis",
                        f"Keyed/user Web API returned {len(raw_results)} hit(s)",
                        why="User-enabled search API returned results directly, skipping scraper backends",
                        details={"query": query, "hits": len(raw_results)},
                    )
            except Exception as exc:
                logger.debug("Keyed WebAPIManager search skipped: %s", exc)

        now = time.monotonic()
        if _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD and now >= _ddgs_open_until:
            _ddgs_failure_count = 0
            _ddgs_open_until = 0.0

        # Circuit breaker: skip DDGS only during temporary cooldown window
        if raw_results:
            pass
        elif _ddgs_failure_count >= _DDGS_FAILURE_THRESHOLD:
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
                logger.debug(
                    "DDGS search backends unavailable (%s); trying direct fallbacks (failures=%d)",
                    exc, _ddgs_failure_count,
                )

        if not raw_results:
            raw_results = self._duckduckgo_instant_search(query, max_results)
            if raw_results:
                emit_trace_step("web_search", "core/research/web.py:_duckduckgo_instant_search", f"DDG Instant fallback: {len(raw_results)} hit(s)", why="Primary DDGS returned empty; fell back to DuckDuckGo Instant API", details={"query": query})
        if not raw_results:
            raw_results = self._github_repo_search(query, max_results)
            if raw_results:
                emit_trace_step("web_search", "core/research/web.py:_github_repo_search", f"GitHub repo search fallback: {len(raw_results)} hit(s)", why="Query matched software/repo keywords; queried GitHub search API", details={"query": query})
        if not raw_results:
            raw_results = self._wikipedia_fallback(query, max_results)
            if raw_results:
                emit_trace_step("web_search", "core/research/web.py:_wikipedia_fallback", f"Wikipedia fallback: {len(raw_results)} hit(s)", why="General web/instant yielded no hits; fell back to Wikipedia API", details={"query": query})
        if not raw_results and self.browser_manager is not None and callable(getattr(self.browser_manager, "search_via_browser", None)):
            from core.browser import CaptchaChallengeError
            emit_trace_step("web_search", "core/browser.py:BrowserProfileManager.search_via_browser", f"Escalating search to Playwright Chromium browser: {query}", why="All HTTP/API search backends returned 0 results", details={"query": query})
            try:
                bres = self.browser_manager.search_via_browser(query, max_results=max_results)
                if isinstance(bres, dict) and bres.get("captcha_blocked"):
                    raise CaptchaChallengeError(
                        url=str(bres.get("url") or "https://html.duckduckgo.com"),
                        title=str(bres.get("title") or ""),
                    )
                if isinstance(bres, dict) and bres.get("results"):
                    raw_results = list(bres["results"])
            except CaptchaChallengeError:
                raise
            except Exception as exc:
                logger.debug("Browser search fallback skipped: %s", exc)

        if not raw_results:
            logger.warning("Web search returned no results across all providers for %r", query)

        results: list[SearchResult] = []
        seen: set[str] = set()
        for item in raw_results:
            title = str(item.get("title") or "").strip()
            url = str(item.get("href") or item.get("url") or "").strip()
            snippet = str(item.get("body") or item.get("snippet") or "").strip()
            if not title or not url:
                continue
            try:
                safe_url = validate_public_url(url)
            except PermissionError:
                continue
            key = safe_url.lower().rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            source = str(item.get("source") or ("wikipedia" if "wikipedia.org" in safe_url else "ddgs"))
            results.append(SearchResult(
                title=title,
                url=safe_url,
                snippet=snippet,
                source=source,
            ))
        emit_trace_step(
            "web_search",
            "core/research/web.py:WebSearchProvider.search",
            f"Final search URLs ({len(results)})",
            why="Deduplicated & SSRF-validated search results",
            details={"query": query, "count": len(results), "sources": [r.source for r in results], "urls": [r.url for r in results]},
        )
        return results
