"""Optional lightweight Obscura headless browser adapter with fail-closed SSRF guard.

Supports Obscura (https://github.com/h4ckf0r0day/obscura) — a ~34 MB Rust + V8
headless browser with CDP/CLI support — without weakening Baxx's URL validation.
Every target URL MUST pass `validate_public_url()` before any subprocess runs.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from core.integration.security import validate_public_url

logger = logging.getLogger(__name__)


def _resolve_obscura_bin() -> str | None:
    env_bin = os.environ.get("BAXX_OBSCURA_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    venv_bin = Path(sys.executable).with_name("obscura")
    if venv_bin.is_file() and os.access(venv_bin, os.X_OK):
        return str(venv_bin)
    return shutil.which("obscura")


def obscura_status() -> dict[str, Any]:
    """Return installation and optional CDP endpoint status for Obscura."""
    binary = _resolve_obscura_bin()
    cdp_url = os.environ.get("BAXX_OBSCURA_CDP_URL", "").strip()
    return {
        "installed": bool(binary),
        "binary_path": binary or "",
        "cdp_url": cdp_url,
    }


def fetch_with_obscura(url: str, *, timeout: float = 20.0) -> dict[str, Any]:
    """Render a public URL via the local `obscura` binary and return extracted text.

    Always fails closed on SSRF-unsafe URLs (loopback, link-local, metadata,
    private RFC1918, obfuscated hex/decimal IPs) before launching Obscura.
    """
    raw_url = (url or "").strip()
    try:
        safe_url = str(validate_public_url(raw_url))
    except (PermissionError, ValueError) as exc:
        return {
            "ok": False,
            "url": raw_url,
            "text": "",
            "engine": "obscura",
            "error": f"SSRF blocked: {exc}",
        }
    raw_url = safe_url

    binary = _resolve_obscura_bin()
    if not binary:
        return {
            "ok": False,
            "url": raw_url,
            "text": "",
            "engine": "obscura",
            "error": "obscura binary not installed (set BAXX_OBSCURA_BIN or install on PATH)",
        }

    try:
        proc = subprocess.run(
            [binary, "fetch", "--dump", "markdown", "--quiet", "--timeout", str(max(2, int(timeout))), raw_url],
            capture_output=True,
            text=True,
            timeout=max(2.0, float(timeout)) + 5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Obscura fetch failed for %s: %s", raw_url, exc)
        return {
            "ok": False,
            "url": raw_url,
            "text": "",
            "engine": "obscura",
            "error": f"{type(exc).__name__}: {exc}",
        }

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[:300]
        return {
            "ok": False,
            "url": raw_url,
            "text": "",
            "engine": "obscura",
            "error": err,
        }
    return {
        "ok": True,
        "url": raw_url,
        "text": (proc.stdout or "").strip(),
        "engine": "obscura",
        "error": "",
    }
