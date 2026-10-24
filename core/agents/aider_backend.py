from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from .base import AgentBackend, AgentResult


class AiderBackend(AgentBackend):
    name = "aider"

    def __init__(self, command: str = "aider") -> None:
        self.command = command

    def _resolve_command(self) -> str | None:
        if shutil.which(self.command) is not None:
            return self.command
        venv_candidate = Path(sys.executable).parent / self.command
        if venv_candidate.is_file() and os.access(venv_candidate, os.X_OK):
            return str(venv_candidate)
        return None

    def available(self) -> bool:
        return self._resolve_command() is not None

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int = 300,
    ) -> AgentResult:
        resolved = self._resolve_command()
        if not resolved:
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                error="Aider is not installed.",
            )

        command = [
            resolved,
            "--message",
            task,
        ]

        extra = os.environ.get(
            "BAXX_AIDER_ARGS",
            "",
        ).strip()

        if extra:
            command.extend(shlex.split(extra))

        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )

            try:
                output, _ = process.communicate(
                    timeout=timeout
                )
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    os.killpg(
                        process.pid,
                        signal.SIGKILL,
                    )

                output, _ = process.communicate()

                return AgentResult(
                    ok=False,
                    agent=self.name,
                    task=task,
                    output=output or "",
                    error=(
                        f"Aider timed out after "
                        f"{timeout} seconds."
                    ),
                )

            return AgentResult(
                ok=process.returncode == 0,
                agent=self.name,
                task=task,
                output=output or "",
                data={
                    "returncode": process.returncode,
                    "command": command,
                },
                error=(
                    None
                    if process.returncode == 0
                    else (
                        f"Aider exited with "
                        f"code {process.returncode}."
                    )
                ),
            )

        except OSError as exc:
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                error=str(exc),
            )
