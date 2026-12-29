from core.output import emit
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
        slots=1,
        kv_cache_quant=True,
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

        self._primary_model_path = self.model_path
        self._model_alias = "baxx-local-qwen2.5-7b"
        self.mmproj_path: Path | None = None
        self.slots = max(1, int(os.environ.get("BAXX_LLM_SLOTS", str(slots or 1))))
        self.kv_cache_quant = bool(kv_cache_quant)
        env_lora = os.environ.get("BAXX_LORA_PATH", "").strip()
        self.lora_paths: list[Path] = [Path(p.strip()) for p in env_lora.split(",") if p.strip()] if env_lora else []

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
        self._last_compute_plan = None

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

    def apply_resource_mode(self, mode: str, *, restart: bool = False) -> dict:
        """Persist and apply a resource priority profile ('low' | 'mid' | 'high')."""
        from core.compute.resource_mode import get_resource_profile, save_resource_mode

        saved = save_resource_mode(mode)
        snap = self.compute.refresh()
        has_gpu = any(
            getattr(d, "available", False) and getattr(d.accelerator, "value", "cpu") != "cpu"
            for d in getattr(snap, "devices", ())
        )
        prof = get_resource_profile(saved, has_gpu=has_gpu)
        self.threads = prof["threads"]
        self.context_size = prof["context_size"]
        self.slots = prof["slots"]
        self._last_resource_profile = prof

        was_running = self.process is not None and self.process.poll() is None
        restarted = False
        if restart and was_running:
            self.stop()
            self.start()
            restarted = True
        return {"ok": True, "profile": prof, "restarted": restarted}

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

        compute_snapshot = getattr(self.compute, "capabilities", None)
        has_gpu = any(
            getattr(d, "available", False) and getattr(d.accelerator, "value", "cpu") != "cpu"
            for d in getattr(compute_snapshot, "devices", ())
        )
        from core.compute.resource_mode import get_resource_profile, is_resource_mode_configured, resolve_resource_mode

        active_mode = resolve_resource_mode()
        res_profile = get_resource_profile(active_mode, has_gpu=has_gpu)
        env_accel = os.environ.get("BAXX_ACCELERATOR", "").strip().lower()
        pref_accel = env_accel or res_profile["accelerator"]

        compute_plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.LLM,
                preferred_accelerator=pref_accel,
                allow_cpu_fallback=True,
            )
        )
        self._last_compute_plan = compute_plan
        self._last_resource_profile = res_profile

        use_profile_sizing = is_resource_mode_configured() and not self.is_using_worker_model()
        eff_threads = res_profile["threads"] if use_profile_sizing else self.threads
        eff_ctx = res_profile["context_size"] if use_profile_sizing else self.context_size
        eff_slots = max(1, int(getattr(self, "slots", 1))) if not use_profile_sizing else res_profile["slots"]
        nice_level = int(res_profile.get("nice_level", 0) or 0) if use_profile_sizing else 0

        compute_args = server_arguments(
            compute_plan,
            explicit_gpu_layers=self.gpu_layers,
        )

        command = [
            self.server_path,
            "-m",
            str(self.model_path),
            "--alias",
            self._model_alias,
            "--jinja",
            "-t",
            str(eff_threads),
            "-c",
            str(eff_ctx),
            "-np",
            str(eff_slots),
        ]

        command.extend(compute_args)

        if self.mmproj_path is not None and Path(self.mmproj_path).is_file():
            command.extend(["-mm", str(Path(self.mmproj_path))])

        if not self.is_using_worker_model():
            valid_loras = [str(Path(p)) for p in (self.lora_paths or []) if Path(p).is_file()]
            if valid_loras:
                command.extend(["--lora", ",".join(valid_loras)])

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
            if getattr(self, "kv_cache_quant", True):
                command.extend([
                    "--cache-type-k",
                    "q8_0",
                    "--cache-type-v",
                    "q8_0",
                ])

        command.extend([
            "--host",
            self._host,
            "--port",
            str(self._port),
        ])
        _cache_reuse = int(os.environ.get("BAXX_CACHE_REUSE", "512") or "0")
        if _cache_reuse > 0:
            command.extend([
                "--cache-reuse",
                str(_cache_reuse),
            ])
        _draft_env = os.environ.get("BAXX_DRAFT_MODEL", "").strip()
        if _draft_env and _draft_env.lower() not in ("0", "off", "false", "none"):
            _draft_path = (
                (BASE_DIR / "models" / "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf")
                if _draft_env.lower() in ("1", "true", "on", "auto")
                else Path(_draft_env)
            )
            if _draft_path.is_file():
                command.extend([
                    "--model-draft",
                    str(_draft_path),
                ])
                _draft_n_max = int(os.environ.get("BAXX_DRAFT_N_MAX", "8") or "0")
                if _draft_n_max > 0:
                    command.extend([
                        "--spec-draft-n-max",
                        str(_draft_n_max),
                    ])

        emit("Compute plan:", compute_plan.summary())

        if not getattr(self, "_atexit_registered", False):
            import atexit
            atexit.register(self.stop)
            self._atexit_registered = True

        emit("Starting local LLM runtime...")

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

        log_path = BASE_DIR / "logs" / "llama-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = None
        try:
            log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
        except OSError:
            log_fh = None

        preexec = None
        if nice_level > 0 and os.name == "posix" and hasattr(os, "nice"):
            def _lower_priority(_n=nice_level):
                try:
                    os.nice(_n)
                except OSError:
                    pass
            preexec = _lower_priority

        try:
            self.process = subprocess.Popen(
                command,
                stdout=log_fh if log_fh is not None else subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                env=env,
                preexec_fn=preexec,
            )
        finally:
            if log_fh is not None:
                try:
                    log_fh.close()
                except OSError:
                    pass

        def _log_tail() -> str:
            try:
                lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                tail = " | ".join(ln.strip() for ln in lines[-4:] if ln.strip())
                return f" ({tail[:320]})" if tail else ""
            except OSError:
                return ""

        while time.perf_counter() - start_time < self.startup_timeout:

            if self.process.poll() is not None:
                rc = self.process.returncode
                self.process = None

                raise RuntimeErrorBaxx(
                    f"llama-server exited before becoming ready (rc={rc}){_log_tail()}"
                )

            if self.is_healthy():

                elapsed = time.perf_counter() - start_time

                emit(
                    f"Local LLM ready in {elapsed:.2f}s"
                )

                return

            time.sleep(0.1)

        self.stop()

        raise RuntimeErrorBaxx(
            f"Timed out waiting for llama-server.{_log_tail()}"
        )

    def stop(self):

        if self.process is None:
            return

        emit("Stopping local LLM runtime...")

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

    @staticmethod
    def find_worker_instruct_model(models_dir: Path | None = None) -> Path | None:
        """Locate the fast lightweight Qwen2.5-1.5B-Instruct GGUF for parallel coding workers."""
        mdir = models_dir or (BASE_DIR / "models")
        if not mdir.is_dir():
            return None
        preferred = mdir / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"
        if preferred.is_file():
            return preferred
        for p in sorted(mdir.glob("*.gguf")):
            low = p.name.lower()
            if "1.5b" in low and "instruct" in low:
                return p
        return None

    def find_coder_model(self) -> Path | None:
        """Locate the local Coder-7B GGUF for on-demand coding_agent swaps."""
        env_coder = os.environ.get("BAXX_CODER_MODEL", "").strip()
        if env_coder:
            p = Path(env_coder)
            return p if p.is_file() else None
        mdir = BASE_DIR / "models"
        preferred = mdir / "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf"
        if preferred.is_file():
            return preferred
        if mdir.is_dir():
            for p in sorted(mdir.glob("*.gguf")):
                if "coder" in p.name.lower() and "7b" in p.name.lower():
                    return p
        return None

    def is_using_worker_model(self) -> bool:
        try:
            return Path(self.model_path).resolve() != Path(self._primary_model_path).resolve()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return str(self.model_path) != str(self._primary_model_path)

    def switch_model(
        self,
        model_path: str | Path,
        *,
        slots: int = 1,
        alias: str | None = None,
        mmproj_path: str | Path | None = None,
    ) -> bool:
        """Swap the Baxx-managed llama-server to another local GGUF cleanly."""
        target = Path(model_path)
        if not target.is_file():
            return False
        want_mmproj = Path(mmproj_path) if (mmproj_path and Path(mmproj_path).is_file()) else None
        want_slots = max(1, int(slots))
        want_alias = alias or target.stem
        try:
            same_model = Path(self.model_path).resolve() == target.resolve()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            same_model = str(self.model_path) == str(target)
        same_mmproj = (
            (self.mmproj_path is None and want_mmproj is None)
            or (
                self.mmproj_path is not None
                and want_mmproj is not None
                and Path(self.mmproj_path).resolve() == want_mmproj.resolve()
            )
        )

        if same_model and same_mmproj and int(self.slots) == want_slots and self._model_alias == want_alias:
            if self.is_running or self.is_healthy():
                return True

        # Do not disrupt an unrelated external server we didn't spawn.
        if not self.is_running and self.is_healthy():
            return False

        if self.is_running:
            self.stop()
        self.model_path = target
        self.mmproj_path = want_mmproj
        self.slots = want_slots
        self._model_alias = want_alias
        self.start()
        return True

    def switch_to_vision_model(self, *, slots: int = 1) -> bool:
        """Swap temporarily to a local Vision-Language GGUF + `--mmproj` projector."""
        from core.media.vision import find_mmproj_file, find_vision_model

        vmodel = find_vision_model()
        mmproj = find_mmproj_file()
        if vmodel is None or mmproj is None:
            return False
        return self.switch_model(
            vmodel,
            slots=max(1, int(slots)),
            alias="baxx-local-vision",
            mmproj_path=mmproj,
        )

    def switch_to_worker_instruct(self, *, slots: int = 3) -> bool:
        """Swap temporarily to Qwen2.5-1.5B-Instruct with multi-slot batching for parallel coding."""
        if os.environ.get("BAXX_CODING_WORKER_1_5B", "1").strip().lower() in ("0", "false", "off", "no"):
            return False
        worker = self.find_worker_instruct_model()
        if worker is None:
            return False
        return self.switch_model(worker, slots=slots, alias="baxx-local-qwen2.5-1.5b-worker")

    def switch_to_browser_worker(self, *, slots: int = 1) -> bool:
        """Swap to lightweight Qwen2.5-1.5B-Instruct (single-slot low-VRAM) for multi-step browser navigation."""
        if os.environ.get("BAXX_BROWSER_WORKER_1_5B", "1").strip().lower() in ("0", "false", "off", "no"):
            return False
        worker = self.find_worker_instruct_model()
        if worker is None:
            return False
        return self.switch_model(worker, slots=max(1, int(slots)), alias="baxx-local-qwen2.5-1.5b-browser")

    def set_lora_adapters(self, adapters: list[str | Path] | None, *, restart_if_running: bool = True) -> list[str]:
        """Configure GGUF LoRA adapters for llama-server --lora (restarts managed server if active)."""
        valid = [Path(p) for p in (adapters or []) if str(p).strip() and Path(p).is_file()]
        self.lora_paths = valid
        if restart_if_running and self.process is not None and self.process.poll() is None and not self.is_using_worker_model():
            self.stop()
            self.start()
        return [str(p) for p in valid]

    def restore_primary_model(self, *, slots: int = 1) -> bool:
        """Restore the default 7B model for general chat, intent capture, planning, and debugging."""
        return self.switch_model(self._primary_model_path, slots=slots, alias="baxx-local-qwen2.5-7b", mmproj_path=None)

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
