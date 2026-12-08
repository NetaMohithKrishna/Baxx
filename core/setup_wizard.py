"""Zero-config hardware inspection, model recommendation, and engine setup."""
from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from core.compute.capabilities import CapabilityDetector
from core.compute.types import AcceleratorKind
from core.config import BASE_DIR
from core.installer.repo_installer import safe_extract_archive
from core.integration.security import safe_stream_download, validate_public_url

TRUSTED_MODEL_HOSTS = frozenset({"huggingface.co", "hf.co"})
TRUSTED_ENGINE_HOSTS = frozenset({"api.github.com", "github.com", "objects.githubusercontent.com"})

RECOMMENDED_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "qwen2.5-1.5b-instruct-q4_k_m",
        "name": "Qwen 2.5 1.5B (Fast & Light)",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "url": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "min_ram_gb": 4.0,
        "min_vram_gb": 2.0,
        "size_gb": 1.0,
        "description": "Tiny, instant responses (~1.0 GB). Works on nearly any laptop.",
    },
    {
        "id": "qwen2.5-3b-instruct-q4_k_m",
        "name": "Qwen 2.5 3B (Balanced Starter)",
        "filename": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
        "min_ram_gb": 6.0,
        "min_vram_gb": 3.0,
        "size_gb": 2.0,
        "description": "Good balance of speed and clarity (~2.0 GB). Great for 8 GB RAM systems.",
    },
    {
        "id": "qwen2.5-7b-instruct-q4_k_m",
        "name": "Qwen 2.5 7B (Smart Everyday)",
        "filename": "qwen2.5-7b-instruct-q4_k_m.gguf",
        "url": "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q4_k_m.gguf",
        "min_ram_gb": 12.0,
        "min_vram_gb": 6.0,
        "size_gb": 4.7,
        "description": "Strong reasoning & tool calling (~4.7 GB). Best with 12 GB+ RAM or 6 GB+ GPU.",
    },
    {
        "id": "qwen2.5-14b-instruct-q4_k_m",
        "name": "Qwen 2.5 14B (Pro Powerhouse)",
        "filename": "qwen2.5-14b-instruct-q4_k_m.gguf",
        "url": "https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GGUF/resolve/main/qwen2.5-14b-instruct-q4_k_m.gguf",
        "min_ram_gb": 24.0,
        "min_vram_gb": 12.0,
        "size_gb": 9.0,
        "description": "High-accuracy local assistant (~9.0 GB). Recommended for 24 GB+ RAM or 12 GB+ GPU.",
    },
)


def _detect_system_ram_gb() -> float:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 * 1024), 1)
        except (OSError, ValueError, IndexError):
            pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return round((pages * page_size) / (1024 ** 3), 1)
    except (ValueError, OSError, AttributeError):
        pass
    return 8.0


def get_hardware_profile() -> dict[str, Any]:
    """Return RAM, CPU, and GPU details suitable for non-technical display."""
    ram_gb = _detect_system_ram_gb()
    snap = CapabilityDetector().detect()
    cpu_name = platform.processor() or platform.machine() or "CPU"
    gpu_name = None
    vram_gb = 0.0
    accelerators: list[str] = []

    for dev in snap.devices:
        if dev.accelerator == AcceleratorKind.CPU:
            cpu_name = dev.name or cpu_name
        elif dev.available:
            accelerators.append(dev.accelerator.value)
            mem_gb = round((dev.total_memory_mib or 0) / 1024.0, 1)
            if mem_gb >= vram_gb:
                vram_gb = mem_gb
                gpu_name = dev.name

    return {
        "os": platform.system(),
        "arch": platform.machine(),
        "cpu_name": cpu_name,
        "ram_gb": ram_gb,
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "accelerators": sorted(set(accelerators)),
    }


def recommend_model(hardware: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pick the largest model tier that comfortably fits the user's RAM/VRAM."""
    hw = hardware or get_hardware_profile()
    ram_gb = float(hw.get("ram_gb") or 8.0)
    vram_gb = float(hw.get("vram_gb") or 0.0)

    chosen = RECOMMENDED_MODELS[0]
    for m in RECOMMENDED_MODELS:
        fits_ram = ram_gb >= m["min_ram_gb"]
        fits_vram = vram_gb > 0 and vram_gb >= m["min_vram_gb"]
        # Require adequate system RAM either way (model loading still buffers in RAM).
        if fits_ram and (vram_gb == 0 or fits_vram or ram_gb >= m["min_ram_gb"] + 2.0):
            chosen = m

    reason = (
        f"Matched to your {ram_gb:.0f} GB RAM"
        + (f" and {vram_gb:.1f} GB GPU ({hw.get('gpu_name')})" if vram_gb > 0 else " (CPU mode)")
    )
    return {**chosen, "reason": reason}


def _find_llama_server(runtime=None) -> str | None:
    if runtime is not None and getattr(runtime, "server_path", None):
        p = Path(str(runtime.server_path))
        if p.is_file():
            return str(p)
    found = shutil.which("llama-server")
    if found:
        return found
    exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
    candidates = [
        BASE_DIR / "models" / "bin" / exe_name,
        BASE_DIR.parent / "llama.cpp" / "build" / "bin" / "llama-server",
        BASE_DIR.parent / "llama.cpp" / "build-popos-cuda" / "bin" / "llama-server",
        BASE_DIR.parent / "llama.cpp" / "build-popos" / "bin" / "llama-server",
    ]
    for c in candidates:
        try:
            if c.is_file() and os.access(c, os.X_OK):
                return str(c)
        except OSError:
            continue
    return None


def cloud_fallback_status() -> dict[str, Any]:
    """Inspect active privacy level and configured cloud API providers for coding fallback."""
    from core.providers import ProviderRegistry
    from core.providers.chains import PRIVACY_LEVELS

    raw = os.environ.get("BAXX_PRIVACY_LEVEL", "local_only").strip().lower()
    level = raw if raw in PRIVACY_LEVELS else "local_only"
    configured: list[str] = []
    reg = ProviderRegistry()
    for p in sorted(reg.list(), key=lambda x: x.name):
        if p.enabled and p.api_key_env and os.environ.get(p.api_key_env, "").strip():
            configured.append(p.name)
    return {
        "privacy_level": level,
        "valid_privacy_levels": list(PRIVACY_LEVELS),
        "cloud_providers_configured": configured,
        "cloud_fallback_enabled": (level != "local_only") and bool(configured),
    }


def set_privacy_level(level: str) -> dict[str, Any]:
    """Validate and update `BAXX_PRIVACY_LEVEL` at runtime."""
    from core.providers.chains import PRIVACY_LEVELS

    clean = (level or "").strip().lower()
    if clean not in PRIVACY_LEVELS:
        raise ValueError(
            f"Invalid privacy_level {level!r}; expected one of {', '.join(PRIVACY_LEVELS)}"
        )
    os.environ["BAXX_PRIVACY_LEVEL"] = clean
    return {"ok": True, **cloud_fallback_status()}


def setup_status(models_dir: Path | None = None, runtime=None) -> dict[str, Any]:
    """Summarize whether Baxx has an AI engine, a downloaded model, and hardware fit."""
    mdir = models_dir or (BASE_DIR / "models")
    ggufs = sorted(mdir.glob("*.gguf")) if mdir.is_dir() else []
    model_files = [
        {"name": p.name, "path": str(p), "size_mb": round(p.stat().st_size / (1024 * 1024), 1)}
        for p in ggufs
        if p.is_file()
    ]
    server_path = _find_llama_server(runtime=runtime)
    hw = get_hardware_profile()
    rec = recommend_model(hw)
    ready = bool(server_path and model_files)

    if ready:
        summary = f"Ready — Engine found and {len(model_files)} local model(s) installed."
    elif not server_path and not model_files:
        summary = "Needs first-time setup — install the local AI engine (llama-server) and a model."
    elif not server_path:
        summary = "Model found, but llama-server engine is missing."
    else:
        summary = "Engine ready, but no local .gguf AI model is downloaded yet."

    return {
        "ready": ready,
        "summary": summary,
        "engine_installed": bool(server_path),
        "engine_path": server_path,
        "models_installed": model_files,
        "hardware": hw,
        "recommended_model": rec,
        "available_models": list(RECOMMENDED_MODELS),
        **cloud_fallback_status(),
    }


def download_recommended_model(
    model_id: str | None = None,
    *,
    dest_dir: Path | None = None,
    timeout: float = 300.0,
    max_bytes: int = 16 * 1024 * 1024 * 1024,
    progress_cb: Callable[[int, int | None], None] | None = None,
) -> dict[str, Any]:
    """Download the recommended (or selected) GGUF model into `models/` safely."""
    choice = None
    if model_id:
        for item in RECOMMENDED_MODELS:
            if item["id"] == model_id:
                choice = dict(item)
                break
        if choice is None:
            raise ValueError(f"Unknown recommended model id: {model_id!r}")
    else:
        choice = recommend_model()

    url = choice["url"]
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in TRUSTED_MODEL_HOSTS:
        raise PermissionError(f"Untrusted model host: {host!r}")
    validate_public_url(url)

    target_dir = (dest_dir or (BASE_DIR / "models")).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (target_dir / choice["filename"]).resolve()
    if dest_path.parent != target_dir:
        raise PermissionError("Invalid model destination filename.")
    if dest_path.is_file() and dest_path.stat().st_size > 1024:
        return {
            "ok": True,
            "already_installed": True,
            "path": str(dest_path),
            "bytes": dest_path.stat().st_size,
            "model": choice,
        }

    safe_stream_download(
        url,
        dest_path,
        max_bytes=max_bytes,
        timeout=timeout,
        allowed_hosts=None,  # Initial host verified above; redirects go via validate_public_url
        progress_cb=progress_cb,
    )

    return {
        "ok": True,
        "already_installed": False,
        "path": str(dest_path),
        "bytes": int(dest_path.stat().st_size),
        "model": choice,
    }


def _select_llama_release_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    is_arm = "arm" in machine or "aarch64" in machine

    scored: list[tuple[int, dict[str, Any]]] = []
    for asset in assets:
        name = str(asset.get("name") or "").lower()
        if not name.startswith("llama-") or not (
            name.endswith(".tar.gz") or name.endswith(".tgz") or name.endswith(".zip")
        ):
            continue
        score = 0
        if sys_name == "linux":
            if "ubuntu" in name or "linux" in name:
                score += 10
            if not is_arm and "x64" in name:
                score += 5
            if is_arm and ("arm64" in name or "aarch64" in name):
                score += 5
            if "bin" in name:
                score += 2
            if "cpu" in name or "vulkan" not in name:
                score += 1
        elif sys_name == "darwin":
            if "macos" in name:
                score += 10
            if is_arm and "arm64" in name:
                score += 5
            elif not is_arm and "x64" in name:
                score += 5
        elif sys_name == "windows":
            if "win" in name:
                score += 10
            if "cpu" in name and "x64" in name:
                score += 5
        if score >= 10:
            scored.append((score, asset))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def download_llama_server(
    *,
    dest_dir: Path | None = None,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Download the latest prebuilt llama-server binary from ggml-org/llama.cpp."""
    existing = _find_llama_server()
    if existing:
        return {"ok": True, "already_installed": True, "path": existing}

    api_url = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
    validate_public_url(api_url, allowed_hosts=TRUSTED_ENGINE_HOSTS)
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Baxx-Setup/4.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20.0) as resp:
        release = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))

    asset = _select_llama_release_asset(release.get("assets") or [])
    if not asset:
        raise RuntimeError(
            f"No prebuilt llama.cpp release archive matched OS {platform.system()} / {platform.machine()}."
        )

    asset_url = str(asset["browser_download_url"])
    asset_name = str(asset["name"])
    validate_public_url(asset_url, allowed_hosts={"github.com", "objects.githubusercontent.com"})

    bin_dir = (dest_dir or (BASE_DIR / "models" / "bin")).resolve()
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"

    with tempfile.TemporaryDirectory(prefix="baxx_engine_") as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / asset_name
        safe_stream_download(
            asset_url,
            archive_path,
            max_bytes=512 * 1024 * 1024,
            timeout=timeout,
            allowed_hosts=None,
        )
        extract_dir = tmp_path / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        safe_extract_archive(archive_path, extract_dir)

        server_src = None
        for cand in extract_dir.rglob(exe_name):
            if cand.is_file():
                server_src = cand
                break
        if server_src is None:
            raise RuntimeError("Downloaded archive did not contain llama-server.")

        # Copy llama-server and companion shared libraries in the same directory
        parent = server_src.parent
        for item in parent.iterdir():
            if not item.is_file():
                continue
            lname = item.name.lower()
            if (
                item.name == exe_name
                or ".so" in lname
                or lname.endswith(".dylib")
                or lname.endswith(".dll")
            ):
                dst = bin_dir / item.name
                shutil.copy2(item, dst)
                if item.name == exe_name:
                    dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    installed = bin_dir / exe_name
    return {
        "ok": True,
        "already_installed": False,
        "path": str(installed),
        "release_tag": str(release.get("tag_name") or ""),
    }
