"""Dedicated per-account Baxx Browser Profile Manager package (backward-compatible facade)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .actions import _ActionsMixin
from .extraction import _ExtractionMixin
from .lifecycle import _LifecycleMixin
from .models import (
    BROWSER_STATE_VAULT_KEY,
    DEFAULT_BROWSER_PROFILE_DIR,
    BrowserApprovalNeededError,
    CaptchaChallengeError,
    _CAPTCHA_MARKERS,
    _LOCAL_COOKIE_HOSTS,
    _MOZ_COOKIES_DDL,
    _SENSITIVE_ACTION_RE,
    _read_mem_available_mb,
    detect_playwright_browser,
)
from .profile_cookies import _ProfileCookiesMixin


class BrowserProfileManager(
    _ProfileCookiesMixin,
    _LifecycleMixin,
    _ExtractionMixin,
    _ActionsMixin,
):
    """Isolated per-account Playwright browser manager with SecretVault session storage."""


__all__ = [
    "BROWSER_STATE_VAULT_KEY",
    "BrowserApprovalNeededError",
    "BrowserProfileManager",
    "CaptchaChallengeError",
    "DEFAULT_BROWSER_PROFILE_DIR",
    "Path",
    "subprocess",
    "_CAPTCHA_MARKERS",
    "_LOCAL_COOKIE_HOSTS",
    "_MOZ_COOKIES_DDL",
    "_SENSITIVE_ACTION_RE",
    "_read_mem_available_mb",
    "detect_playwright_browser",
]
