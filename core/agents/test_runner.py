from __future__ import annotations

import os
import shlex
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path

from core.integration.security import (
    build_safe_child_env,
    extra_ro_dirs_for_binary,
    wrap_sandbox_command,
)


@dataclass(slots=True)
class TestResult:
    __test__ = False
    passed: bool
    command: str
    output: str
    returncode: int
    timed_out: bool = False


class TestRunner:
    __test__ = False
    def __init__(
        self,
        default_timeout: int = 60,
    ) -> None:
        self.default_timeout = default_timeout

    def run(
        self,
        command: str | list[str],
        cwd: str,
        timeout: int | None = None,
        allow_shell: bool = False,
    ) -> TestResult:
        timeout = timeout or self.default_timeout

        # Reject shell=True by default. The coding-agent backends pass
        # command strings that may originate from model output; shlex
        # splitting prevents metacharacter injection. Callers needing
        # shell features (pipes, env expansion) must pass allow_shell=True.
        if isinstance(command, str) and not allow_shell:
            try:
                argv: str | list[str] = shlex.split(command)
            except ValueError as exc:
                return TestResult(
                    passed=False,
                    command=command,
                    output=f"Invalid command string: {exc}",
                    returncode=-1,
                )
        else:
            argv = command

        try:
            cmd_list = argv if isinstance(argv, list) else ["/bin/sh", "-c", argv]
            ro_dirs = extra_ro_dirs_for_binary(cmd_list[0]) if cmd_list else []
            launch_cmd, sandboxed = wrap_sandbox_command(
                cmd_list,
                env_var="BAXX_AGENT_SANDBOX",
                allow_network=False,
                extra_ro_dirs=ro_dirs,
                extra_rw_dirs=[Path(cwd)],
                cwd=cwd,
                error_cls=PermissionError,
            )
            extra_env = {"HOME": "/home/baxx"} if sandboxed else None
            popen_kwargs: dict = dict(
                cwd=cwd if not sandboxed else None,
                shell=allow_shell if not sandboxed else False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=build_safe_child_env(extra_env),
            )
            if os.name == "posix":
                popen_kwargs["start_new_session"] = True
            process = subprocess.Popen(launch_cmd if sandboxed else argv, **popen_kwargs)

            try:
                output, _ = process.communicate(
                    timeout=timeout
                )
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    if hasattr(os, "killpg") and os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()

                output, _ = process.communicate()

                return TestResult(
                    passed=False,
                    command=command,
                    output=output or "",
                    returncode=-1,
                    timed_out=True,
                )

            return TestResult(
                passed=process.returncode == 0,
                command=command,
                output=output or "",
                returncode=process.returncode,
            )

        except (OSError, PermissionError) as exc:
            return TestResult(
                passed=False,
                command=command,
                output=str(exc),
                returncode=-1,
            )
