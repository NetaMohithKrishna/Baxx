from __future__ import annotations

import logging

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from .types import SearchResult


logger = logging.getLogger(__name__)


class WebSearchProvider:
    """
    Thin abstraction around DDGS.

    Baxx does not depend on DDGS directly anywhere else.
    This lets us replace it later with SearXNG or another provider.
    """

    # Ordered fallback list.
    #
    # Google is deliberately not first because it timed out in the previous
    # run. Each backend is queried independently so one failure cannot discard
    # results from another backend.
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

    def _search_backend(
        self,
        backend: str,
        query: str,
        max_results: int,
    ) -> list[dict]:
        client = DDGS(timeout=self.timeout)

        return client.text(
            query,
            max_results=max_results,
            backend=backend,
        )

    def _search_with_fallback(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        last_error: Exception | None = None

        for backend in self.BACKENDS:
            try:
                logger.info(
                    "DDGS search: backend=%s query=%r",
                    backend,
                    query,
                )

                raw_results = self._search_backend(
                    backend,
                    query,
                    max_results,
                )

                if raw_results:
                    logger.info(
                        "DDGS search succeeded: backend=%s results=%d",
                        backend,
                        len(raw_results),
                    )
                    return raw_results

                logger.warning(
                    "DDGS backend returned no results: %s",
                    backend,
                )

            except TimeoutException as exc:
                last_error = exc
                logger.warning(
                    "DDGS backend timed out: %s: %s",
                    backend,
                    exc,
                )

            except DDGSException as exc:
                last_error = exc
                logger.warning(
                    "DDGS backend failed: %s: %s",
                    backend,
                    exc,
                )

            except Exception as exc:
                # Protect Baxx from provider-specific exceptions changing in
                # future DDGS versions.
                last_error = exc
                logger.warning(
                    "Unexpected DDGS backend error: %s: %s",
                    backend,
                    exc,
                )

        if last_error is not None:
            raise last_error

        return []

    def search(
        self,
        query: str,
        max_results: int = 5,
    ) -> list[SearchResult]:

        query = query.strip()

        if not query:
            return []

        raw_results = self._search_with_fallback(
            query,
            max_results,
        )

        results: list[SearchResult] = []

        for item in raw_results:
            title = str(
                item.get("title") or ""
            ).strip()

            url = str(
                item.get("href") or ""
            ).strip()

            snippet = str(
                item.get("body") or ""
            ).strip()

            if not title or not url:
                continue

            results.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source="ddgs",
                )
            )

        return results
