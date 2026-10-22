from __future__ import annotations

import os
import signal
import subprocess
import time
from abc import ABC, abstractmethod


class ResourceAdapter(ABC):
    @abstractmethod
    def start(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def stop(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def is_ready(self) -> bool:
        raise NotImplementedError


class InMemoryAdapter(ResourceAdapter):
    def __init__(self) -> None:
        self.running = False

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def is_ready(self) -> bool:
        return self.running


class ProcessAdapter(ResourceAdapter):
    def __init__(
        self,
        command: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        health_command: list[str] | None = None,
        startup_timeout: float = 30.0,
        stop_timeout: float = 5.0,
    ) -> None:
        self.command = command
        self.cwd = cwd
        self.env = env
        self.health_command = health_command
        self.startup_timeout = startup_timeout
        self.stop_timeout = stop_timeout
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                return

        self.process = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            env=self.env,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.monotonic() + self.startup_timeout

        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(
                    "Resource process exited during startup."
                )

            if self.health_command is None:
                return

            health = subprocess.run(
                self.health_command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

            if health.returncode == 0:
                return

            time.sleep(0.25)

        raise TimeoutError(
            "Resource did not become ready before timeout."
        )

    def stop(self) -> None:
        if self.process is None:
            return

        if self.process.poll() is not None:
            self.process = None
            return

        try:
            os.killpg(
                self.process.pid,
                signal.SIGTERM,
            )
        except ProcessLookupError:
            self.process = None
            return

        try:
            self.process.wait(
                timeout=self.stop_timeout
            )
        except subprocess.TimeoutExpired:
            try:
                os.killpg(
                    self.process.pid,
                    signal.SIGKILL,
                )
            except ProcessLookupError:
                pass

            self.process.wait()

        self.process = None

    def is_ready(self) -> bool:
        if self.process is None:
            return False

        if self.process.poll() is not None:
            self.process = None
            return False

        if self.health_command is None:
            return True

        health = subprocess.run(
            self.health_command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

        return health.returncode == 0
