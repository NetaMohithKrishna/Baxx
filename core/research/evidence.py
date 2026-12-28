from __future__ import annotations
from core.output import emit

import re
from dataclasses import dataclass

from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)


@dataclass(frozen=True)
class EvidencePassage:
    text: str
    score: float
    index: int


class EvidenceSelector:
    """
    Extract and rank passages relevant to a research question.

    Uses the Baxx compute policy:
    - CUDA when available
    - CPU fallback otherwise

    The semantic model is loaded lazily.
    """

    MODEL_NAME = (
        "sentence-transformers/"
        "all-MiniLM-L6-v2"
    )

    def __init__(
        self,
        max_passages: int = 5,
        min_chars: int = 120,
        max_chars: int = 1800,
    ):
        self.max_passages = max_passages
        self.min_chars = min_chars
        self.max_chars = max_chars

        self.compute = ComputeManager()
        self._model = None
        self._device = None

    def select(
        self,
        query: str,
        text: str,
    ) -> list[EvidencePassage]:

        query = query.strip()
        text = text.strip()

        if not query or not text:
            return []

        passages = self._build_passages(text)

        if not passages:
            return []

        try:
            scores = self._semantic_scores(
                query,
                passages,
            )
        except Exception as exc:
            emit(
                "Evidence semantic ranking unavailable; "
                f"using lexical fallback: {exc}"
            )
            scores = self._lexical_scores(
                query,
                passages,
            )

        ranked = [
            EvidencePassage(
                text=passage,
                score=float(score),
                index=index,
            )
            for index, (passage, score) in enumerate(
                zip(passages, scores)
            )
        ]

        ranked.sort(
            key=lambda item: item.score,
            reverse=True,
        )

        return ranked[
            : self.max_passages
        ]

    def _build_passages(
        self,
        text: str,
    ) -> list[str]:

        paragraphs = [
            self._clean_paragraph(part)
            for part in re.split(
                r"\n\s*\n+",
                text,
            )
        ]

        paragraphs = [
            paragraph
            for paragraph in paragraphs
            if len(paragraph) >= self.min_chars
        ]

        if not paragraphs:
            paragraphs = [
                self._clean_paragraph(line)
                for line in text.splitlines()
            ]

            paragraphs = [
                paragraph
                for paragraph in paragraphs
                if len(paragraph) >= self.min_chars
            ]

        passages = []
        current = ""

        for paragraph in paragraphs:
            if not current:
                current = paragraph
                continue

            candidate = (
                current
                + "\n\n"
                + paragraph
            )

            if len(candidate) <= self.max_chars:
                current = candidate
            else:
                passages.append(current)
                current = paragraph

        if current:
            passages.append(current)

        return passages

    def _semantic_scores(
        self,
        query: str,
        passages: list[str],
    ) -> list[float]:

        model = self._get_model()

        embeddings = model.encode(
            [query] + passages,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        query_vector = embeddings[0]
        passage_vectors = embeddings[1:]

        return [
            float(query_vector @ passage_vector)
            for passage_vector in passage_vectors
        ]

    def _get_model(self):
        if self._model is not None:
            return self._model

        try:
            from sentence_transformers import (
                SentenceTransformer,
            )
        except ImportError as exc:
            raise RuntimeError(
                "sentence-transformers is not installed"
            ) from exc

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        self._device = (
            "cuda"
            if plan.accelerator.value == "cuda"
            else "cpu"
        )

        emit(
            "Evidence model device:",
            self._device,
        )

        self._model = SentenceTransformer(
            self.MODEL_NAME,
            device=self._device,
        )

        return self._model

    @staticmethod
    def _lexical_scores(
        query: str,
        passages: list[str],
    ) -> list[float]:

        terms = {
            term
            for term in re.findall(
                r"[a-zA-Z0-9_.-]{3,}",
                query.lower(),
            )
        }

        if not terms:
            return [0.0] * len(passages)

        scores = []

        for passage in passages:
            words = set(
                re.findall(
                    r"[a-zA-Z0-9_.-]{3,}",
                    passage.lower(),
                )
            )

            overlap = (
                len(terms & words)
                / len(terms)
            )

            scores.append(overlap)

        return scores

    @staticmethod
    def _clean_paragraph(
        paragraph: str,
    ) -> str:

        paragraph = paragraph.strip()

        paragraph = re.sub(
            r"\s+",
            " ",
            paragraph,
        )

        return paragraph
