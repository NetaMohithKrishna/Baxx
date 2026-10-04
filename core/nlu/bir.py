from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class CanonicalRequest:
    raw_text: str
    normalized_text: str

    route: str = "unknown"
    intent: str = "unknown"
    operation: str | None = None

    entities: dict[str, Any] = field(default_factory=dict)

    sources: tuple[str, ...] = ()
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "route": self.route,
            "intent": self.intent,
            "operation": self.operation,
            "entities": self.entities,
            "sources": list(self.sources),
            "confidence": self.confidence,
        }

    def __str__(self) -> str:
        return str(self.to_dict())
