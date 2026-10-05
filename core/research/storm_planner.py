from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


DEFAULT_MODEL = "openai/baxx-local-qwen2.5-7b"
DEFAULT_API_BASE = "http://127.0.0.1:8080/v1"


@dataclass(frozen=True)
class DeepResearchPlan:
    topic: str
    personas: tuple[str, ...]
    questions: tuple[str, ...]


class StormResearchPlanner:
    """
    Lightweight Baxx-side proxy for the isolated STORM worker.

    knowledge-storm remains installed only in .venv-storm.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_base: str = DEFAULT_API_BASE,
        max_tokens: int = 256,
        max_personas: int = 3,
        python_executable: str | None = None,
    ):
        self.model = model
        self.api_base = api_base
        self.max_tokens = max_tokens
        self.max_personas = max_personas

        repo_root = Path(
            __file__
        ).resolve().parents[2]

        self.python_executable = (
            python_executable
            or str(
                repo_root
                / ".venv-storm"
                / "bin"
                / "python"
            )
        )

        self.worker = (
            repo_root
            / "services"
            / "storm_planner_worker.py"
        )

    def plan(
        self,
        topic: str,
        max_personas: int | None = None,
    ) -> DeepResearchPlan:

        topic = topic.strip()

        if not topic:
            raise ValueError(
                "Deep research topic cannot be empty."
            )

        persona_count = (
            max_personas
            if max_personas is not None
            else self.max_personas
        )

        persona_count = max(
            1,
            min(persona_count, 8),
        )

        payload = {
            "topic": topic,
            "model": self.model,
            "api_base": self.api_base,
            "max_tokens": self.max_tokens,
            "max_personas": persona_count,
        }

        completed = subprocess.run(
            [
                self.python_executable,
                str(self.worker),
            ],
            input=json.dumps(
                payload
            ),
            text=True,
            capture_output=True,
            check=False,
            cwd=str(
                self.worker.parent.parent
            ),
        )

        if completed.returncode != 0:
            stderr = (
                completed.stderr.strip()
            )

            raise RuntimeError(
                "STORM worker failed"
                + (
                    f": {stderr}"
                    if stderr
                    else "."
                )
            )

        # STORM/LiteLLM may emit logging text.
        # Find the JSON response among stdout lines.
        result = None

        for line in reversed(
            completed.stdout.splitlines()
        ):
            line = line.strip()

            if not line:
                continue

            try:
                candidate = json.loads(
                    line
                )
            except json.JSONDecodeError:
                continue

            if isinstance(candidate, dict):
                result = candidate
                break

        if result is None:
            raise RuntimeError(
                "STORM worker returned no valid JSON."
            )

        if not result.get("ok"):
            raise RuntimeError(
                result.get(
                    "error",
                    "Unknown STORM worker error.",
                )
            )

        return DeepResearchPlan(
            topic=result["topic"],
            personas=tuple(
                result.get(
                    "personas",
                    [],
                )
            ),
            questions=tuple(
                result.get(
                    "questions",
                    [],
                )
            ),
        )
