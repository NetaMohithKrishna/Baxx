from __future__ import annotations

from enum import Enum


class ResearchMode(str, Enum):
    DIRECT = "direct"
    VERIFY = "verify"
    WEB = "web"


WEB_TRIGGERS = (
    "latest",
    "today",
    "current",
    "recent",
    "news",
    "release",
    "version",
    "price",
    "pricing",
    "specification",
    "specifications",
    "official",
    "search",
    "look up",
    "look it up",
    "research",
    "find papers",
    "find paper",
    "paper",
    "papers",
    "sources",
    "source",
    "citation",
    "citations",
    "verify",
    "what happened",
    "this year",
    "2026",
)


VERIFY_TRIGGERS = (
    "compare",
    "comparison",
    "technically",
    "accurate",
    "is it true",
    "correct",
    "difference between",
)


class ResearchPolicy:

    def classify(
        self,
        text: str,
    ) -> ResearchMode:

        normalized = text.lower().strip()

        if not normalized:
            return ResearchMode.DIRECT

        for trigger in WEB_TRIGGERS:
            if trigger in normalized:
                return ResearchMode.WEB

        for trigger in VERIFY_TRIGGERS:
            if trigger in normalized:
                return ResearchMode.VERIFY

        return ResearchMode.DIRECT
