from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from core.integration.security import (
    build_safe_child_env,
    extra_ro_dirs_for_binary,
    wrap_sandbox_command,
)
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
        timeout: int = 600,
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

            # mini-swe 2.4.6 terminates ONLY when it emits the
            # hardcoded sentinel 'echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT'.
            # The prompt below must instruct the model to do that exactly.
            review_task = f"""
You are in READ-ONLY diagnostic mode inside Baxx's coding pipeline.

DO NOT edit, delete, or create any files. Inspect only. A different
agent (Aider) will make the actual changes.

Original task:
{task}

The test failure output is in:
BAXX_TEST_RESULT.txt

Your procedure:
1. Run: cat BAXX_TEST_RESULT.txt
2. Run: cat calculator.py (or whichever file the test references)
3. Run: cat test_*.py (whichever test file is shown in the test output)
4. Diagnose why the test fails.
5. Propose a precise minimal fix.

Write your final report in plain text. Include:
- Which file and function is failing
- Why (what the code does wrong)
- The exact change needed (show the before/after lines)
- What test should verify the fix

When your report is complete, on its OWN line, run exactly:
echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT

Do not run any other command after that.
""".strip()

            command = [
                resolved,
                "--task",
                review_task,
                "--yolo",
            ]

            try:
                ro_dirs = extra_ro_dirs_for_binary(resolved) + [review_dir]
                launch_cmd, sandboxed = wrap_sandbox_command(
                    command,
                    env_var="BAXX_AGENT_SANDBOX",
                    allow_network=True,
                    extra_ro_dirs=ro_dirs,
                    cwd=str(review_dir),
                    error_cls=PermissionError,
                )
                extra_env: dict[str, str] = {}
                if sandboxed:
                    extra_env["HOME"] = "/home/baxx"
                elif "HOME" in os.environ:
                    extra_env["HOME"] = os.environ["HOME"]
                for passthrough in ("OPENAI_API_BASE", "OPENAI_API_KEY"):
                    if passthrough in os.environ:
                        extra_env[passthrough] = os.environ[passthrough]
                env = build_safe_child_env(extra_env)

                process = subprocess.Popen(
                    launch_cmd,
                    cwd=review_dir if not sandboxed else None,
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

            except (OSError, PermissionError) as exc:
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
