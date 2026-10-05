from __future__ import annotations

from pathlib import Path

from .aider_backend import AiderBackend
from .base import AgentBackend, AgentResult
from .miniswe_backend import MiniSWEBackend
from .orchestrator import (
    AgentLoopConfig,
    CodingFeedbackLoop,
)


class AgentGateway:
    def __init__(
        self,
        workspace: str | Path = ".",
    ) -> None:
        self.workspace = str(
            Path(workspace).resolve()
        )

        self.backends: dict[str, AgentBackend] = {
            "aider": AiderBackend(),
            "mini-swe": MiniSWEBackend(),
        }

    def available(self) -> list[str]:
        return [
            name
            for name, backend in self.backends.items()
            if backend.available()
        ]

    def list_agents(self) -> list[dict]:
        return [
            {
                "name": name,
                "available": backend.available(),
            }
            for name, backend in self.backends.items()
        ]

    def run(
        self,
        agent: str,
        task: str,
        cwd: str | None = None,
        timeout: int = 300,
    ) -> AgentResult:
        backend = self.backends.get(agent)

        if backend is None:
            return AgentResult(
                ok=False,
                agent=agent,
                task=task,
                error=f"Unknown agent: {agent}",
            )

        return backend.run(
            task=task,
            cwd=cwd or self.workspace,
            timeout=timeout,
        )

    def run_coding_loop(
        self,
        task: str,
        test_command: str,
        cwd: str | None = None,
        config: AgentLoopConfig | None = None,
    ):
        loop = CodingFeedbackLoop(
            workspace=cwd or self.workspace,
            config=config,
        )

        return loop.run(
            task=task,
            test_command=test_command,
        )
