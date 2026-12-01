from __future__ import annotations

import logging

from dataclasses import dataclass, replace
from urllib.parse import urlparse

from .hybrid_client import RetrievedEvidence
from .hybrid_pipeline import (
    HybridResearchPipeline,
    HybridResearchResult,
)
from .retrieved_verifier import (
    RetrievedEvidenceVerifier,
    RetrievedVerificationReport,
)
from .storm_planner import (
    DeepResearchPlan,
    StormResearchPlanner,
)
logger = logging.getLogger(__name__)

from .synthesizer import (
    ResearchAnswer,
    ResearchSynthesizer,
)


@dataclass(frozen=True)
class DeepResearchResult:
    topic: str
    plan: DeepResearchPlan

    question_results: tuple[
        HybridResearchResult,
        ...
    ]

    evidence: tuple[
        RetrievedEvidence,
        ...
    ]

    verification: RetrievedVerificationReport

    answer: ResearchAnswer


class DeepResearchManager:

    def __init__(
        self,
        max_personas: int = 3,
        max_sources_per_question: int = 3,
        max_evidence: int = 6,
    ):
        self.planner = StormResearchPlanner(
            max_personas=max_personas,
        )

        self.verifier = (
            RetrievedEvidenceVerifier()
        )

        # Pass the same verifier instance AND skip per-question
        # verification. Verification runs once globally over merged
        # evidence after all questions complete — avoids double-loading
        # NLI + embedding models on 4GB GPUs.
        self.pipeline = HybridResearchPipeline(
            verifier=self.verifier,
            skip_verification=True,
        )
        self.pipeline.client.timeout = 180.0

        self.synthesizer = (
            ResearchSynthesizer()
        )

        self.max_sources_per_question = (
            max_sources_per_question
        )

        self.max_evidence = max(
            3,
            max_evidence,
        )

    @staticmethod
    def _canonical_url(
        url: str,
    ) -> str:
        try:
            parsed = urlparse(url)

            return (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path.rstrip("/"),
            )

        except Exception:
            return (
                url.strip().lower(),
            )

    @staticmethod
    def _evidence_quality(
        item: RetrievedEvidence,
    ) -> tuple:
        level_weight = {
            "primary_or_official": 4,
            "research": 3,
            "vendor_or_primary": 2,
            "secondary": 1,
            "community": 0,
            "low": -1,
        }

        authority = level_weight.get(
            item.evidence_level,
            0,
        )

        score = (
            item.final_score
            if item.final_score is not None
            else item.retrieval_score
        )

        if score is None:
            score = item.score

        if score is None:
            score = 0.0

        return (
            authority,
            float(score),
        )

    def _merge_evidence(
        self,
        results: list[HybridResearchResult],
    ) -> list[RetrievedEvidence]:

        # Keep the strongest evidence for each URL.
        unique = {}

        for result in results:
            for item in result.evidence:

                key = self._canonical_url(
                    item.url
                )

                existing = unique.get(key)

                if existing is None:
                    unique[key] = item
                    continue

                if (
                    self._evidence_quality(item)
                    > self._evidence_quality(existing)
                ):
                    unique[key] = item

        candidates = list(
            unique.values()
        )

        # Quality floor: if we have 2+ high-authority sources, drop
        # secondary/wiki-only results. They add noise to the synthesis
        # prompt without adding support, and dilute the effective
        # research quality.
        _HIGH_QUALITY_LEVELS = {
            "primary_or_official",
            "research",
            "vendor_or_primary",
        }
        high_count = sum(
            1 for c in candidates
            if c.evidence_level in _HIGH_QUALITY_LEVELS
        )
        if high_count >= 2:
            candidates = [
                c for c in candidates
                if c.evidence_level in _HIGH_QUALITY_LEVELS
            ]
            logger.info(
                "Quality floor applied: kept %d high-authority sources, "
                "dropped %d secondary sources.",
                len(candidates),
                len(unique) - len(candidates),
            )

        # Authority-first global ordering.
        candidates.sort(
            key=self._evidence_quality,
            reverse=True,
        )

        selected = candidates[
            : self.max_evidence
        ]

        # Give every final source a unique global S#.
        normalized = []

        for source_rank, item in enumerate(
            selected,
            start=1,
        ):
            normalized.append(
                replace(
                    item,
                    rank=source_rank,
                    source_rank=source_rank,
                )
            )

        return normalized

    def research(
        self,
        topic: str,
    ) -> DeepResearchResult:

        topic = topic.strip()

        if not topic:
            raise ValueError(
                "Deep research topic cannot be empty."
            )

        # -------------------------------------------------
        # 1. STORM planning
        # -------------------------------------------------

        plan = self.planner.plan(
            topic
        )

        if not plan.questions:
            raise RuntimeError(
                "STORM produced no usable research questions."
            )

        # -------------------------------------------------
        # 2. Baxx research for each STORM question
        # -------------------------------------------------

        question_results = []
        queries_to_run = list(plan.questions)
        norm_topic = topic.lower().strip(" ?.!\"'")
        if norm_topic and all(
            q.lower().strip(" ?.!\"'") != norm_topic for q in queries_to_run
        ):
            queries_to_run.insert(0, topic)

        for question_index, question in enumerate(
            queries_to_run,
            start=1,
        ):
            print(
                f"[deep] research question {question_index}/{len(queries_to_run)}: {question}"
            )

            try:
                result = self.pipeline.research(
                    query=question,
                    max_sources=(
                        self.max_sources_per_question
                    ),
                    top_k=4,
                )
            except (TimeoutError, OSError, RuntimeError) as exc:
                print(
                    f"[deep] skipped question {question_index}: {exc}"
                )
                continue

            question_results.append(
                result
            )

        if not question_results:
            raise RuntimeError(
                "Deep research failed: every STORM question retrieval failed."
            )

        # -------------------------------------------------
        # 3. Merge and globally rank evidence
        # -------------------------------------------------

        evidence = self._merge_evidence(
            question_results
        )

        if not evidence:
            raise RuntimeError(
                "Deep research produced no evidence."
            )

        # -------------------------------------------------
        # 4. Global cross-source verification
        # -------------------------------------------------

        verification = self.verifier.verify(
            query=topic,
            evidence=evidence,
        )

        # -------------------------------------------------
        # 5. ONE final Qwen synthesis call
        # -------------------------------------------------

        research_prompt = (
            f"{topic}\n\n"
            "The topic was decomposed into these deep-research "
            "questions:\n"
            + "\n".join(
                f"- {question}"
                for question in plan.questions
            )
        )

        answer = self.synthesizer.synthesize(
            query=research_prompt,
            evidence=evidence,
            verification=verification,
        )

        return DeepResearchResult(
            topic=topic,
            plan=plan,
            question_results=tuple(
                question_results
            ),
            evidence=tuple(
                evidence
            ),
            verification=verification,
            answer=answer,
        )
