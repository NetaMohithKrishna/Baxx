"""User-selectable resource priority profiles (low / mid / high) for Baxx."""

from __future__ import annotations
from core.output import emit

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

from core.config import BASE_DIR

RESOURCE_MODES = ("low", "mid", "high")
DEFAULT_MODE = "mid"


def _mode_file_path() -> Path:
    override = os.environ.get("BAXX_RESOURCE_MODE_FILE", "").strip()
    if override:
        return Path(override)
    return BASE_DIR / "data" / "resource_mode.json"


def _normalize_mode(value: str | None) -> str | None:
    raw = str(value or "").strip().lower()
    aliases = {
        "1": "low",
        "low": "low",
        "bg": "low",
        "background": "low",
        "gaming": "low",
        "eco": "low",
        "2": "mid",
        "mid": "mid",
        "medium": "mid",
        "balanced": "mid",
        "normal": "mid",
        "default": "mid",
        "3": "high",
        "high": "high",
        "max": "high",
        "fast": "high",
        "performance": "high",
    }
    return aliases.get(raw)


def load_saved_resource_mode() -> str | None:
    path = _mode_file_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        return _normalize_mode(data.get("mode"))
    return None


def save_resource_mode(mode: str) -> str:
    clean = _normalize_mode(mode)
    if clean not in RESOURCE_MODES:
        raise ValueError(f"Invalid resource mode {mode!r}; choose from {', '.join(RESOURCE_MODES)}.")
    path = _mode_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"mode": clean}, indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)
    os.environ["BAXX_RESOURCE_MODE"] = clean
    return clean


def resolve_resource_mode() -> str:
    """Resolve active mode: explicit BAXX_RESOURCE_MODE > saved preference > 'mid'."""
    env_mode = _normalize_mode(os.environ.get("BAXX_RESOURCE_MODE"))
    if env_mode:
        return env_mode
    saved = load_saved_resource_mode()
    if saved:
        return saved
    if os.environ.get("BAXX_LOW_RESOURCE", "").strip().lower() in ("1", "true", "yes", "on"):
        return "low"
    return DEFAULT_MODE


def is_resource_mode_configured() -> bool:
    return bool(_normalize_mode(os.environ.get("BAXX_RESOURCE_MODE")) or load_saved_resource_mode())


def get_resource_profile(mode: str | None = None, *, has_gpu: bool = False) -> dict[str, Any]:
    """Return concrete compute parameters scaled to the host CPU count and requested priority mode."""
    active = _normalize_mode(mode) or resolve_resource_mode()
    cpus = max(1, os.cpu_count() or 4)
    if active == "low":
        return {
            "mode": "low",
            "label": "Low (Background / Gaming)",
            "accelerator": "cpu",
            "threads": max(1, min(3, cpus // 4 or 1)),
            "context_size": 2048,
            "slots": 1,
            "nice_level": 15,
            "browser_headless": True,
            "rag_device": "cpu",
            "use_worker_1_5b": True,
        }
    if active == "high":
        return {
            "mode": "high",
            "label": "High (Full Speed)",
            "accelerator": "auto",
            "threads": max(4, min(12, cpus - 1 if cpus > 4 else cpus)),
            "context_size": 8192,
            "slots": 1,
            "nice_level": 0,
            "browser_headless": False,
            "rag_device": "cuda" if has_gpu else "cpu",
            "use_worker_1_5b": False,
        }
    return {
        "mode": "mid",
        "label": "Mid (Balanced)",
        "accelerator": "auto",
        "threads": max(2, min(6, cpus // 2 or 2)),
        "context_size": 4096,
        "slots": 1,
        "nice_level": 5,
        "browser_headless": None,
        "rag_device": "cpu",
        "use_worker_1_5b": False,
    }


def prompt_resource_mode_cli(input_fn: Callable[[str], str] | None = None) -> str:
    """Prompt interactively once when no resource priority is set yet; defaults cleanly to 'mid'."""
    if is_resource_mode_configured():
        return resolve_resource_mode()
    if input_fn is None and not sys.stdin.isatty():
        return resolve_resource_mode()
    reader = input_fn or input
    emit("Resource priority (change anytime with `/priority low|mid|high`):")
    emit("  [1] Low  — background/gaming (CPU-only, fewer threads, nice=15, 2048 ctx, headless browser)")
    emit("  [2] Mid  — balanced default (GPU-first, moderate threads, nice=5, 4096 ctx)")
    emit("  [3] High — full speed (GPU-first, max threads, nice=0, 8192 ctx, GPU embeddings)")
    try:
        raw = str(reader("Choose priority [1-3] (default 2): ") or "").strip()
    except (EOFError, KeyboardInterrupt):
        emit()
        return DEFAULT_MODE
    chosen = _normalize_mode(raw) or DEFAULT_MODE
    save_resource_mode(chosen)
    prof = get_resource_profile(chosen)
    emit(f"Saved resource priority: {prof['label']} (threads={prof['threads']}, ctx={prof['context_size']}, nice={prof['nice_level']})\n")
    return chosen
