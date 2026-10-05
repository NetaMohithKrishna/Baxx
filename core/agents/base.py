from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class AgentResult:
    ok: bool
    agent: str
    task: str
    output: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "agent": self.agent,
            "task": self.task,
            "output": self.output,
            "data": self.data,
            "error": self.error,
        }


class AgentBackend:
    name = "base"

    def available(self) -> bool:
        raise NotImplementedError

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int,
    ) -> AgentResult:
        raise NotImplementedError
