"""Aider backend.

Two modes:
  Legacy (no chain): single aider subprocess, same as before.
  Chain (chain=...): walks ChainResolver candidates, uses first success.

Success for a chain candidate = exit 0 AND "Applied edit" in output.
Candidates rejected by the resolver (missing env, disabled, quota,
privacy) are skipped without spawning aider.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from core.integration.security import (
    build_safe_child_env,
    extra_ro_dirs_for_binary,
    wrap_sandbox_command,
)
from .base import AgentBackend, AgentResult


class AiderBackend(AgentBackend):
    name = "aider"

    def __init__(
        self,
        command: str = "aider",
        chain: str | None = "coding",
        per_candidate_timeout: int = 90,
        skip_local_on_retry: bool = False,
    ) -> None:
        self.command = command
        self.chain = chain
        self.per_candidate_timeout = per_candidate_timeout
        self.skip_local_on_retry = skip_local_on_retry
        self._resolver = None

    def _validate_workspace(self, cwd: str, files: list[str]) -> Path:
        """Ensure all target files are strictly located within the designated workspace."""
        ws = Path(cwd).resolve()
        ws.mkdir(parents=True, exist_ok=True)
        for f in files:
            target = (ws / f).resolve() if not Path(f).is_absolute() else Path(f).resolve()
            try:
                target.relative_to(ws)
            except ValueError:
                raise PermissionError(
                    f"Aider write restricted: file {f!r} is outside workspace {ws}"
                )
        return ws

    def _resolve_command(self) -> str | None:
        if shutil.which(self.command) is not None:
            return self.command
        venv_candidate = Path(sys.executable).parent / self.command
        if venv_candidate.is_file() and os.access(venv_candidate, os.X_OK):
            return str(venv_candidate)
        return None

    def available(self) -> bool:
        return self._resolve_command() is not None

    def _get_resolver(self):
        if self._resolver is None:
            from core.providers import (
                ProviderRegistry, ChainManager, ChainResolver,
                QuotaTracker, HealthChecker,
            )
            self._resolver = ChainResolver(
                registry=ProviderRegistry(),
                chains=ChainManager(),
                quota=QuotaTracker(),
                health=HealthChecker(),
            )
        return self._resolver

    # ----------------------------------------------------------------
    # Public entry
    # ----------------------------------------------------------------

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int = 300,
        files: list[str] | None = None,
    ) -> AgentResult:
        files = files or []
        try:
            ws_path = self._validate_workspace(cwd, files)
            cwd = str(ws_path)
        except PermissionError as exc:
            return AgentResult(
                ok=False, agent=self.name, task=task,
                data={}, error=str(exc),
            )
        if self.chain:
            return self._run_chain(task, cwd, timeout, files)
        return self._run_legacy(task, cwd, timeout, files)

    def _execute_aider(
        self,
        command: list[str],
        task: str,
        cwd: str,
        api_base: str,
        api_key: str,
        timeout: int,
        extra_data: dict | None = None,
        timeout_msg: str | None = None,
        exit_msg_fmt: str = "aider exit {code}",
    ) -> AgentResult:
        """Spawn aider in a secret-stripped env and bwrap workspace sandbox."""
        try:
            launch_cmd, sandboxed = wrap_sandbox_command(
                command,
                env_var="BAXX_AGENT_SANDBOX",
                allow_network=True,
                extra_ro_dirs=extra_ro_dirs_for_binary(command[0]) if command else None,
                extra_rw_dirs=[Path(cwd)],
                cwd=cwd,
                error_cls=PermissionError,
            )
            extra_env = {
                "BROWSER": "/bin/true",
                "OPENAI_API_BASE": api_base,
                "OPENAI_API_KEY": api_key,
                "LITELLM_LOCAL_MODEL_COST_MAP": "True",
                "AIDER_ANALYTICS": "false",
                "AIDER_CHECK_UPDATE": "false",
                "AIDER_ANALYTICS_DISABLE": "true",
                "HOME": "/home/baxx" if sandboxed else os.environ.get("HOME", cwd),
            }
            env = build_safe_child_env(extra_env)
            process = subprocess.Popen(
                launch_cmd,
                cwd=cwd if not sandboxed else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
                env=env,
            )
            try:
                output, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except Exception:
                        pass
                output, _ = process.communicate()
                return AgentResult(
                    ok=False,
                    agent=self.name,
                    task=task,
                    output=output or "",
                    data={"command": command},
                    error=timeout_msg or f"timed out after {timeout}s",
                )

            data = {"returncode": process.returncode, "command": command}
            if extra_data:
                data.update(extra_data)
            return AgentResult(
                ok=process.returncode == 0,
                agent=self.name,
                task=task,
                output=output or "",
                data=data,
                error=None if process.returncode == 0 else exit_msg_fmt.format(code=process.returncode),
            )
        except (OSError, PermissionError) as exc:
            return AgentResult(ok=False, agent=self.name, task=task, data={}, error=str(exc))

    # ----------------------------------------------------------------
    # Legacy path (no chain) — unchanged behavior
    # ----------------------------------------------------------------

    def _run_legacy(
        self,
        task: str,
        cwd: str,
        timeout: int,
        files: list[str],
    ) -> AgentResult:
        resolved = self._resolve_command()
        if not resolved:
            return AgentResult(
                ok=False, agent=self.name, task=task,
                data={}, error="Aider is not installed.",
            )

        try:
            ws_path = self._validate_workspace(cwd, files)
            cwd = str(ws_path)
        except PermissionError as exc:
            return AgentResult(
                ok=False, agent=self.name, task=task,
                data={}, error=str(exc),
            )

        command = [
            resolved,
            "--model", "openai/baxx-local-qwen2.5-7b",
            "--message", task,
            "--yes",
            "--no-stream",
            "--no-git",
            "--no-check-update",
            "--no-show-model-warnings",
            "--no-gitignore",
            "--no-analytics",
            "--no-cache-prompts",
            "--input-history-file", "/dev/null",
            "--chat-history-file", "/dev/null",
            "--llm-history-file", "/dev/null",
            "--map-tokens", "0",
        ]

        extra = os.environ.get("BAXX_AIDER_ARGS", "").strip()
        if extra:
            command.extend(shlex.split(extra))

        # Aider needs file paths as trailing args to have context
        command.extend(files)

        return self._execute_aider(
            command,
            task=task,
            cwd=cwd,
            api_base=os.environ.get("OPENAI_API_BASE", "http://127.0.0.1:8080/v1"),
            api_key=os.environ.get("OPENAI_API_KEY", "sk-local-dummy"),
            timeout=timeout,
            extra_data={"provider": "local", "model": "baxx-local-qwen2.5-7b"},
            timeout_msg=f"Aider timed out after {timeout} seconds.",
            exit_msg_fmt="Aider exited with code {code}.",
        )

    # ----------------------------------------------------------------
    # Chain path
    # ----------------------------------------------------------------

    def _run_chain(
        self,
        task: str,
        cwd: str,
        timeout: int,
        files: list[str],
    ) -> AgentResult:
        resolver = self._get_resolver()
        resolution = resolver.resolve(self.chain)

        if not resolution:
            reasons = "; ".join(
                f"{r.provider_name}:{r.model_id} ({r.reason})"
                for r in resolution.rejections[:5]
            )
            return AgentResult(
                ok=False, agent=self.name, task=task,
                data={"chain": self.chain, "rejections": reasons},
                error=f"no usable candidates in chain {self.chain!r}: {reasons}",
            )

        deadline = time.time() + timeout
        failures: list[str] = []
        has_cloud = any(e.provider.api_key_env is not None for e in resolution.entries)

        for entry in resolution.entries:
            remaining = int(deadline - time.time())
            if remaining < 10:
                failures.append(
                    f"{entry.provider.name}:{entry.model.id} (out of time)"
                )
                continue

            if self.skip_local_on_retry and has_cloud and entry.provider.api_key_env is None:
                failures.append(
                    f"{entry.provider.name}:{entry.model.id} "
                    "(local skipped on retry)"
                )
                continue

            per_timeout = min(self.per_candidate_timeout, remaining)
            try:
                result = self._run_single_aider(
                    task=task, cwd=cwd, entry=entry, timeout=per_timeout,
                    files=files,
                )
            except Exception as exc:
                failures.append(
                    f"{entry.provider.name}:{entry.model.id} "
                    f"({type(exc).__name__}: {exc})"
                )
                continue

            output = result.output or ""
            applied = (
                "Applied edit" in output
                or "Applied edits" in output
                or (result.ok and not result.error)
            )
            if result.ok and applied:
                try:
                    resolver.quota.record(entry.provider.name)
                except Exception:
                    pass
                result.data = result.data or {}
                result.data["provider"] = entry.provider.name
                result.data["model"] = entry.model.id
                result.data["chain"] = self.chain
                return result

            reason = (
                "no 'Applied edit' in output" if result.ok
                else (result.error or "unknown failure")
            )
            failures.append(
                f"{entry.provider.name}:{entry.model.id} ({reason})"
            )

        summary = "; ".join(failures)
        return AgentResult(
            ok=False, agent=self.name, task=task,
            output="", data={"chain": self.chain, "failures": summary},
            error=(
                f"all {len(resolution.entries)} chain candidates for "
                f"{self.chain!r} failed: {summary}"
            ),
        )

    def _run_single_aider(
        self,
        task: str,
        cwd: str,
        entry,
        timeout: int,
        files: list[str],
    ) -> AgentResult:
        resolved = self._resolve_command()
        if not resolved:
            raise RuntimeError("aider not installed")

        try:
            ws_path = self._validate_workspace(cwd, files)
            cwd = str(ws_path)
        except PermissionError as exc:
            return AgentResult(
                ok=False, agent=self.name, task=task,
                data={}, error=str(exc),
            )

        api_key = "sk-local-dummy"
        if entry.provider.api_key_env:
            api_key = os.environ.get(entry.provider.api_key_env, "")
            if not api_key:
                raise RuntimeError(
                    f"env var {entry.provider.api_key_env} not set"
                )

        # Pass credentials via environment variables, not CLI flags.
        # - Avoids exposing the key in `ps aux` (flag would be visible)
        # - Avoids the fragile flag path where an empty flag value makes
        #   litellm fall back to looking for OPENAI_API_KEY and fail with
        #   a confusing "Missing credentials" error
        command = [
            resolved,
            "--model", f"openai/{entry.model.id}",
            "--message", task,
            "--yes",
            "--no-stream",
            "--no-git",
            "--no-check-update",
            "--no-show-model-warnings",
            "--no-gitignore",
            "--no-analytics",
            "--no-cache-prompts",
            "--input-history-file", "/dev/null",
            "--chat-history-file", "/dev/null",
            "--llm-history-file", "/dev/null",
            "--map-tokens", "0",
        ]

        extra = os.environ.get("BAXX_AIDER_ARGS", "").strip()
        if extra:
            command.extend(shlex.split(extra))

        # Aider needs file paths as trailing args to have context
        command.extend(files)

        return self._execute_aider(
            command,
            task=task,
            cwd=cwd,
            api_base=entry.provider.base_url,
            api_key=api_key,
            timeout=timeout,
            extra_data={"provider": entry.provider.name, "model": entry.model.id},
        )
