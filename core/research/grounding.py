from __future__ import annotations

from dataclasses import dataclass

from .evidence import EvidencePassage
from .types import SearchResult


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
