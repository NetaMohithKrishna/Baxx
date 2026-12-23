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
        # Strip stray outer quotes if the prompt is quoted ("What is 19 * 47?")
        if len(raw) >= 2 and ((raw[0] in "\"'“‘" and raw[-1] in "\"'”’") or (raw.count(raw[0]) == 1 and raw[0] in "\"“") or (raw.count(raw[-1]) == 1 and raw[-1] in "\"”")):
            raw = raw.strip("\"'“”‘’").strip()

        normalized = normalize(raw)

        spacy_entities = self.spacy.extract(raw)

        duckling_entities = []

        if self._needs_duckling(normalized):
            duckling_entities = self.duckling.parse(
                normalized
            )

        rr = (
            self.router.route_structured(
                raw,
                previous_user=previous_user,
                previous_intent=previous_intent,
            )
            if hasattr(self.router, "route_structured")
            else None
        )
        if rr is not None:
            route = rr.route
            intent = rr.intent
            confidence = rr.confidence
            source = rr.source or "hard"
            data = rr.model_dump()
        else:
            route, data = self.router.route(
                raw,
                previous_user=previous_user,
                previous_intent=previous_intent,
            )
            intent = data.get("intent") if isinstance(data, dict) else None
            confidence = float(data.get("confidence", 1.0)) if isinstance(data, dict) else 1.0
            source = (data.get("source") if isinstance(data, dict) else None) or "hard"

        # Respect Router's _is_math() decision: symbolic equations/variables keep route="llm"
        calc_expr = ""
        if route == "calculator":
            operation = "calculate"
            calc_expr = (
                data.get("expression")
                if isinstance(data, dict) and data.get("expression")
                else self._canonical_calculation(raw)
            )
        else:
            operation = _OPERATION_MAP.get(
                route
            )

        entities = {
            "spacy": spacy_entities,
            "duckling": duckling_entities,
        }

        if route == "calculator":
            entities["expression"] = calc_expr or data.get(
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
        value = re.sub(
            r"^\s*(?:please\s+)?(?:calculate|compute|solve|work\s+out|what\s+is|how\s+much\s+is)\s+",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(r"[^0-9+*/().%\- ]", " ", value)
        return re.sub(r"\s+", " ", value).strip()

    @staticmethod
    def _canonical_memory_text(text: str) -> str:

        value = str(text).strip().strip("\"'“”‘’").strip()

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
