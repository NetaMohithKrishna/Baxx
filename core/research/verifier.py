from __future__ import annotations

import re
from dataclasses import dataclass

from sentence_transformers import CrossEncoder, SentenceTransformer

from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)

from .grounding import GroundedResearch


@dataclass(frozen=True)
class ClaimCheck:
    left_source: int
    right_source: int
    left_passage: int
    right_passage: int

    semantic_similarity: float

    contradiction_score: float
    entailment_score: float
    neutral_score: float

    relation: str


@dataclass(frozen=True)
class VerificationReport:
    checks: tuple[ClaimCheck, ...]
    candidate_pairs: int = 0
    skipped_pairs: int = 0

    @property
    def contradictions(self) -> tuple[ClaimCheck, ...]:
        return tuple(
            check
            for check in self.checks
            if check.relation == "contradiction"
        )

    @property
    def has_contradictions(self) -> bool:
        return bool(self.contradictions)


class EvidenceVerifier:
    """
    Claim-aware evidence verifier.

    NLI is only applied when passages first pass a
    semantic/technical relevance gate.

    This avoids treating unrelated technical passages
    as contradictions.
    """

    NLI_MODEL = (
        "cross-encoder/"
        "nli-MiniLM2-L6-H768"
    )

    EMBEDDING_MODEL = (
        "sentence-transformers/"
        "all-MiniLM-L6-v2"
    )

    CONTRADICTION_THRESHOLD = 0.75
    SEMANTIC_THRESHOLD = 0.52
    STRONG_SEMANTIC_THRESHOLD = 0.72

    def __init__(
        self,
        contradiction_threshold: float = CONTRADICTION_THRESHOLD,
        semantic_threshold: float = SEMANTIC_THRESHOLD,
        strong_semantic_threshold: float = STRONG_SEMANTIC_THRESHOLD,
    ):
        self.contradiction_threshold = (
            contradiction_threshold
        )
        self.semantic_threshold = (
            semantic_threshold
        )
        self.strong_semantic_threshold = (
            strong_semantic_threshold
        )

        self.compute = ComputeManager()

        self._nli_model = None
        self._embedding_model = None

        self._nli_device = None
        self._embedding_device = None

    def verify(
        self,
        research: GroundedResearch,
    ) -> VerificationReport:

        # ---------------------------------------------------------
        # Build passage list
        # ---------------------------------------------------------

        passages = []

        for source_index, source in enumerate(
            research.sources,
            start=1,
        ):
            for passage_index, passage in enumerate(
                source.passages,
                start=1,
            ):
                passages.append(
                    {
                        "source": source_index,
                        "passage": passage_index,
                        "text": passage.text,
                    }
                )

        if len(passages) < 2:
            return VerificationReport(
                checks=(),
                candidate_pairs=0,
                skipped_pairs=0,
            )

        # ---------------------------------------------------------
        # Generate cross-source pairs only
        # ---------------------------------------------------------

        raw_pairs = []

        for left_index in range(len(passages)):
            left = passages[left_index]

            for right_index in range(
                left_index + 1,
                len(passages),
            ):
                right = passages[right_index]

                if left["source"] == right["source"]:
                    continue

                raw_pairs.append(
                    (left, right)
                )

        # ---------------------------------------------------------
        # Semantic prefilter
        # ---------------------------------------------------------

        semantic_scores = self._semantic_scores(
            [
                (pair[0]["text"], pair[1]["text"])
                for pair in raw_pairs
            ]
        )

        candidate_pairs = []
        skipped_pairs = 0

        for pair, similarity in zip(
            raw_pairs,
            semantic_scores,
        ):
            left, right = pair

            anchors = self._shared_technical_anchors(
                left["text"],
                right["text"],
            )

            relevant = (
                similarity
                >= self.strong_semantic_threshold
            ) or (
                similarity
                >= self.semantic_threshold
                and bool(anchors)
            )

            if not relevant:
                skipped_pairs += 1
                continue

            candidate_pairs.append(
                (
                    left,
                    right,
                    similarity,
                )
            )

        if not candidate_pairs:
            return VerificationReport(
                checks=(),
                candidate_pairs=0,
                skipped_pairs=skipped_pairs,
            )

        # ---------------------------------------------------------
        # NLI
        # ---------------------------------------------------------

        nli_model = self._get_nli_model()

        checks = []

        for left, right, similarity in candidate_pairs:

            forward = self._predict(
                nli_model,
                left["text"],
                right["text"],
            )

            reverse = self._predict(
                nli_model,
                right["text"],
                left["text"],
            )

            contradiction_score = min(
                forward[0],
                reverse[0],
            )

            entailment_score = max(
                forward[1],
                reverse[1],
            )

            neutral_score = (
                forward[2] +
                reverse[2]
            ) / 2.0

            # -----------------------------------------------------
            # Strong contradiction rule
            #
            # Contradiction must survive BOTH NLI directions.
            # -----------------------------------------------------

            if (
                contradiction_score
                >= self.contradiction_threshold
                and contradiction_score
                > entailment_score
                and contradiction_score
                > neutral_score
            ):
                relation = "contradiction"

            elif entailment_score >= 0.75:
                relation = "entailment"

            else:
                relation = "neutral"

            checks.append(
                ClaimCheck(
                    left_source=left["source"],
                    right_source=right["source"],
                    left_passage=left["passage"],
                    right_passage=right["passage"],
                    semantic_similarity=similarity,
                    contradiction_score=contradiction_score,
                    entailment_score=entailment_score,
                    neutral_score=neutral_score,
                    relation=relation,
                )
            )

        return VerificationReport(
            checks=tuple(checks),
            candidate_pairs=len(
                candidate_pairs
            ),
            skipped_pairs=skipped_pairs,
        )

    # =============================================================
    # Semantic model
    # =============================================================

    def _semantic_scores(
        self,
        pairs: list[tuple[str, str]],
    ) -> list[float]:

        if not pairs:
            return []

        model = self._get_embedding_model()

        texts = []

        for left, right in pairs:
            texts.append(left)
            texts.append(right)

        embeddings = model.encode(
            texts,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        scores = []

        for index in range(0, len(embeddings), 2):
            left_embedding = embeddings[index]
            right_embedding = embeddings[index + 1]

            similarity = float(
                left_embedding @ right_embedding
            )

            scores.append(similarity)

        return scores

    def _get_embedding_model(self):
        if self._embedding_model is not None:
            return self._embedding_model

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        self._embedding_device = (
            "cuda"
            if plan.accelerator.value == "cuda"
            else "cpu"
        )

        print(
            "Verifier embedding device:",
            self._embedding_device,
        )

        self._embedding_model = (
            SentenceTransformer(
                self.EMBEDDING_MODEL,
                device=self._embedding_device,
            )
        )

        return self._embedding_model

    # =============================================================
    # NLI model
    # =============================================================

    def _get_nli_model(self):

        if self._nli_model is not None:
            return self._nli_model

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        self._nli_device = (
            "cuda"
            if plan.accelerator.value == "cuda"
            else "cpu"
        )

        print(
            "Verifier NLI device:",
            self._nli_device,
        )

        self._nli_model = CrossEncoder(
            self.NLI_MODEL,
            device=self._nli_device,
        )

        return self._nli_model

    # =============================================================
    # NLI prediction
    # =============================================================

    def _predict(
        self,
        model,
        left: str,
        right: str,
    ) -> list[float]:

        prediction = model.predict(
            [(left, right)],
            apply_softmax=True,
        )

        values = [
            float(value)
            for value in prediction[0]
        ]

        if len(values) != 3:
            raise RuntimeError(
                "Unexpected NLI output size: "
                f"{len(values)}"
            )

        return values

    # =============================================================
    # Technical anchor extraction
    # =============================================================

    def _technical_anchors(
        self,
        text: str,
    ) -> set[str]:

        anchors: set[str] = set()

        # CLI flags
        anchors.update(
            re.findall(
                r"--[a-zA-Z0-9_-]+",
                text,
            )
        )

        # Identifiers / API names
        anchors.update(
            re.findall(
                r"\b[a-zA-Z_][a-zA-Z0-9_]{4,}\b",
                text,
            )
        )

        # File paths / source files
        anchors.update(
            re.findall(
                r"\b[a-zA-Z0-9_.-]+\.(?:cpp|h|c|py|yaml|json)\b",
                text,
            )
        )

        stopwords = {
            "about",
            "after",
            "again",
            "available",
            "because",
            "between",
            "could",
            "device",
            "during",
            "first",
            "from",
            "given",
            "using",
            "which",
            "while",
            "would",
            "their",
            "there",
            "these",
            "those",
            "where",
            "model",
            "models",
            "memory",
            "system",
            "source",
            "example",
            "total",
            "value",
            "used",
            "uses",
            "with",
        }

        normalized = set()

        for token in anchors:
            token = token.lower()

            if token in stopwords:
                continue

            if len(token) < 5:
                continue

            normalized.add(token)

        return normalized

    def _shared_technical_anchors(
        self,
        left: str,
        right: str,
    ) -> set[str]:

        return (
            self._technical_anchors(left)
            &
            self._technical_anchors(right)
        )
