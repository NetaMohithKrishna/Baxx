import re

from core.router import Router

from .bir import CanonicalRequest
from .duckling_layer import DucklingLayer
from .normalizer import normalize, normalize_math
from .spacy_layer import get_spacy_layer


_OPERATION_MAP = {
    "time": "current_time",
    "date": "current_date",
    "calculator": "calculate",
    "memory_write": "remember",
    "memory_recall": "recall",
    "memory_delete": "forget",
    "respond": "respond",
    "llm": "generate",
    "empty": "empty",
}


class Canonicalizer:

    def __init__(
        self,
        router: Router | None = None,
    ):
        self.router = router or Router()

        self.spacy = get_spacy_layer()
        self.duckling = DucklingLayer()

    def parse(
        self,
        text: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ) -> CanonicalRequest:

        raw = str(text).strip()

        normalized = normalize(raw)

        spacy_entities = self.spacy.extract(raw)

        duckling_entities = []

        if self._needs_duckling(normalized):
            duckling_entities = self.duckling.parse(
                normalized
            )

        route, data = self.router.route(
            raw,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )

        intent = (
            data.get("intent")
            if isinstance(data, dict)
            else None
        )

        confidence = (
            float(data.get("confidence", 1.0))
            if isinstance(data, dict)
            else 1.0
        )

        source = (
            data.get("source")
            if isinstance(data, dict)
            else None
        )

        if not source:
            source = "hard"

        # Canonical intent takes precedence over the
        # old execution route for structured requests.
        if intent == "calculation":
            route = "calculator"
            operation = "calculate"
        else:
            operation = _OPERATION_MAP.get(
                route
            )

        entities = {
            "spacy": spacy_entities,
            "duckling": duckling_entities,
        }

        if route == "calculator":
            entities["expression"] = data.get(
                "expression"
            ) or self._canonical_calculation(raw)

        if route == "memory_write":
            entities["memory_text"] = (
                self._canonical_memory_text(raw)
            )

        if route == "memory_delete":
            entities["memory_query"] = raw

        if route == "respond" and isinstance(data, dict) and data.get("text"):
            entities["text"] = data["text"]

        return CanonicalRequest(
            raw_text=raw,
            normalized_text=normalized,
            route=route,
            intent=intent or route,
            operation=operation,
            entities=entities,
            sources=(source,),
            confidence=confidence,
        )

    @staticmethod
    def _canonical_calculation(text: str) -> str:

        value = normalize_math(text).strip()

        patterns = (
            r"(?:please\s+)?multiply\s+"
            r"(-?[0-9.]+)\s+(?:by|times)\s+"
            r"(-?[0-9.]+)$",

            r"multiply\s+"
            r"(-?[0-9.]+)\s+(?:by|times)\s+"
            r"(-?[0-9.]+)$",

            r"(-?[0-9.]+)\s+times\s+"
            r"(-?[0-9.]+)$",

            r"(-?[0-9.]+)\s+multiplied\s+by\s+"
            r"(-?[0-9.]+)$",

            r"(?:please\s+)?calculate\s+"
            r"(-?[0-9.]+)\s*"
            r"([+*/-])\s*"
            r"(-?[0-9.]+)$",
        )

        for pattern in patterns:

            match = re.match(
                pattern,
                value,
                flags=re.IGNORECASE,
            )

            if not match:
                continue

            groups = match.groups()

            if len(groups) == 2:
                return (
                    f"{groups[0]} * {groups[1]}"
                )

            if len(groups) == 3:
                return (
                    f"{groups[0]} {groups[1]} "
                    f"{groups[2]}"
                )

        # Already mathematical form.
        value = re.sub(
            r"[^0-9+*/().%\- ]",
            " ",
            value,
        )

        value = re.sub(
            r"\s+",
            " ",
            value,
        ).strip()

        return value

    @staticmethod
    def _canonical_memory_text(text: str) -> str:

        value = str(text).strip()

        value = re.sub(
            r"^\s*(?:please\s+)?(?:remember|save|store|retain|keep|record|note|add)(?:\s+(?:that|this|it|the\s+following|to\s+memory))?\s+",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()

        return value

    @staticmethod
    def _needs_duckling(
        normalized: str,
    ) -> bool:

        markers = (
            "today",
            "tomorrow",
            "yesterday",
            "date",
            "time",
            "am",
            "pm",
            "minute",
            "minutes",
            "hour",
            "hours",
            "percent",
            "percentage",
            "kg",
            "g",
            "meter",
            "meters",
            "km",
            "degree",
            "degrees",
        )

        return any(
            marker in normalized
            for marker in markers
        )
