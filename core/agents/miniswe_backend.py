from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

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

    @staticmethod
    def _fallback_diagnostic_review(
        task: str,
        cwd: str,
        test_output: str,
        timeout: int,
        prior_error: str = "",
    ) -> AgentResult:
        """Read-only LLM diagnostic review when mini-SWE CLI is unavailable or errors out."""
        ws = Path(cwd).resolve()
        snippets: list[str] = []
        for pyf in sorted(ws.glob("*.py"))[:4]:
            try:
                content = pyf.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if content:
                snippets.append(f"=== {pyf.name} ===\n{content[:1800]}")

        fallback_text = (
            f"Direct diagnostic review (mini-SWE fallback{': ' + prior_error if prior_error else ''}):\n"
            f"{(test_output or '')[-2000:]}"
        )
        try:
            from core.providers import (
                ChainManager,
                ChainResolver,
                HealthChecker,
                ProviderRegistry,
                QuotaTracker,
            )
            from .direct_backend import DirectCodeBackend

            resolver = ChainResolver(
                registry=ProviderRegistry(),
                chains=ChainManager(),
                quota=QuotaTracker(),
                health=HealthChecker(),
            )
            resolution = resolver.resolve("fix")
            if resolution:
                entry = resolution.entries[0]
                api_key = "sk-local-dummy"
                if entry.provider.api_key_env:
                    api_key = os.environ.get(entry.provider.api_key_env, "")
                if api_key or entry.provider.api_key_env is None:
                    files_ctx = "\n\n".join(snippets)
                    prompt = (
                        f"Task:\n{task}\n\n"
                        f"Test output:\n{(test_output or '')[-1500:]}\n\n"
                        f"Workspace files:\n{files_ctx}\n\n"
                        "Diagnose the failing file/function and give the exact minimal fix in 5 concise bullet lines."
                    )
                    diagnosis = DirectCodeBackend._chat_completion(
                        base_url=entry.provider.base_url,
                        api_key=api_key or "sk-local-dummy",
                        model_id=entry.model.id,
                        messages=[
                            {"role": "system", "content": "You are a read-only code reviewer. Diagnose test failures concisely."},
                            {"role": "user", "content": prompt},
                        ],
                        timeout=min(timeout, 45),
                        max_tokens=350,
                    )
                    return AgentResult(
                        ok=True,
                        agent=f"{MiniSWEBackend.name}:fallback",
                        task=task,
                        output=diagnosis,
                        data={"fallback": True, "provider": entry.provider.name, "model": entry.model.id},
                    )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/agents/miniswe_backend.py: %s", exc)

        return AgentResult(
            ok=True,
            agent=f"{MiniSWEBackend.name}:fallback",
            task=task,
            output=fallback_text,
            data={"fallback": True},
        )

    def review(
        self,
        task: str,
        cwd: str,
        test_output: str,
        timeout: int = 600,
    ) -> AgentResult:
        resolved = self._resolve_command()
        if not resolved:
            return self._fallback_diagnostic_review(
                task, cwd, test_output, timeout, prior_error="mini-SWE-agent not installed"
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

                if process.returncode == 0 and "ModuleNotFoundError" not in (output or ""):
                    return AgentResult(
                        ok=True,
                        agent=self.name,
                        task=task,
                        output=output or "",
                        data={
                            "returncode": process.returncode,
                            "review_workspace": str(review_dir),
                        },
                    )
                return self._fallback_diagnostic_review(
                    task,
                    cwd,
                    test_output,
                    timeout,
                    prior_error=f"mini exited {process.returncode}",
                )

            except (OSError, PermissionError) as exc:
                return self._fallback_diagnostic_review(
                    task, cwd, test_output, timeout, prior_error=str(exc)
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
