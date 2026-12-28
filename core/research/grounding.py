from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .evidence import EvidencePassage
from .types import SearchResult


_AI_LORA_CTX_RE = re.compile(
    r"\b(?:vram|fine[- ]?tun(?:e|ed|ing)?|llm|weights?|adapter|gguf|qlora|peft|transformers?|gpu|model)\b",
    re.IGNORECASE,
)
_RATIO_ZERO_CTX_RE = re.compile(
    r"\b(?:count|ratchet|bare\s+except|stays?|score|passed|failing|errors?|warnings?)\b",
    re.IGNORECASE,
)
_SHADOW_LIB_NOISE_RE = re.compile(
    r"\b(?:library\s+genesis|libgen|sci-?hub|shadow\s+librar(?:y|ies)|z-?library)\b",
    re.IGNORECASE,
)
_METRIC_SPEC_RE: tuple[tuple[str, re.Pattern[str], re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "star count",
        re.compile(r"\b(?:star\s+count|how\s+many\s+stars|github\s+stars?|stargazers?)\b", re.IGNORECASE),
        re.compile(r"(?:\b(?:is|are|at|shows?|has|have|currently)\s+0(?:\s+stars?)?\b|\b0\s+stars?\b)", re.IGNORECASE),
        re.compile(r"(?:\bstars?\b.{0,40}\b0\b|\b0\b.{0,40}\bstars?\b|stargazers?.{0,40}\b0\b)", re.IGNORECASE),
    ),
    (
        "fork count",
        re.compile(r"\b(?:fork\s+count|how\s+many\s+forks|github\s+forks?)\b", re.IGNORECASE),
        re.compile(r"(?:\b(?:is|are|at|shows?|has|have|currently)\s+0(?:\s+forks?)?\b|\b0\s+forks?\b)", re.IGNORECASE),
        re.compile(r"(?:\bforks?\b.{0,40}\b0\b|\b0\b.{0,40}\bforks?\b)", re.IGNORECASE),
    ),
)


def domain_disambiguation_note(query: str) -> str:
    """Return a short deterministic disambiguation hint for known ambiguous tokens."""
    text = (query or "").strip()
    if not text:
        return ""
    notes: list[str] = []
    if re.search(r"\bLoRA\b", text) and _AI_LORA_CTX_RE.search(text):
        notes.append(
            "Domain note: 'LoRA' here means Low-Rank Adaptation for neural network fine-tuning (NOT LoRa wireless radio)."
        )
    if re.search(r"(?<!\d)0\s*/\s*0(?!\d)", text) and _RATIO_ZERO_CTX_RE.search(text):
        notes.append(
            "Notation note: '0/0' here is a literal count ratio (0 out of 0), NOT arithmetic division by zero."
        )
    return "\n".join(notes)


def filter_relevant_evidence(query: str, evidence: list[Any]) -> list[Any]:
    """Drop clearly off-topic shadow-library noise unless the query explicitly asks about it."""
    if not evidence:
        return evidence
    q = (query or "").strip()
    if _SHADOW_LIB_NOISE_RE.search(q):
        return evidence
    filtered = [
        item for item in evidence
        if not _SHADOW_LIB_NOISE_RE.search(
            f"{getattr(item, 'title', '')} {getattr(item, 'content', '')}"
        )
    ]
    return filtered


def guard_ungrounded_zero_metrics(query: str, answer: str, evidence: list[Any]) -> str:
    """Block fabricated '0 stars' / '0 forks' claims when fetched evidence never confirms 0."""
    q = (query or "").strip()
    a = (answer or "").strip()
    if not q or not a:
        return answer
    corpus = "\n".join(
        f"{getattr(item, 'title', '')} {getattr(item, 'content', '')}"
        for item in (evidence or [])
    )
    for label, q_re, a_zero_re, ev_zero_re in _METRIC_SPEC_RE:
        if q_re.search(q) and a_zero_re.search(a) and not ev_zero_re.search(corpus):
            return (
                f"The fetched sources did not expose the current {label} for this query, "
                "so I cannot verify it without guessing."
            )
    return answer


@dataclass(frozen=True)
class GroundedSource:
    source: SearchResult
    passages: tuple[EvidencePassage, ...]


@dataclass(frozen=True)
class GroundedResearch:
    query: str
    sources: tuple[GroundedSource, ...]
    search_from_cache: bool

    @property
    def empty(self) -> bool:
        return not self.sources

    def context(
        self,
        max_chars: int = 12_000,
    ) -> str:
        lines = [
            "GROUNDED RESEARCH EVIDENCE",
            f"Question: {self.query}",
            "",
        ]

        used_chars = 0

        for source_index, grounded in enumerate(
            self.sources,
            1,
        ):
            source = grounded.source

            lines.extend(
                [
                    f"[SOURCE {source_index}]",
                    f"Title: {source.title}",
                    f"URL: {source.url}",
                    f"Evidence level: {source.evidence_level}",
                    f"Source score: {source.relevance_score:.3f}",
                    "",
                ]
            )

            for passage_index, passage in enumerate(
                grounded.passages,
                1,
            ):
                block = (
                    f"[PASSAGE {source_index}.{passage_index}] "
                    f"score={passage.score:.3f}\n"
                    f"{passage.text}\n\n"
                )

                if (
                    used_chars
                    + len(block)
                    > max_chars
                ):
                    return "\n".join(lines)

                lines.append(block)
                used_chars += len(block)

        return "\n".join(lines)
