from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from core.config import LLM_SERVER_URL
from .validator import PlannerValidator


class PlannerError(RuntimeError):
    """Raised when the planner cannot produce a valid plan."""


class Planner:
    """Qwen planner for Baxx request classification."""

    def __init__(
        self,
        endpoint: str | None = None,
        model: str = "Qwen2.5-1.5B-Instruct-Q4_K_M",
        schema_path: str | Path = Path(__file__).resolve().parent / "schema.json",
        validator: PlannerValidator | None = None,
        timeout: float = 120.0,
    ) -> None:
        if endpoint is None:
            endpoint = os.getenv("BAXX_PLANNER_URL")
            if not endpoint:
                endpoint = self._resolve_default_endpoint()

        self.endpoint = endpoint
        self.model = model
        self.timeout = timeout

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

        self.validator = (
            validator
            or PlannerValidator(
                schema_path=self.schema_path
            )
        )

    @staticmethod
    def _resolve_default_endpoint() -> str:
        # Check router port 18080 first
        try:
            with urllib.request.urlopen("http://127.0.0.1:18080/v1/models", timeout=0.3):
                return "http://127.0.0.1:18080/v1/chat/completions"
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/planner/planner.py: %s", exc)
        return f"{LLM_SERVER_URL}/v1/chat/completions"

    def _system_prompt(self) -> str:
        schema_text = json.dumps(
            self.schema,
            indent=2,
            ensure_ascii=False,
        )

        approved_caps = sorted({
            binding.capability
            for binding in self.validator.capability_registry.all()
        })
        caps_clause = ""
        if approved_caps:
            caps_clause = (
                "\nApproved capabilities to choose from:\n"
                + ", ".join(approved_caps)
                + "\n"
            )

        return (
            "You are the Baxx request planner.\n\n"
            "Your job is ONLY to classify the user's request "
            "and select capabilities.\n\n"
            "Rules:\n"
            "1. Return ONLY one valid JSON object.\n"
            "2. Follow the supplied JSON schema exactly.\n"
            "3. Do not answer the user's question.\n"
            "4. Do not generate code.\n"
            "5. Do not invent capabilities.\n"
            "6. Capabilities must be selected only when clearly "
            "needed for the request.\n"
            "7. If no approved capability is needed, return "
            "an empty capabilities array.\n"
            "8. Do not name concrete models, tools, resources, "
            "or providers in the capabilities field.\n"
            f"{caps_clause}\n"
            "JSON schema:\n"
            f"{schema_text}"
        )

    @staticmethod
    def _extract_content(response: dict[str, Any]) -> str:
        try:
            choices = response["choices"]

            if not isinstance(choices, list) or not choices:
                raise PlannerError(
                    "Planner response contains no choices"
                )

            message = choices[0]["message"]
            content = message["content"]

        except (
            KeyError,
            IndexError,
            TypeError,
        ) as exc:
            raise PlannerError(
                "Invalid planner response structure"
            ) from exc

        if not isinstance(content, str):
            raise PlannerError(
                "Planner response content is not a string"
            )

        return content.strip()

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise PlannerError(
                "Planner returned invalid JSON"
            ) from exc

        if not isinstance(payload, dict):
            raise PlannerError(
                "Planner JSON must be an object"
            )

        return payload

    def plan(self, user_request: str) -> dict[str, Any]:
        user_request = user_request.strip()

        if not user_request:
            raise ValueError(
                "Planner request cannot be empty"
            )

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": self._system_prompt(),
                },
                {
                    "role": "user",
                    "content": user_request,
                },
            ],
            "temperature": 0,
            "max_tokens": 160,
            "stream": False,
        }

        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json"
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
            ) as response:
                raw = response.read().decode(
                    "utf-8"
                )

        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
        ) as exc:
            raise PlannerError(
                "Unable to contact planner model"
            ) from exc

        try:
            response_data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PlannerError(
                "Planner server returned invalid JSON"
            ) from exc

        content = self._extract_content(
            response_data
        )

        planner_output = self._parse_json(
            content
        )

        return self.validator.validate(
            planner_output
        )
