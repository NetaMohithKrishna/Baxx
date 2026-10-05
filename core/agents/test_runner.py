from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass


@dataclass(slots=True)
class TestResult:
    passed: bool
    command: str
    output: str
    returncode: int
    timed_out: bool = False


class TestRunner:
    def __init__(
        self,
        default_timeout: int = 60,
    ) -> None:
        self.default_timeout = default_timeout

    def run(
        self,
        command: str,
        cwd: str,
        timeout: int | None = None,
    ) -> TestResult:
        timeout = timeout or self.default_timeout

        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                shell=True,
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
