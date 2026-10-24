from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .base import AgentBackend, AgentResult


class MiniSWEBackend(AgentBackend):
    name = "mini-swe"

    def __init__(
        self,
        command: str = "mini",
    ) -> None:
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

    def review(
        self,
        task: str,
        cwd: str,
        test_output: str,
        timeout: int = 300,
    ) -> AgentResult:
        resolved = self._resolve_command()
        if not resolved:
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                error="mini-SWE-agent is not installed.",
            )

        source = Path(cwd).resolve()

        with tempfile.TemporaryDirectory(
            prefix="baxx-review-"
        ) as tmp:
            review_dir = Path(tmp) / "workspace"

            shutil.copytree(
                source,
                review_dir,
                ignore=shutil.ignore_patterns(
                    ".git",
                    ".venv",
                    ".venv-*",
                    "__pycache__",
                    "*.gguf",
                    "memory.json",
                    "data/*.db",
                    "baxx-review-*",
                ),
            )

            (review_dir / "BAXX_TEST_RESULT.txt").write_text(
                test_output,
                encoding="utf-8",
            )

            review_task = f"""
You are the review stage of Baxx's coding pipeline.

The implementation was produced by another coding agent.

Your job is ONLY to inspect and diagnose the implementation.

DO NOT intentionally edit, delete, rename, or generate project files.
The actual implementation changes will be performed by Aider later.

Original task:
{task}

The latest test result is in:
BAXX_TEST_RESULT.txt

Inspect the code and test result.

Determine:
1. Why the implementation failed.
2. Which files/functions are responsible.
3. What exact changes should be made.
4. What tests should be rerun.
5. Any edge cases that should be checked.

Return a concise repair report.

End your response with:
REVIEW COMPLETE
""".strip()

            command = [
                self.command,
                "--task",
                review_task,
                "--yolo",
            ]

            env = os.environ.copy()

            try:
                process = subprocess.Popen(
                    command,
                    cwd=review_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=env,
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
                            f"mini-SWE review timed out "
                            f"after {timeout} seconds."
                        ),
                    )

                return AgentResult(
                    ok=process.returncode == 0,
                    agent=self.name,
                    task=task,
                    output=output or "",
                    data={
                        "returncode": process.returncode,
                        "review_workspace": str(
                            review_dir
                        ),
                    },
                    error=(
                        None
                        if process.returncode == 0
                        else (
                            f"mini-SWE exited with "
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

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int = 300,
    ) -> AgentResult:
        return self.review(
            task=task,
            cwd=cwd,
            test_output="No test output supplied.",
            timeout=timeout,
        )
