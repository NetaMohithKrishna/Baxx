from __future__ import annotations

from pathlib import Path

from .cache import ResearchCache
from .grounding import (
    GroundedResearch,
    GroundedSource,
)
from .hybrid_pipeline import (
    HybridResearchPipeline,
)
from .synthesizer import (
    ResearchAnswer,
    ResearchSynthesizer,
)
from .policy import (
    ResearchMode,
    ResearchPolicy,
)
from .ranker import SourceRanker
from .types import (
    ResearchBundle,
    SearchResult,
)
from .web import WebSearchProvider
from .evidence import EvidencePassage


class ResearchManager:

    def __init__(
        self,
        cache_path: str | Path = "data/research.db",
    ):
        self.policy = ResearchPolicy()

        # Existing lightweight search/cache path remains available through
        # ResearchManager.search().
        self.web = WebSearchProvider()

        self.cache = ResearchCache(
            cache_path
        )

        self.ranker = SourceRanker()

        # New production research path.
        self.hybrid = HybridResearchPipeline()
        self.synthesizer = ResearchSynthesizer()

        # Most recent hybrid result is retained so higher-level callers can
        # inspect evidence/verification without changing gather()'s return
        # type.
        self.last_hybrid_result = None
        self.last_answer = None

    def mode(
        self,
        query: str,
    ) -> ResearchMode:
        return self.policy.classify(query)

    def search(
        self,
        query: str,
        max_results: int = 5,
        use_cache: bool = True,
    ) -> ResearchBundle:

        query = query.strip()

        if not query:
            return ResearchBundle(
                query="",
                results=(),
            )

        cached = []

        if use_cache:
            cached = self.cache.get(
                query,
                limit=max_results * 3,
            )

        if cached:
            ranked = self.ranker.rank(
                query,
                cached,
            )[:max_results]

            return ResearchBundle(
                query=query,
                results=tuple(ranked),
                from_cache=True,
            )

        raw_results = self.web.search(
            query,
            max_results=max_results * 3,
        )

        self.cache.save(
            query,
            raw_results,
        )

        ranked = self.ranker.rank(
            query,
            raw_results,
        )[:max_results]

        return ResearchBundle(
            query=query,
            results=tuple(ranked),
            from_cache=False,
        )

    def research(
        self,
        query: str,
        max_sources: int = 5,
        top_k: int = 5,
    ) -> ResearchAnswer:
        """
        Run the normal grounded research path.

        Exactly one local LLM synthesis call is made after retrieval
        and cross-source verification.
        """

        query = query.strip()

        if not query:
            raise ValueError(
                "Research query cannot be empty."
            )

        result = self.hybrid.research(
            query=query,
            max_sources=max_sources,
            top_k=top_k,
        )

        self.last_hybrid_result = result

        answer = self.synthesizer.synthesize(
            query=query,
            evidence=result.evidence,
            verification=result.verification,
        )

        self.last_answer = answer

        return answer

    @staticmethod
    def _to_search_result(
        evidence,
    ) -> SearchResult:
        score = (
            evidence.final_score
            if evidence.final_score is not None
            else evidence.retrieval_score
        )

        if score is None:
            score = 0.0

        return SearchResult(
            title=evidence.title,
            url=evidence.url,
            snippet=evidence.content[:1000],
            source="hybrid",
            relevance_score=float(score),
            evidence_level=evidence.evidence_level,
        )

    @staticmethod
    def _to_evidence_passage(
        evidence,
        index: int,
    ) -> EvidencePassage:
        score = (
            evidence.retrieval_score
            if evidence.retrieval_score is not None
            else evidence.score
        )

        if score is None:
            score = 0.0

        return EvidencePassage(
            text=evidence.content,
            score=float(score),
            index=index,
        )

    def gather(
        self,
        query: str,
        max_sources: int = 5,
        passages_per_source: int = 3,
        max_chars: int = 12_000,
    ) -> GroundedResearch:

        query = query.strip()

        if not query:
            return GroundedResearch(
                query="",
                sources=(),
                search_from_cache=False,
            )

        # Preserve the old gather() signature while using the new hybrid
        # research stack internally.
        top_k = max(
            max_sources,
            max_sources * max(
                1,
                passages_per_source,
            ),
        )

        result = self.hybrid.research(
            query=query,
            max_sources=max_sources,
            top_k=top_k,
        )

        self.last_hybrid_result = result

        grounded_sources = []

        for index, evidence in enumerate(
            result.evidence,
            start=1,
        ):
            source = self._to_search_result(
                evidence
            )

            passage = self._to_evidence_passage(
                evidence,
                index,
            )

            grounded_sources.append(
                GroundedSource(
                    source=source,
                    passages=(passage,),
                )
            )

        grounded = GroundedResearch(
            query=query,
            sources=tuple(
                grounded_sources
            ),
            search_from_cache=False,
        )

        # Preserve the existing context-budget behavior.
        grounded.context(
            max_chars=max_chars
        )

        return grounded
