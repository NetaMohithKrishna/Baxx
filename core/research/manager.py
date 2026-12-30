from __future__ import annotations

import logging
import os

from pathlib import Path

logger = logging.getLogger(__name__)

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
        cache_path: str | Path | None = None,
    ):
        if cache_path is None:
            from core.config import BASE_DIR
            cache_path = BASE_DIR / "data" / "research.db"
        elif not Path(cache_path).is_absolute():
            from core.config import BASE_DIR
            cache_path = BASE_DIR / cache_path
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
        self.on_before_synthesize = None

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
            low_q = query.lower()
            is_realtime = any(
                k in low_q
                for k in (
                    "news", "latest", "today", "weather", "current", "price", "score",
                    "recent", "right now", "stock", "release", "version", "update",
                    "live", "breaking", "2025", "2026", "2027",
                )
            )
            ttl = 120.0 if is_realtime else 21600.0
            cached = self.cache.get(
                query,
                limit=max_results * 3,
                max_age_seconds=ttl,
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

        if raw_results:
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

        # 0. Optional sqlite-vec semantic cache check (smart TTL: 0s private, 10m live, 7d docs).
        _sem_emb = None
        _sem_cache = None
        if os.environ.get("BAXX_SEMANTIC_CACHE", "1").strip().lower() not in ("0", "false", "off", "no"):
            try:
                from core.research.semantic_cache import SemanticSearchCache, classify_ttl_seconds
                if classify_ttl_seconds(query) > 0:
                    _sem_cache = SemanticSearchCache()
                    if _sem_cache.enabled:
                        from tools.rag import LocalRAG
                        _sem_emb = LocalRAG()._embed([query])[0]
                        _hit = _sem_cache.get(_sem_emb, max_distance=0.18)
                        if _hit and isinstance(_hit.get("payload"), dict) and _hit["payload"].get("answer"):
                            from core.turn_telemetry import record_guard_event
                            record_guard_event("semantic_cache_hit")
                            cached_ans = ResearchAnswer(
                                answer=str(_hit["payload"]["answer"]),
                                evidence=tuple(),
                                from_cache=True,
                            )
                            self.last_answer = cached_ans
                            return cached_ans
            except Exception as exc:
                logger.debug("SemanticSearchCache lookup skipped: %s", exc)

        # Primary path: hybrid pipeline + LLM synthesis.
        # Falls back to lightweight search digest when:
        #   - The web search returns no results (DDGS down)
        #   - Page fetching fails for all sources
        #   - The LLM server is offline (Connection refused on :8080)
        hybrid_result = None
        try:
            hybrid_result = self.hybrid.research(
                query=query,
                max_sources=max_sources,
                top_k=top_k,
            )

            # Single-shot entity-match verification: retry once with clean entity query
            # when retrieved snippets miss the subject (e.g. ServiceNow instead of NVIDIA).
            try:
                from core.research.entity_verify import verify_evidence_matches_entities
                ev_blob = " ".join(
                    str(getattr(ev, "content", "") or getattr(ev, "snippet", "") or "")
                    for ev in (getattr(hybrid_result, "evidence", None) or ())
                )
                matched, _missing, retry_q = verify_evidence_matches_entities(query, ev_blob)
                if not matched and retry_q and retry_q.lower() != query.lower():
                    from core.turn_telemetry import record_guard_event
                    record_guard_event("entity_verify_retry")
                    retry_res = self.hybrid.research(query=retry_q, max_sources=max_sources, top_k=top_k)
                    if getattr(retry_res, "evidence", None):
                        hybrid_result = retry_res
            except Exception as exc:
                logger.debug("Entity verification retry skipped: %s", exc)

            self.last_hybrid_result = hybrid_result

            if callable(getattr(self, "on_before_synthesize", None)):
                try:
                    self.on_before_synthesize()
                except Exception as exc:
                    logger.debug("Pre-synthesis LLM warmup skipped: %s", exc)

            synth_prompt = getattr(self, "_synthesis_user_prompt", None) or query
            try:
                answer = self.synthesizer.synthesize(
                    query=query,
                    evidence=hybrid_result.evidence,
                    verification=hybrid_result.verification,
                    user_prompt=synth_prompt,
                )
            except TypeError:
                answer = self.synthesizer.synthesize(
                    query=query,
                    evidence=hybrid_result.evidence,
                    verification=hybrid_result.verification,
                )

            if _sem_cache is not None and _sem_emb is not None and getattr(answer, "answer", ""):
                try:
                    _sem_cache.put(query, _sem_emb, {"answer": str(answer.answer)})
                except Exception as exc:
                    logger.debug("SemanticSearchCache store skipped: %s", exc)

            self.last_answer = answer
            return answer
        except Exception as exc:
            from core.browser import CaptchaChallengeError
            from core.research.web import DirectAPIError
            if isinstance(exc, CaptchaChallengeError):
                raise
            if isinstance(exc, DirectAPIError):
                return ResearchAnswer(
                    answer=str(exc),
                    evidence=tuple(),
                )
            _msg = str(exc)
            if "LLM server unavailable" in _msg or "Connection refused" in _msg:
                logger.warning(
                    "Hybrid research unavailable (%s); falling back to "
                    "lightweight search digest",
                    exc,
                )
            else:
                logger.warning(
                    "Hybrid research unavailable (%s); falling back to "
                    "lightweight search digest",
                    exc,
                )

        # Fallback: lightweight search digest directly.
        # Reuse already collected sources from hybrid research if available
        # to avoid slow duplicate web searches.
        results = []
        if hybrid_result is not None:
            results = list(
                getattr(hybrid_result, "ranked_sources", None)
                or getattr(hybrid_result, "search_results", None)
                or []
            )
        elif getattr(self.hybrid, "last_ranked_sources", None):
            results = list(self.hybrid.last_ranked_sources)
        elif getattr(self.hybrid, "last_search_results", None):
            results = list(self.hybrid.last_search_results)

        # Only perform a separate web search if hybrid research didn't already run one
        if not results and getattr(self.hybrid, "last_search_results", None) is None:
            bundle = self.search(
                query,
                max_results=max_sources,
            )
            results = list(bundle.results)

        if not results:
            raise RuntimeError(
                "Research unavailable: hybrid pipeline offline and no "
                "search results returned."
            )

        parts = []
        for idx, r in enumerate(results[:3], 1):
            title = (r.title or "").strip()
            url = (r.url or "").strip()
            snippet = (r.snippet or "").strip()[:300]
            block = f"{idx}. {title}"
            if url:
                block += f"\n   {url}"
            if snippet:
                block += f"\n   {snippet}"
            parts.append(block)

        digest = "Here's what I found:\n\n" + "\n\n".join(parts)

        try:
            import inspect as _inspect

            sig = _inspect.signature(ResearchAnswer)
            kwargs = {}
            for name, param in sig.parameters.items():
                if name == "self":
                    continue
                if name == "query":
                    kwargs[name] = query
                elif name in ("answer", "text", "content", "summary", "body"):
                    kwargs[name] = digest
                elif name in ("sources", "results", "citations"):
                    kwargs[name] = results
                elif name == "evidence":
                    kwargs[name] = []
                elif name == "verification":
                    kwargs[name] = None
                elif name in ("confidence", "score"):
                    kwargs[name] = 0.0
                elif param.default is _inspect.Parameter.empty:
                    kwargs[name] = []
            answer = ResearchAnswer(**kwargs)
        except Exception as exc:
            logger.error(
                "Could not construct ResearchAnswer (%s); raising cleanly",
                exc,
            )
            raise RuntimeError(
                f"Research synthesis unavailable offline ({exc})"
            ) from exc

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
