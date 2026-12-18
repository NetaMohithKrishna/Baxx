from __future__ import annotations

import logging
from dataclasses import dataclass

from .hybrid_client import (
    HybridResearchClient,
    RetrievedEvidence,
)
from .ranker import SourceRanker
from .retrieved_verifier import RetrievedEvidenceVerifier
from .web import WebSearchProvider


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HybridResearchResult:
    query: str
    search_results: list
    ranked_sources: list
    evidence: list[RetrievedEvidence]
    verification: object


class HybridResearchPipeline:

    # Targeted official-source discovery for common ecosystems.
    #
    # This is deliberately small and deterministic. It supplements ordinary
    # web search; it does not replace it.
    OFFICIAL_SITE_HINTS = (
        (
            "llama.cpp",
            "site:github.com/ggml-org/llama.cpp",
        ),
        (
            "pytorch",
            "site:pytorch.org/docs",
        ),
        (
            "tensorflow",
            "site:tensorflow.org",
        ),
        (
            "hugging face",
            "site:huggingface.co/docs",
        ),
        (
            "transformers",
            "site:huggingface.co/docs/transformers",
        ),
        (
            "cuda",
            "site:docs.nvidia.com/cuda",
        ),
        (
            "nvidia",
            "site:docs.nvidia.com",
        ),
        (
            "kubernetes",
            "site:kubernetes.io/docs",
        ),
        (
            "docker",
            "site:docs.docker.com",
        ),
        (
            "git",
            "site:git-scm.com/docs",
        ),
        (
            "cmake",
            "site:cmake.org/cmake/help",
        ),
        (
            "python",
            "site:docs.python.org",
        ),
        (
            "c++",
            "site:en.cppreference.com",
        ),
    )

    def __init__(
        self,
        endpoint: str = (
            "http://127.0.0.1:8091/retrieve"
        ),
        verifier: RetrievedEvidenceVerifier | None = None,
        skip_verification: bool = False,
    ):
        self.search = WebSearchProvider()
        self.ranker = SourceRanker()

        # Share verifier instance when passed (avoids loading NLI +
        # embedding models twice on the same 4GB GPU when
        # DeepResearchManager also holds a verifier).
        self.verifier = verifier

        # When True, verify() is skipped entirely. Used by deep research
        # where verification runs once globally over merged evidence.
        self.skip_verification = skip_verification

        self.client = HybridResearchClient(
            endpoint=endpoint
        )
        self.last_search_results: list | None = None
        self.last_ranked_sources: list | None = None

    def _official_search_queries(
        self,
        query: str,
    ) -> list[str]:
        import re as _re
        lowered = query.lower()
        if "site:" in lowered:
            return []

        queries = []

        for keyword, site_filter in self.OFFICIAL_SITE_HINTS:
            if _re.search(rf"(?<![a-z0-9]){_re.escape(keyword)}(?![a-z0-9])", lowered):
                queries.append(
                    f"{site_filter} {query}"
                )

        if "llama.cpp" in lowered:
            queries.extend(
                [
                    "site:github.com/ggml-org/llama.cpp/tools/fit-params "
                    "llama_params_fit fit params GPU memory",
                    "site:github.com/ggml-org/llama.cpp "
                    "llama_params_fit GPU memory fitting",
                    "site:github.com/ggml-org/llama.cpp "
                    "fit-params README GPU memory",
                ]
            )

        return queries

    @staticmethod
    def _canonical_url(
        url: str,
    ) -> str:
        return (
            url.strip()
            .lower()
            .rstrip("/")
        )

    def _deduplicate_results(
        self,
        results: list,
    ) -> list:
        seen = set()
        unique = []

        for result in results:
            key = self._canonical_url(
                result.url
            )

            if not key:
                continue

            if key in seen:
                continue

            seen.add(key)
            unique.append(result)

        return unique

    def _collect_search_results(
        self,
        query: str,
        max_sources: int,
    ) -> list:
        # -----------------------------------------------------
        # Normal search
        # -----------------------------------------------------

        try:
            normal_results = self.search.search(
                query,
                max_results=max_sources * 2,
            )
        except Exception as exc:
            from core.browser import CaptchaChallengeError
            from core.research.web import DirectAPIError
            if isinstance(exc, (CaptchaChallengeError, DirectAPIError)):
                raise
            # Normal web search is best-effort. Continue to targeted
            # official-source discovery even when every DDGS backend fails.
            logger.warning(
                "Normal web search unavailable; continuing with "
                "official-source discovery: %s",
                exc,
            )
            normal_results = []

        combined = list(normal_results)

        # -----------------------------------------------------
        # Short-circuit: if primary search succeeded only via
        # Wikipedia fallback, DDGS is clearly rate-limited.
        # Running official-source discovery (which also uses DDGS)
        # will just burn 10+ seconds per question for nothing.
        # -----------------------------------------------------

        if normal_results and all(
            getattr(r, "source", "") == "wikipedia"
            or str(getattr(r, "source", "")).endswith("_api")
            for r in normal_results
        ):
            logger.info(
                "Skipping official-source discovery "
                "(authoritative fallback/API results already present)"
            )
            return self._deduplicate_results(combined)

        # -----------------------------------------------------
        # Targeted official-source discovery
        # -----------------------------------------------------

        official_queries = (
            self._official_search_queries(
                query
            )
        )

        # Efficiency guards:
        # 1. If primary search already returned >= 3 results, we don't need
        #    supplementary official-source queries — we have enough.
        # 2. Cap at 1 query. When DDGS is healthy, 1 site: query finds the
        #    official source. When DDGS is degraded, 1 wasted query costs
        #    ~30s instead of 120s for 4.
        if len(normal_results) >= 3:
            logger.info(
                "Skipping official-source discovery "
                "(%d primary results — enough)", len(normal_results),
            )
            return self._deduplicate_results(combined)

        official_queries = official_queries[:1]

        for official_query in official_queries:

            try:
                official_results = (
                    self.search.search(
                        official_query,
                        max_results=max_sources,
                    )
                )

                logger.info(
                    "Official-source discovery: "
                    "query=%r results=%d",
                    official_query,
                    len(official_results),
                )

                combined.extend(
                    official_results
                )

            except Exception as exc:
                # Official discovery is supplementary.
                # A failure here must never kill normal research.
                logger.warning(
                    "Official-source discovery failed: "
                    "query=%r error=%s",
                    official_query,
                    exc,
                )

        # -----------------------------------------------------
        # Merge + URL deduplication
        # -----------------------------------------------------

        return self._deduplicate_results(
            combined
        )

    @staticmethod
    def _source_domain(result) -> str:
        url = str(getattr(result, "url", "") or "").strip()

        if "://" not in url:
            return ""

        return (
            url.split("://", 1)[1]
            .split("/", 1)[0]
            .lower()
            .split(":", 1)[0]
            .removeprefix("www.")
        )

    def _select_diverse_sources(
        self,
        ranked_sources: list,
        max_sources: int,
    ) -> list:
        if len(ranked_sources) <= max_sources:
            return ranked_sources

        selected = []
        used_domains = set()

        # Pass 1:
        # Keep the highest-ranked source from each distinct domain.
        for result in ranked_sources:
            domain = self._source_domain(result)

            if domain and domain in used_domains:
                continue

            selected.append(result)

            if domain:
                used_domains.add(domain)

            if len(selected) >= max_sources:
                return selected

        # Pass 2:
        # If there are not enough distinct domains, fill remaining slots
        # using the original authority ranking.
        selected_ids = {id(item) for item in selected}

        for result in ranked_sources:
            if id(result) in selected_ids:
                continue

            selected.append(result)

            if len(selected) >= max_sources:
                break

        return selected

    def research(
        self,
        query: str,
        max_sources: int = 5,
        top_k: int = 5,
    ) -> HybridResearchResult:
        self.last_search_results = None
        self.last_ranked_sources = None

        # -----------------------------------------------------
        # 1. Search
        # -----------------------------------------------------

        search_results = (
            self._collect_search_results(
                query,
                max_sources,
            )
        )
        self.last_search_results = search_results

        if not search_results:
            raise RuntimeError(
                "No web search results were available. "
                "DDGS backends may be temporarily unavailable."
            )

        # -----------------------------------------------------
        # 2. Baxx source ranking
        #
        # official/research/vendor sources are ranked before
        # generic secondary sources.
        # -----------------------------------------------------

        ranked_sources = self.ranker.rank(
            query,
            search_results,
        )

        ranked_sources = self._select_diverse_sources(
            ranked_sources,
            max_sources,
        )
        self.last_ranked_sources = ranked_sources

        # -----------------------------------------------------
        # 3. Convert SearchResult objects into service payload
        # -----------------------------------------------------

        sources = []

        for source_rank, result in enumerate(
            ranked_sources,
            start=1,
        ):

            sources.append(
                {
                    "url": result.url,
                    "title": result.title,

                    "domain": getattr(
                        result,
                        "domain",
                        "",
                    ),

                    "snippet": getattr(
                        result,
                        "snippet",
                        "",
                    ),

                    "relevance_score":
                        getattr(
                            result,
                            "relevance_score",
                            None,
                        ),

                    "evidence_level":
                        getattr(
                            result,
                            "evidence_level",
                            "secondary",
                        ),

                    "source": getattr(result, "source", ""),

                    # Preserve Baxx's source ranking.
                    "source_rank":
                        source_rank,
                }
            )

        # -----------------------------------------------------
        # 4. Crawl + hybrid retrieval
        # -----------------------------------------------------

        evidence = self.client.retrieve_evidence(
            query=query,
            sources=sources,
            top_k=top_k,
        )

        if self.skip_verification or self.verifier is None:
            # Caller will verify globally over merged evidence.
            verification = None
        else:
            verification = self.verifier.verify(
                query=query,
                evidence=evidence,
            )

        return HybridResearchResult(
            query=query,
            search_results=search_results,
            ranked_sources=ranked_sources,
            evidence=evidence,
            verification=verification,
        )
