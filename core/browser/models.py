"""Shared constants, exceptions, memory probe, and Playwright detection for core.browser."""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

logger = logging.getLogger(__name__)

DEFAULT_BROWSER_PROFILE_DIR = BASE_DIR / "data" / "browser_profile"
BROWSER_STATE_VAULT_KEY = "browser_profile_state"

_LOCAL_COOKIE_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MOZ_COOKIES_DDL = (
    "CREATE TABLE IF NOT EXISTS moz_cookies ("
    "id INTEGER PRIMARY KEY, "
    "originAttributes TEXT NOT NULL DEFAULT '', "
    "name TEXT, value TEXT, host TEXT, path TEXT, "
    "expiry INTEGER, lastAccessed INTEGER, creationTime INTEGER, "
    "isSecure INTEGER, isHttpOnly INTEGER, inBrowserElement INTEGER DEFAULT 0, "
    "sameSite INTEGER DEFAULT 0, schemeMap INTEGER DEFAULT 0, "
    "isPartitionedAttributeSet INTEGER DEFAULT 0, updateTime INTEGER, "
    "CONSTRAINT moz_uniqueid UNIQUE (name, host, path, originAttributes))"
)

_CAPTCHA_MARKERS = (
    "verify you are human",
    "cf-turnstile",
    "g-recaptcha",
    "hcaptcha",
    "captcha",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "unusual traffic from your computer",
    "are you a robot",
)

_SENSITIVE_ACTION_RE = re.compile(
    r"\b(?:submit|sign\s*in|log\s*in|login|checkout|pay|purchase|buy\s+now|place\s+order|confirm\s+order|delete\s+account|remove\s+account)\b",
    re.IGNORECASE,
)


class CaptchaChallengeError(RuntimeError):
    """Raised cleanly when a website demands human CAPTCHA / anti-bot verification."""

    def __init__(self, url: str, title: str = "", message: str = "") -> None:
        self.url = str(url or "")
        self.title = str(title or "")
        self.message = message or (
            f"Website requires human CAPTCHA verification before continuing: {self.url}"
        )
        super().__init__(self.message)


class BrowserApprovalNeededError(PermissionError):
    """Raised when an interactive browser action targets form submission, sign-in, or purchase without approval."""

    def __init__(
        self,
        message: str,
        *,
        url: str = "",
        action_summary: str = "",
    ) -> None:
        self.url = str(url or "")
        self.action_summary = str(action_summary or message)
        super().__init__(message)


def _read_mem_available_mb() -> int | None:
    """Return available system memory in MiB from /proc/meminfo, if readable."""
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return max(0, kb // 1024)
    except (OSError, ValueError, TypeError):
        return None
    return None


def detect_playwright_browser() -> dict[str, Any]:
    """Detect whether Playwright Python bindings & a browser binary exist locally."""
    try:
        import playwright  # noqa: F401
        pkg_ok = True
    except ImportError:
        pkg_ok = False

    cache_root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or (Path.home() / ".cache" / "ms-playwright"))
    chromium_bins: list[str] = []
    firefox_bins: list[str] = []
    if cache_root.is_dir():
        for pat in ("chromium*/chrome-linux*/chrome", "chromium_headless_shell*/chrome-headless-shell*/chrome-headless-shell"):
            chromium_bins.extend(str(p) for p in cache_root.glob(pat) if p.is_file())
        for pat in ("firefox*/firefox/firefox", "firefox*/firefox/firefox-bin"):
            firefox_bins.extend(str(p) for p in cache_root.glob(pat) if p.is_file())
    cached_bins = firefox_bins + chromium_bins

    sys_bins = [
        p for p in (
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
            shutil.which("google-chrome"),
            shutil.which("firefox"),
        )
        if p
    ]
    pref_raw = (os.environ.get("BAXX_BROWSER_ENGINE") or "auto").strip().lower()
    has_ff = bool(firefox_bins)
    has_cr = bool(chromium_bins or any("chrom" in b.lower() for b in sys_bins))
    if pref_raw == "firefox" and has_ff:
        preferred_engine = "firefox"
    elif pref_raw == "chromium" and has_cr:
        preferred_engine = "chromium"
    elif has_ff:
        preferred_engine = "firefox"
    else:
        preferred_engine = "chromium"

    ui_browser = None
    ui_candidates = (
        [p for p in sys_bins if "firefox" in Path(p).name.lower()]
        + [p for p in firefox_bins]
        + [p for p in chromium_bins if "headless" not in Path(p).name.lower()]
        + sys_bins
    )
    for cand in ui_candidates:
        if cand and Path(cand).is_file():
            ui_browser = cand
            break
    return {
        "playwright_installed": pkg_ok,
        "playwright_browsers": cached_bins,
        "playwright_engines": {
            "firefox": firefox_bins[0] if firefox_bins else None,
            "chromium": chromium_bins[0] if chromium_bins else None,
        },
        "preferred_engine": preferred_engine,
        "system_browsers": sys_bins,
        "ui_browser": ui_browser,
        "ready": bool(pkg_ok and (has_ff or has_cr)),
        "ui_ready": bool(ui_browser),
    }
