"""Opt-in, SHA-256 hash-pinned local plugins loader for Baxx.

Security invariants:
  - Disabled by default (`allow_local_plugins=False`; override via
    `BAXX_ALLOW_LOCAL_PLUGINS=1` or explicit caller argument).
  - Never executes any `.py` file unless it is listed in `manifest.json` with a
    matching lowercase SHA-256 hex digest (constant-time `hmac.compare_digest`).
  - Rejects symlinks and path traversal outside `plugins_dir`.
  - Records every inspect/load result cleanly for `scripts/doctor.py`.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.paths import DATA_DIR

logger = logging.getLogger(__name__)

DEFAULT_PLUGINS_DIR: Path = DATA_DIR / "plugins"
MANIFEST_FILENAME = "manifest.json"


@dataclass(frozen=True)
class PluginStatus:
    filename: str
    status: str  # "verified" | "hash_mismatch" | "unpinned" | "symlink_blocked" | "loaded" | "error"
    expected_sha256: str = ""
    actual_sha256: str = ""
    detail: str = ""


def plugins_enabled(*, allow_local_plugins: bool | None = None) -> bool:
    if allow_local_plugins is not None:
        return bool(allow_local_plugins)
    return os.environ.get("BAXX_ALLOW_LOCAL_PLUGINS", "").strip().lower() in ("1", "true", "yes")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _load_manifest(plugins_dir: Path) -> dict[str, str]:
    manifest_path = plugins_dir / MANIFEST_FILENAME
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return {}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read plugins manifest %s: %s", manifest_path, exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, str):
            out[k.strip()] = v.strip().lower()
    return out


def inspect_plugins(plugins_dir: Path | None = None) -> list[PluginStatus]:
    """Read-only inspection of local plugins and their manifest SHA-256 status."""
    target_dir = plugins_dir or DEFAULT_PLUGINS_DIR
    if not target_dir.is_dir():
        return []
    manifest = _load_manifest(target_dir)
    root_resolved = target_dir.resolve()
    statuses: list[PluginStatus] = []

    for entry in sorted(target_dir.glob("*.py")):
        name = entry.name
        if entry.is_symlink():
            statuses.append(PluginStatus(name, "symlink_blocked", detail="symlinks disallowed"))
            continue
        try:
            entry.resolve().relative_to(root_resolved)
        except ValueError:
            statuses.append(PluginStatus(name, "symlink_blocked", detail="outside plugins dir"))
            continue

        expected = manifest.get(name, "")
        actual = _sha256_file(entry)
        if not expected:
            statuses.append(PluginStatus(name, "unpinned", actual_sha256=actual, detail="missing from manifest.json"))
        elif not hmac.compare_digest(actual, expected):
            statuses.append(
                PluginStatus(
                    name,
                    "hash_mismatch",
                    expected_sha256=expected,
                    actual_sha256=actual,
                    detail="SHA-256 mismatch with manifest.json",
                )
            )
        else:
            statuses.append(PluginStatus(name, "verified", expected_sha256=expected, actual_sha256=actual))
    return statuses


def load_verified_plugins(
    plugins_dir: Path | None = None,
    *,
    allow_local_plugins: bool | None = None,
    registry: Any = None,
) -> tuple[list[str], list[PluginStatus]]:
    """Import only SHA-256 verified plugins when explicitly opted in.

    Returns `(loaded_filenames, statuses)`.
    """
    if not plugins_enabled(allow_local_plugins=allow_local_plugins):
        return [], inspect_plugins(plugins_dir)

    target_dir = plugins_dir or DEFAULT_PLUGINS_DIR
    statuses = inspect_plugins(target_dir)
    loaded: list[str] = []
    updated: list[PluginStatus] = []

    for st in statuses:
        if st.status != "verified":
            updated.append(st)
            continue
        mod_path = target_dir / st.filename
        mod_name = f"baxx_plugin_{mod_path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(mod_path))
            if spec is None or spec.loader is None:
                updated.append(PluginStatus(st.filename, "error", st.expected_sha256, st.actual_sha256, "no import spec"))
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if registry is not None and callable(getattr(module, "register", None)):
                module.register(registry)
            loaded.append(st.filename)
            updated.append(PluginStatus(st.filename, "loaded", st.expected_sha256, st.actual_sha256))
        except Exception as exc:
            logger.warning("Plugin %s failed to load: %s", st.filename, exc)
            updated.append(
                PluginStatus(
                    st.filename,
                    "error",
                    st.expected_sha256,
                    st.actual_sha256,
                    f"{type(exc).__name__}: {exc}",
                )
            )
    return loaded, updated
