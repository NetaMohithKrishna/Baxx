from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    source: str = "web"
    fetched_at: str = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        ).isoformat()
    )
    relevance_score: float = 0.0
    evidence_level: str = "unknown"


@dataclass(frozen=True)
class ResearchBundle:
    query: str
    results: tuple[SearchResult, ...]
    from_cache: bool = False

    @property
    def empty(self) -> bool:
        return not self.results

    def context(self) -> str:
        if not self.results:
            return ""

        lines = [
            "WEB RESEARCH EVIDENCE",
            f"Query: {self.query}",
            "",
        ]

        for index, result in enumerate(
            self.results,
            1,
        ):
            lines.extend(
                [
                    f"[{index}] {result.title}",
                    f"URL: {result.url}",
                    f"Evidence level: {result.evidence_level}",
                    (
                        "Relevance score: "
                        f"{result.relevance_score:.2f}"
                    ),
                    f"Snippet: {result.snippet}",
                    "",
                ]
            )

        return "\n".join(lines)
