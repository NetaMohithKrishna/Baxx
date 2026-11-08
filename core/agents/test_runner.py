from __future__ import annotations

import os
import shlex
import signal
import subprocess
from dataclasses import dataclass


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
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                shell=allow_shell,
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

        except OSError as exc:
            return TestResult(
                passed=False,
                command=command,
                output=str(exc),
                returncode=-1,
            )
