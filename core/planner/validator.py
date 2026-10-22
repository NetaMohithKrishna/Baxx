from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.resources.capabilities import CapabilityRegistry


class PlannerValidationError(ValueError):
    """Raised when planner output violates the Baxx planner contract."""


class PlannerValidator:
    """Validate and sanitize output produced by the 1.5B planner."""

    def __init__(
        self,
        schema_path: str | Path = "core/planner/schema.json",
        capability_registry: CapabilityRegistry | None = None,
    ) -> None:
        self.schema_path = Path(schema_path)

        try:
            self.schema = json.loads(
                self.schema_path.read_text(
                    encoding="utf-8"
                )
            )
        except (
            OSError,
            json.JSONDecodeError,
        ) as exc:
            raise RuntimeError(
                f"Unable to load planner schema: "
                f"{self.schema_path}"
            ) from exc

        self.capability_registry = (
            capability_registry
            or CapabilityRegistry()
        )

        self._validate_schema_definition()

    def _validate_schema_definition(self) -> None:
        """Validate the parts of schema.json used by this validator."""

        required = self.schema.get("required")
        properties = self.schema.get("properties")

        if not isinstance(required, list):
            raise RuntimeError(
                "Planner schema has invalid 'required' definition"
            )

        if not isinstance(properties, dict):
            raise RuntimeError(
                "Planner schema has invalid 'properties' definition"
            )

    @staticmethod
    def _require_string(
        value: Any,
        field: str,
    ) -> str:
        if not isinstance(value, str):
            raise PlannerValidationError(
                f"Planner field '{field}' must be a string"
            )

        if not value.strip():
            raise PlannerValidationError(
                f"Planner field '{field}' cannot be empty"
            )

        return value.strip()

    @staticmethod
    def _require_string_list(
        value: Any,
        field: str,
        max_items: int,
    ) -> list[str]:
        if not isinstance(value, list):
            raise PlannerValidationError(
                f"Planner field '{field}' must be an array"
            )

        if len(value) > max_items:
            raise PlannerValidationError(
                f"Planner field '{field}' exceeds "
                f"maximum size of {max_items}"
            )

        result: list[str] = []

        for item in value:
            if not isinstance(item, str):
                raise PlannerValidationError(
                    f"Planner field '{field}' must contain "
                    "only strings"
                )

            item = item.strip()

            if not item:
                raise PlannerValidationError(
                    f"Planner field '{field}' contains "
                    "an empty string"
                )

            result.append(item)

        return result

    def validate(
        self,
        payload: Any,
    ) -> dict[str, Any]:

        if not isinstance(payload, dict):
            raise PlannerValidationError(
                "Planner output must be a JSON object"
            )

        required = self.schema["required"]
        properties = self.schema["properties"]

        missing = [
            field
            for field in required
            if field not in payload
        ]

        if missing:
            raise PlannerValidationError(
                "Planner output is missing required fields: "
                + ", ".join(missing)
            )

        unexpected = [
            field
            for field in payload
            if field not in properties
        ]

        if unexpected:
            raise PlannerValidationError(
                "Planner output contains unexpected fields: "
                + ", ".join(unexpected)
            )

        intent = self._require_string(
            payload["intent"],
            "intent",
        )

        operation = self._require_string(
            payload["operation"],
            "operation",
        )

        complexity = self._require_string(
            payload["complexity"],
            "complexity",
        )

        allowed_intents = set(
            properties["intent"]["enum"]
        )

        if intent not in allowed_intents:
            raise PlannerValidationError(
                f"Invalid planner intent: {intent}"
            )

        allowed_operations = set(
            properties["operation"]["enum"]
        )

        if operation not in allowed_operations:
            raise PlannerValidationError(
                f"Invalid planner operation: {operation}"
            )

        allowed_complexities = set(
            properties["complexity"]["enum"]
        )

        if complexity not in allowed_complexities:
            raise PlannerValidationError(
                f"Invalid planner complexity: {complexity}"
            )

        entities = self._require_string_list(
            payload["entities"],
            "entities",
            properties["entities"]["maxItems"],
        )

        capabilities = self._require_string_list(
            payload["capabilities"],
            "capabilities",
            properties["capabilities"]["maxItems"],
        )

        if len(capabilities) != len(set(capabilities)):
            raise PlannerValidationError(
                "Planner capabilities must be unique"
            )

        approved_capabilities = {
            binding.capability
            for binding in self.capability_registry.all()
        }

        unknown_capabilities = sorted(
            set(capabilities)
            - approved_capabilities
        )

        if unknown_capabilities:
            raise PlannerValidationError(
                "Planner requested unregistered capabilities: "
                + ", ".join(unknown_capabilities)
            )

        return {
            "intent": intent,
            "operation": operation,
            "entities": entities,
            "capabilities": capabilities,
            "complexity": complexity,
        }
