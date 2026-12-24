from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from urllib.request import Request, urlopen

from core.config import BASE_DIR


class LlamaRouterAdapter:
    def __init__(
        self,
        llama_bin: str,
        models_dir: str,
        host: str = "127.0.0.1",
        port: int = 8080,
        threads: int = 6,
        context_size: int = 4096,
        models_max: int = 1,
        sleep_idle_seconds: int = 180,
        log_path: str = "logs/llama-router.log",
    ) -> None:
        self.llama_bin = llama_bin
        self.models_dir = models_dir
        self.host = host
        self.port = port
        self.threads = threads
        self.context_size = context_size
        self.models_max = models_max
        self.sleep_idle_seconds = sleep_idle_seconds
        self.log_path = Path(log_path)
        self.process: subprocess.Popen | None = None
        self.started_by_adapter = False

    @property
    def base_url(self) -> str:
        return (
            f"http://{self.host}:{self.port}"
        )

    def _health(self) -> bool:
        try:
            with urlopen(
                f"{self.base_url}/health",
                timeout=1.5,
            ) as response:
                return response.status == 200
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return False

    def start(self) -> None:
        if self._health():
            return

        if self.process is not None:
            if self.process.poll() is None:
                raise RuntimeError(
                    "llama.cpp router process exists "
                    "but is not ready"
                )

        self.log_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        env = os.environ.copy()

        bin_dir = str(Path(self.llama_bin).resolve().parent)
        wsl_lib = "/usr/lib/wsl/lib"

        current = env.get("LD_LIBRARY_PATH", "")
        ld_dirs = [bin_dir]
        if Path(wsl_lib).exists():
            ld_dirs.append(wsl_lib)
        if current:
            ld_dirs.append(current)
        env["LD_LIBRARY_PATH"] = ":".join(ld_dirs)

        command = [
            self.llama_bin,
            "--models-dir",
            self.models_dir,
            "--models-max",
            str(self.models_max),
            "--no-models-autoload",
            "--sleep-idle-seconds",
            str(self.sleep_idle_seconds),
            "-t",
            str(self.threads),
            "-c",
            str(self.context_size),
            "--fit",
            "on",
            "--gpu-layers",
            "auto",
            "--flash-attn",
            "on",
            "--host",
            self.host,
            "--port",
            str(self.port),
        ]

        log = self.log_path.open(
            "ab"
        )

        self.process = subprocess.Popen(
            command,
            cwd=str(BASE_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

        self.started_by_adapter = True

        deadline = (
            time.monotonic()
            + 30.0
        )

        while time.monotonic() < deadline:
            if self._health():
                return

            if self.process.poll() is not None:
                raise RuntimeError(
                    "llama.cpp router exited during startup. "
                    f"See {self.log_path}"
                )

            time.sleep(0.25)

        raise TimeoutError(
            "llama.cpp router did not become ready. "
            f"See {self.log_path}"
        )

    def stop(self) -> None:
        if not self.started_by_adapter:
            return

        if self.process is None:
            return

        pid = self.process.pid

        if self.process.poll() is not None:
            self.process = None
            return

        try:
            os.killpg(
                pid,
                signal.SIGTERM,
            )
            self.process.wait(
                timeout=10
            )
        except (
            ProcessLookupError,
            subprocess.TimeoutExpired,
        ):
            try:
                os.killpg(
                    pid,
                    signal.SIGKILL,
                )
            except ProcessLookupError:
                pass

            try:
                self.process.wait(
                    timeout=5
                )
            except subprocess.TimeoutExpired:
                pass

        self.process = None

    def is_ready(self) -> bool:
        return self._health()


class LlamaModelAdapter:
    def __init__(
        self,
        router: LlamaRouterAdapter,
        model_id: str,
    ) -> None:
        self.router = router
        self.model_id = model_id

    def _request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
    ) -> dict:

        body = None
        headers = {}

        if payload is not None:
            body = json.dumps(
                payload
            ).encode("utf-8")
            headers["Content-Type"] = (
                "application/json"
            )

        request = Request(
            self.router.base_url + path,
            data=body,
            headers=headers,
            method=method,
        )

        with urlopen(
            request,
            timeout=10,
        ) as response:
            return json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

    def _status(self) -> str:
        result = self._request(
            "GET",
            "/models",
        )

        for item in result.get(
            "data",
            [],
        ):
            if str(
                item.get("id")
            ) != self.model_id:
                continue

            status = item.get(
                "status"
            ) or {}

            return str(
                status.get(
                    "value",
                    "unloaded",
                )
            )

        raise RuntimeError(
            "Model was not found by llama.cpp router: "
            f"{self.model_id}"
        )

    def start(self) -> None:
        self.router.start()

        status = self._status()

        if status in {
            "loaded",
            "sleeping",
        }:
            return

        if status != "loading":
            self._request(
                "POST",
                "/models/load",
                {
                    "model": self.model_id,
                },
            )

        deadline = (
            time.monotonic()
            + 120.0
        )

        while time.monotonic() < deadline:

            status = self._status()

            if status in {
                "loaded",
                "sleeping",
            }:
                return

            time.sleep(0.5)

        raise TimeoutError(
            "Qwen model did not become ready "
            "through llama.cpp router."
        )

    def generate(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 256,
        temperature: float = 0.2,
    ) -> str:

        if not self.is_ready():
            raise RuntimeError(
                "Qwen resource is not loaded."
            )

        payload = {
            "model": self.model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self.router.base_url
            + "/v1/chat/completions",
            data=body,
            headers={
                "Content-Type":
                    "application/json",
            },
            method="POST",
        )

        with urlopen(
            request,
            timeout=180,
        ) as response:

            result = json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

        choices = result.get(
            "choices",
            [],
        )

        if not choices:
            raise RuntimeError(
                "Qwen returned no choices."
            )

        message = choices[0].get(
            "message",
            {},
        )

        content = message.get(
            "content"
        )

        if not content:
            raise RuntimeError(
                "Qwen returned an empty response."
            )

        return str(content).strip()

    def stop(self) -> None:
        if not self.router.is_ready():
            return

        try:
            status = self._status()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return

        if status not in {
            "loaded",
            "loading",
            "sleeping",
        }:
            return

        try:
            self._request(
                "POST",
                "/models/unload",
                {
                    "model": self.model_id,
                },
            )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return

    def is_ready(self) -> bool:
        if not self.router.is_ready():
            return False

        try:
            return (
                self._status()
                in {
                    "loaded",
                    "sleeping",
                }
            )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return False
