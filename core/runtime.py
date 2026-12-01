import os
from pathlib import Path
import shutil
import subprocess
import time
import urllib.request
from urllib.error import URLError

from core.config import (
    BASE_DIR,
    LLM_SERVER_URL,
    CONTEXT_SIZE,
)


class RuntimeErrorBaxx(Exception):
    """Raised when the local LLM runtime cannot be started or stopped."""


from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)
from core.compute.backends.llama_cpp import (
    server_arguments,
)

class LLMRuntime:

    def __init__(
        self,
        model_path=None,
        server_path=None,
        threads=6,
        context_size=None,
        startup_timeout=90,
        gpu_layers=None,
        flash_attention=True,
    ):
        if model_path is not None:
            self.model_path = Path(model_path)
        else:
            root_gguf = BASE_DIR / "model.gguf"
            if root_gguf.exists():
                self.model_path = root_gguf
            else:
                models_dir = BASE_DIR / "models"
                ggufs = sorted(models_dir.glob("*.gguf")) if models_dir.is_dir() else []
                self.model_path = ggufs[0] if ggufs else root_gguf

        if server_path is not None:
            self.server_path = str(server_path)
        else:
            self.server_path = shutil.which("llama-server")
            if not self.server_path:
                exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
                candidates = [
                    BASE_DIR / "models" / "bin" / exe_name,
                    BASE_DIR.parent / "llama.cpp" / "build" / "bin" / "llama-server",
                    BASE_DIR.parent / "llama.cpp" / "build-popos-cuda" / "bin" / "llama-server",
                    BASE_DIR.parent / "llama.cpp" / "build-popos" / "bin" / "llama-server",
                    Path.home() / "Project" / "llama.cpp" / "build" / "bin" / "llama-server",
                    Path.home() / "wsl" / "Kali-Dev-Backup" / "llama.cpp" / "build-popos" / "bin" / "llama-server",
                ]
                for cand in candidates:
                    try:
                        if cand.is_file() and os.access(cand, os.X_OK):
                            self.server_path = str(cand)
                            break
                    except OSError:
                        continue

        self.threads = threads
        self.gpu_layers = gpu_layers
        self.flash_attention = flash_attention
        self.compute = ComputeManager()

        self.context_size = (
            context_size
            if context_size is not None
            else CONTEXT_SIZE
        )

        self.startup_timeout = startup_timeout
        self.process = None

        self._host, self._port = self._parse_server_url(
            LLM_SERVER_URL
        )

    def _parse_server_url(self, url):
        from urllib.parse import urlparse

        parsed = urlparse(url)

        if parsed.scheme != "http":
            raise RuntimeErrorBaxx(
                "Only HTTP local LLM servers are supported."
            )

        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8080

        return host, port

    @property
    def health_url(self):
        return f"{LLM_SERVER_URL}/health"

    def is_healthy(self):
        try:
            with urllib.request.urlopen(
                self.health_url,
                timeout=0.5,
            ) as response:
                return response.status == 200

        except (
            URLError,
            TimeoutError,
            OSError,
        ):
            return False

    def start(self):

        if not self.server_path:
            raise RuntimeErrorBaxx(
                "llama-server was not found in PATH or project build folders."
            )

        if not Path(self.model_path).exists():
            raise RuntimeErrorBaxx(
                f"Model not found: {self.model_path}"
            )

        if self.process is not None:

            if self.process.poll() is None:
                return

            self.process = None

        # Do not silently attach to an unrelated
        # llama-server. Baxx should own its runtime.
        if self.is_healthy():
            raise RuntimeErrorBaxx(
                "Port 8080 already has a running llama-server. "
                "Stop it before starting Baxx."
            )

        compute_plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.LLM,
                preferred_accelerator="auto",
                allow_cpu_fallback=True,
            )
        )

        compute_args = server_arguments(
            compute_plan,
            explicit_gpu_layers=self.gpu_layers,
        )

        command = [
            self.server_path,
            "-m",
            str(self.model_path),
            "--alias",
            "baxx-local-qwen2.5-7b",
            "--jinja",
            "-t",
            str(self.threads),
            "-c",
            str(self.context_size),
            "-np",
            "1",
        ]

        command.extend(compute_args)

        if compute_plan.device_ids:
            command.extend([
                "--device",
                ",".join(compute_plan.device_ids),
            ])

        if self.flash_attention and compute_plan.accelerator.value != "cpu":
            command.extend([
                "--flash-attn",
                "on",
            ])

        command.extend([
            "--host",
            self._host,
            "--port",
            str(self._port),
        ])

        print("Compute plan:", compute_plan.summary())

        print("Starting local LLM runtime...")

        start_time = time.perf_counter()

        env = os.environ.copy()

        server_bin_dir = str(Path(self.server_path).resolve().parent)
        wsl_cuda_path = "/usr/lib/wsl/lib"

        current_ld = env.get("LD_LIBRARY_PATH", "")
        ld_dirs = [server_bin_dir]
        if os.path.isdir(wsl_cuda_path):
            ld_dirs.append(wsl_cuda_path)
        if current_ld:
            ld_dirs.append(current_ld)

        env["LD_LIBRARY_PATH"] = ":".join(ld_dirs)

        self.process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            env=env,
        )

        while time.perf_counter() - start_time < self.startup_timeout:

            if self.process.poll() is not None:
                self.process = None

                raise RuntimeErrorBaxx(
                    "llama-server exited before becoming ready."
                )

            if self.is_healthy():

                elapsed = time.perf_counter() - start_time

                print(
                    f"Local LLM ready in {elapsed:.2f}s"
                )

                return

            time.sleep(0.1)

        self.stop()

        raise RuntimeErrorBaxx(
            "Timed out waiting for llama-server."
        )

    def stop(self):

        if self.process is None:
            return

        print("Stopping local LLM runtime...")

        try:
            self.process.terminate()
            self.process.wait(timeout=5)

        except subprocess.TimeoutExpired:

            self.process.kill()
            self.process.wait()

        finally:
            self.process = None

    @property
    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def __enter__(self):
        self.start()
        return self

    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback,
    ):
        self.stop()
