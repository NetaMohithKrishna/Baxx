from __future__ import annotations
from core.output import emit

import re
from dataclasses import dataclass

import numpy as np
from sentence_transformers import CrossEncoder, SentenceTransformer

from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)

from .hybrid_client import RetrievedEvidence


@dataclass(frozen=True)
class RetrievedClaimCheck:
    left_source_rank: int
    right_source_rank: int

    left_title: str
    right_title: str

    semantic_similarity: float

    contradiction_score: float
    entailment_score: float
    neutral_score: float

    relation: str


@dataclass(frozen=True)
class RetrievedVerificationReport:
    checks: tuple[RetrievedClaimCheck, ...]

    @property
    def contradictions(
        self,
    ) -> tuple[RetrievedClaimCheck, ...]:
        return tuple(
            check
            for check in self.checks
            if check.relation == "contradiction"
        )

    @property
    def has_contradictions(self) -> bool:
        return bool(self.contradictions)


class RetrievedEvidenceVerifier:

    EMBEDDING_MODEL = (
        "sentence-transformers/"
        "all-MiniLM-L6-v2"
    )

    NLI_MODEL = (
        "cross-encoder/"
        "nli-MiniLM2-L6-H768"
    )

    SEMANTIC_THRESHOLD = 0.50
    CONTRADICTION_THRESHOLD = 0.80

    def __init__(self):
        self.compute = ComputeManager()

        self._embedding_model = None
        self._nli_model = None

        self.device = self._select_device()

    def _select_device(self) -> str:

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        if plan.accelerator.value == "cuda":
            return "cuda"

        return "cpu"

    @staticmethod
    def _models_are_cached() -> bool:
        """Check if both models exist in the HF cache.

        Avoids the situation where SentenceTransformer/CrossEncoder
        attempt a download that stalls mid-flight, hanging the entire
        verification call. If the model isn't cached, we skip
        verification entirely instead of downloading on the hot path.
        """
        from pathlib import Path as _Path
        cache = _Path.home() / ".cache" / "huggingface" / "hub"

        def _has_model(repo_dir_name: str) -> bool:
            snapshots = cache / repo_dir_name / "snapshots"
            if not snapshots.exists():
                return False
            for version in snapshots.iterdir():
                if not version.is_dir():
                    continue
                if (version / "model.safetensors").exists():
                    return True
                if (version / "pytorch_model.bin").exists():
                    return True
            return False

        return (
            _has_model("models--sentence-transformers--all-MiniLM-L6-v2")
            and _has_model("models--cross-encoder--nli-MiniLM2-L6-H768")
        )

    def _load_models(self):

        # Fast-fail if models aren't cached. Downloading on the hot path
        # can stall (throttled CDN, blocked network) and hang the caller
        # indefinitely. Better to raise quickly and let the verifier
        # be skipped than to block deep research for 5+ minutes.
        if not self._models_are_cached():
            raise RuntimeError(
                "Verifier models not in HuggingFace cache. "
                "Run scripts/warmup_models.py to download them once, "
                "then retry. Verification is skipped for now."
            )

        if self._embedding_model is None:

            emit(
                "Retrieved verifier embedding device:",
                self.device,
            )

            self._embedding_model = (
                SentenceTransformer(
                    self.EMBEDDING_MODEL,
                    device=self.device,
                )
            )

        if self._nli_model is None:

            emit(
                "Retrieved verifier NLI device:",
                self.device,
            )

            self._nli_model = CrossEncoder(
                self.NLI_MODEL,
                device=self.device,
            )

    def verify(
        self,
        query: str,
        evidence: list[RetrievedEvidence],
    ) -> RetrievedVerificationReport:

        if len(evidence) < 2:
            return RetrievedVerificationReport(
                checks=()
            )

        try:
            self._load_models()
        except Exception as exc:
            # NLI model unavailable (offline machine, blocked CDN,
            # first-run download failed). Verification is optional:
            # the synthesizer accepts an empty check list.
            import logging
            logging.getLogger(__name__).warning(
                "Verifier models unavailable (%s); returning empty "
                "verification. Deep research will proceed without "
                "cross-source contradiction checks.",
                exc,
            )
            return RetrievedVerificationReport(checks=())

        # One evidence passage per source.
        unique = {}

        for item in evidence:

            source_key = (
                item.source_rank
                if item.source_rank is not None
                else item.source_index
            )

            if source_key is None:
                source_key = id(item)

            if source_key not in unique:
                unique[source_key] = item

        selected = list(
            unique.values()
        )

        snippets = [
            self._clean_evidence(
                item.content,
                query,
            )
            for item in selected
        ]

        embeddings = self._embedding_model.encode(
            snippets,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        checks = []

        for left_index in range(
            len(selected)
        ):

            for right_index in range(
                left_index + 1,
                len(selected),
            ):

                similarity = float(
                    np.dot(
                        embeddings[left_index],
                        embeddings[right_index],
                    )
                )

                if similarity < self.SEMANTIC_THRESHOLD:
                    continue

                left_text = snippets[left_index]
                right_text = snippets[right_index]

                forward = self._predict(
                    left_text,
                    right_text,
                )

                reverse = self._predict(
                    right_text,
                    left_text,
                )

                contradiction = min(
                    forward[0],
                    reverse[0],
                )

                entailment = max(
                    forward[1],
                    reverse[1],
                )

                neutral = (
                    forward[2]
                    +
                    reverse[2]
                ) / 2.0

                if (
                    contradiction
                    >= self.CONTRADICTION_THRESHOLD
                    and contradiction > entailment
                    and contradiction > neutral
                ):
                    relation = "contradiction"

                elif entailment >= 0.80:
                    relation = "entailment"

                else:
                    relation = "neutral"

                left = selected[left_index]
                right = selected[right_index]

                checks.append(
                    RetrievedClaimCheck(
                        left_source_rank=(
                            left.source_rank
                            or left.source_index
                            or 0
                        ),
                        right_source_rank=(
                            right.source_rank
                            or right.source_index
                            or 0
                        ),
                        left_title=left.title,
                        right_title=right.title,
                        semantic_similarity=similarity,
                        contradiction_score=contradiction,
                        entailment_score=entailment,
                        neutral_score=neutral,
                        relation=relation,
                    )
                )

        return RetrievedVerificationReport(
            checks=tuple(checks)
        )

    def _predict(
        self,
        left: str,
        right: str,
    ) -> list[float]:

        result = self._nli_model.predict(
            [(left, right)],
            apply_softmax=True,
        )

        return [
            float(value)
            for value in result[0]
        ]

    def _clean_evidence(
        self,
        text: str,
        query: str,
    ) -> str:

        # Remove fenced code blocks.
        text = re.sub(
            r"```.*?```",
            "",
            text,
            flags=re.DOTALL,
        )

        lines = []

        for line in text.splitlines():

            stripped = line.strip()

            if not stripped:
                continue

            lower = stripped.lower()

            noise_prefixes = (
                "ggml_",
                "llama_params_fit:",
                "llama_params_fit_impl:",
                "build:",
                "warning:",
                "server is listening",
                "operator ():",
            )

            if lower.startswith(
                noise_prefixes
            ):
                continue

            if stripped.startswith(">"):
                continue

            if stripped.count("--") >= 3:
                continue

            if stripped.count("\\") >= 6:
                continue

            lines.append(stripped)

        text = " ".join(lines)

        text = re.sub(
            r"\s+",
            " ",
            text,
        ).strip()

        sentences = re.split(
            r"(?<=[.!?])\s+",
            text,
        )

        query_terms = self._terms(
            query
        )

        scored = []

        for sentence in sentences:

            sentence = sentence.strip()

            if len(sentence) < 35:
                continue

            if len(sentence) > 500:
                continue

            terms = self._terms(
                sentence
            )

            overlap = len(
                terms & query_terms
            )

            score = float(
                overlap
            )

            technical_terms = (
                "memory",
                "gpu",
                "vram",
                "cuda",
                "model",
                "context",
                "layer",
                "fit",
                "offload",
                "device",
            )

            lower = sentence.lower()

            for term in technical_terms:
                if (
                    term in query_terms
                    and term in lower
                ):
                    score += 0.25

            scored.append(
                (
                    score,
                    sentence,
                )
            )

        scored.sort(
            key=lambda item: item[0],
            reverse=True,
        )

        selected = [
            sentence
            for _, sentence in scored[:4]
        ]

        if not selected:
            return text[:1200]

        return " ".join(
            selected
        )

    def _terms(
        self,
        text: str,
    ) -> set[str]:

        words = re.findall(
            r"[A-Za-z0-9_.-]{3,}",
            text.lower(),
        )

        stopwords = {
            "the",
            "and",
            "for",
            "that",
            "with",
            "this",
            "from",
            "into",
            "about",
            "using",
            "what",
            "how",
            "does",
            "are",
            "was",
            "were",
            "which",
            "when",
            "where",
            "than",
            "then",
            "have",
            "has",
            "will",
            "can",
            "only",
            "also",
            "their",
            "they",
            "them",
            "your",
            "you",
        }

        return {
            word
            for word in words
            if word not in stopwords
        }
