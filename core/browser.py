"""Dedicated per-account Baxx Browser Profile Manager (Playwright + SecretVault).

Design & security guarantees:
  - Isolated per Baxx account (`browser_profile_dir`, mode 0700) — NEVER mounts or
    reads user personal Chrome/Firefox profiles.
  - Encrypted session persistence: browser `storage_state` (cookies and
    localStorage) is persisted encrypted inside the account's `SecretVault`
    (`__browser_profile_state__`), NOT as cleartext cookies when locked.
  - Zero-VRAM GPU footprint (`--disable-gpu`) so `llama-server` keeps full VRAM.
  - Per-request SSRF guard (`validate_public_url`) via Playwright route hook.
  - Clean pause/abort if a site presents a CAPTCHA or login gate; brokered
    `login_with_vault()` verifies exact domain pinning and never exposes raw
    passwords to LLMs.
"""

from __future__ import annotations

import hashlib
import logging
import os

logger = logging.getLogger(__name__)
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.config import BASE_DIR
from core.integration.security import validate_public_url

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


_SENSITIVE_ACTION_RE = re.compile(
    r"\b(?:submit|sign\s*in|log\s*in|login|checkout|pay|purchase|buy\s+now|place\s+order|confirm\s+order|delete\s+account|remove\s+account)\b",
    re.IGNORECASE,
)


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


class BrowserProfileManager:
    """Isolated dedicated browser profile + SecretVault-encrypted cookie storage."""

    def __init__(
        self,
        profile_dir: str | Path | None = None,
        *,
        secret_vault: Any = None,
        tool_gate: Any = None,
    ) -> None:
        env_dir = os.environ.get("BAXX_BROWSER_PROFILE_DIR", "").strip()
        self.profile_dir = Path(profile_dir) if profile_dir else (Path(env_dir) if env_dir else DEFAULT_BROWSER_PROFILE_DIR)
        self.tool_gate = tool_gate
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.profile_dir.chmod(0o700)
        except OSError:
            pass
        self.secret_vault = secret_vault
        self._lock = threading.RLock()
        self._runtime_state_file = self.profile_dir / ".active_storage_state.json"
        self._session_storage_state: dict[str, Any] | None = None
        self._warm_queue: Any = None
        self._warm_thread: threading.Thread | None = None
        self._warm_lock = threading.Lock()
        self._captcha_stop_ev: threading.Event | None = None
        self._captcha_thread: threading.Thread | None = None
        self._captcha_last_url: str = ""
        self._fallback_engine: str = ""
        self._watch_mode: str = "auto"

    def _firefox_profile_dir(self) -> Path:
        return (self.profile_dir / "ui_firefox").resolve()

    def _chromium_profile_dir(self) -> Path:
        return (self.profile_dir / "ui_chromium").resolve()

    def _is_profile_locked(self) -> bool:
        for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket", ".parentlock", "lock"):
            if (self.profile_dir / lock_name).exists():
                return True
        return False

    def _is_firefox_profile_active(self) -> bool:
        ff_dir = self._firefox_profile_dir()
        return any((ff_dir / lk).exists() for lk in ("lock", ".parentlock"))

    @staticmethod
    def _ensure_firefox_ai_profile(prof: Path) -> None:
        """Configure unmistakable Baxx AI branding and disable unencrypted Firefox password popups."""
        prof.mkdir(parents=True, exist_ok=True)
        with suppress(OSError):
            prof.chmod(0o700)

        user_js = (
            "// Managed by Baxx BrowserProfileManager — Dedicated AI Profile\n"
            'user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true);\n'
            'user_pref("browser.startup.homepage", "about:blank");\n'
            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("signon.rememberSignons", false);\n'
            'user_pref("signon.autofillForms", false);\n'
            'user_pref("extensions.formautofill.creditCards.enabled", false);\n'
            'user_pref("extensions.formautofill.addresses.enabled", false);\n'
            'user_pref("privacy.sanitize.sanitizeOnShutdown", false);\n'
            'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n'
            'user_pref("app.shield.optoutstudies.enabled", false);\n'
        )
        (prof / "user.js").write_text(user_js, encoding="utf-8")

        chrome_dir = prof / "chrome"
        chrome_dir.mkdir(parents=True, exist_ok=True)
        user_chrome = (
            "/* Managed by Baxx — unmistakable visual badge for the isolated Baxx AI Profile */\n"
            "#navigator-toolbox {\n"
            "  border-top: 3px solid #10b981 !important;\n"
            "}\n"
            "#nav-bar::before {\n"
            '  content: "BAXX AI PROFILE";\n'
            "  display: inline-flex;\n"
            "  align-items: center;\n"
            "  background: #065f46;\n"
            "  color: #ecfdf5;\n"
            "  font-weight: 700;\n"
            "  font-size: 11px;\n"
            "  letter-spacing: 0.04em;\n"
            "  padding: 2px 8px;\n"
            "  margin: 4px 6px;\n"
            "  border-radius: 6px;\n"
            "  border: 1px solid #10b981;\n"
            "}\n"
        )
        (chrome_dir / "userChrome.css").write_text(user_chrome, encoding="utf-8")

    @staticmethod
    def _normalize_cookie_key(cookie: dict[str, Any]) -> tuple[str, str, str]:
        dom = str(cookie.get("domain") or "").lstrip(".").lower()
        path = str(cookie.get("path") or "/") or "/"
        name = str(cookie.get("name") or "")
        return (dom, path, name)

    @staticmethod
    def _is_external_cookie_host(host: str, name: str = "") -> bool:
        clean = (host or "").strip().lstrip(".").lower()
        if not clean or clean in _LOCAL_COOKIE_HOSTS:
            return False
        if name == "baxx_ai_profile_session":
            return False
        return True

    def _read_firefox_cookies(self) -> list[dict[str, Any]]:
        db_path = self._firefox_profile_dir() / "cookies.sqlite"
        if not db_path.is_file():
            return []
        same_site_map = {0: "None", 1: "Lax", 2: "Strict"}
        out: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                tdir = Path(tmp_dir)
                tmp_db = tdir / "cookies.sqlite"
                shutil.copyfile(db_path, tmp_db)
                wal_path = db_path.with_name(db_path.name + "-wal")
                has_wal = wal_path.is_file() and wal_path.stat().st_size > 0
                if has_wal:
                    shutil.copyfile(wal_path, tdir / wal_path.name)
                    conn = sqlite3.connect(str(tmp_db), timeout=1.0)
                else:
                    # Copy without -shm and open immutable so live Firefox WAL/SHM locks never stall status checks.
                    conn = sqlite3.connect(f"file:{tmp_db}?immutable=1", uri=True, timeout=1.0)
                try:
                    rows = conn.execute(
                        "SELECT name, value, host, path, expiry, isSecure, isHttpOnly, sameSite FROM moz_cookies"
                    ).fetchall()
                finally:
                    conn.close()
        except (sqlite3.Error, OSError):
            return []
        for name, value, host, path, expiry, is_sec, is_http, same_site in rows:
            name_s = str(name or "")
            host_s = str(host or "")
            if not name_s or not self._is_external_cookie_host(host_s, name_s):
                continue
            out.append({
                "name": name_s,
                "value": str(value or ""),
                "domain": host_s,
                "path": str(path or "/") or "/",
                "expires": float(expiry) if expiry else -1,
                "httpOnly": bool(is_http),
                "secure": bool(is_sec),
                "sameSite": same_site_map.get(int(same_site or 0), "Lax"),
            })
        return out

    def sync_ui_cookies_to_vault(self, *, replace: bool = False) -> dict[str, Any]:
        """Snapshot external cookies from Baxx's isolated Firefox UI profile into encrypted SecretVault."""
        with self._lock:
            ff_cookies = self._read_firefox_cookies()
            if self.secret_vault is None or not self.secret_vault.is_unlocked():
                return {
                    "ok": False,
                    "vault_unlocked": False,
                    "firefox_cookies": len(ff_cookies),
                }

            existing = self._load_storage_state_from_vault() or {"cookies": [], "origins": []}
            merged_map: dict[tuple[str, str, str], dict[str, Any]] = {}
            if not replace:
                for c in (existing.get("cookies") or []):
                    if isinstance(c, dict) and self._is_external_cookie_host(str(c.get("domain") or ""), str(c.get("name") or "")):
                        merged_map[self._normalize_cookie_key(c)] = dict(c)
            for c in ff_cookies:
                merged_map[self._normalize_cookie_key(c)] = c

            merged_list = sorted(merged_map.values(), key=self._normalize_cookie_key)
            prev_list = sorted(
                [c for c in (existing.get("cookies") or []) if isinstance(c, dict)],
                key=self._normalize_cookie_key,
            )
            changed = merged_list != prev_list
            if changed and (merged_list or existing.get("origins")):
                new_state = {
                    "cookies": merged_list,
                    "origins": list(existing.get("origins") or []),
                }
                self._save_storage_state_to_vault(new_state)
            return {
                "ok": True,
                "vault_unlocked": True,
                "firefox_cookies": len(ff_cookies),
                "total_vault_cookies": len(merged_list),
                "changed": changed,
            }

    def restore_vault_cookies_to_ui(self) -> dict[str, Any]:
        """Restore encrypted SecretVault browser cookies into Baxx's isolated Firefox profile when safe."""
        with self._lock:
            if self.secret_vault is None or not self.secret_vault.is_unlocked():
                return {"ok": False, "vault_unlocked": False, "restored": 0}
            state = self._load_storage_state_from_vault() or {}
            cookies = [
                c for c in (state.get("cookies") or [])
                if isinstance(c, dict) and self._is_external_cookie_host(str(c.get("domain") or ""), str(c.get("name") or ""))
            ]
            if not cookies:
                return {"ok": True, "vault_unlocked": True, "restored": 0}
            if self._is_firefox_profile_active():
                return {
                    "ok": False,
                    "vault_unlocked": True,
                    "skipped_active_firefox": True,
                    "reason": "Baxx AI Firefox window is currently open; cookies will restore cleanly on next fresh launch.",
                    "restored": 0,
                }

            ff_dir = self._firefox_profile_dir()
            self._ensure_firefox_ai_profile(ff_dir)
            db_path = ff_dir / "cookies.sqlite"
            same_site_rev = {"none": 0, "lax": 1, "strict": 2}
            now_us = int(time.time() * 1_000_000)
            default_exp = int(time.time()) + 30 * 86400
            conn = sqlite3.connect(str(db_path), timeout=2.0)
            restored = 0
            try:
                conn.execute(_MOZ_COOKIES_DDL)
                for c in cookies:
                    name = str(c.get("name") or "")
                    host = str(c.get("domain") or "")
                    path = str(c.get("path") or "/") or "/"
                    if not name or not host:
                        continue
                    exp_raw = c.get("expires")
                    expiry = int(exp_raw) if isinstance(exp_raw, (int, float)) and exp_raw > 0 else default_exp
                    is_sec = 1 if c.get("secure") else 0
                    is_http = 1 if c.get("httpOnly") else 0
                    ss_val = same_site_rev.get(str(c.get("sameSite") or "lax").lower(), 1)
                    conn.execute(
                        "INSERT OR REPLACE INTO moz_cookies "
                        "(originAttributes, name, value, host, path, expiry, lastAccessed, creationTime, "
                        "isSecure, isHttpOnly, inBrowserElement, sameSite, schemeMap, isPartitionedAttributeSet, updateTime) "
                        "VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 0, ?)",
                        (
                            name,
                            str(c.get("value") or ""),
                            host,
                            path,
                            expiry,
                            now_us,
                            now_us,
                            is_sec,
                            is_http,
                            ss_val,
                            2 if is_sec else 1,
                            now_us,
                        ),
                    )
                    restored += 1
                conn.commit()
            finally:
                conn.close()
            with suppress(OSError):
                db_path.chmod(0o600)
            return {"ok": True, "vault_unlocked": True, "restored": restored}

    def status(self) -> dict[str, Any]:
        bw = detect_playwright_browser()
        ff_cookies = self._read_firefox_cookies()
        has_saved_cookies = False
        cookie_count = 0
        origin_count = 0
        vault_unlocked = bool(self.secret_vault and self.secret_vault.is_unlocked())
        if vault_unlocked:
            try:
                sec = self.secret_vault.get_secret_internal(BROWSER_STATE_VAULT_KEY)
                st = (sec.get("secret_fields") or {}).get("storage_state") or {}
                cookies = st.get("cookies") or []
                origins = st.get("origins") or []
                has_saved_cookies = bool(cookies or origins)
                cookie_count = len(cookies)
                origin_count = len(origins)
            except KeyError:
                pass
        ui_bin = str(bw.get("ui_browser") or "")
        ui_engine = ("firefox" if "firefox" in Path(ui_bin).name.lower() else ("chromium" if ui_bin else "none"))
        eff_headless, vis_reason = self.should_use_headless_browser()
        return {
            "profile_dir": str(self.profile_dir),
            "firefox_profile_dir": str(self._firefox_profile_dir()),
            "firefox_active": self._is_firefox_profile_active(),
            "firefox_cookie_count": len(ff_cookies),
            "ui_engine": ui_engine,
            "profile_in_use": self._is_profile_locked(),
            "vault_unlocked": vault_unlocked,
            "has_encrypted_session": has_saved_cookies,
            "cookie_count": cookie_count,
            "origin_count": origin_count,
            "watch_mode": self._watch_mode,
            "effective_headless": eff_headless,
            "visibility_reason": vis_reason,
            **bw,
        }

    def set_watch_mode(self, mode: str) -> dict[str, Any]:
        """Set interactive agent window policy: auto (visible unless resource cost high), visible, or headless."""
        clean = (mode or "auto").strip().lower()
        if clean not in ("auto", "visible", "headless"):
            raise ValueError(f"Unsupported watch_mode {mode!r}; expected auto, visible, or headless.")
        self._watch_mode = clean
        eff_headless, reason = self.should_use_headless_browser()
        return {"ok": True, "watch_mode": self._watch_mode, "effective_headless": eff_headless, "reason": reason}

    def should_use_headless_browser(
        self,
        *,
        explicit_headless: bool | None = None,
        low_ram_mb: int = 2600,
    ) -> tuple[bool, str]:
        """Return (use_headless, reason): visible by default when display exists, headless if resource cost is high."""
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if explicit_headless is not None:
            if explicit_headless:
                return True, "explicit_headless"
            return (False, "explicit_visible") if has_display else (True, "no_display")

        mode = getattr(self, "_watch_mode", "auto")
        if mode == "headless":
            return True, "watch_mode_headless"
        if mode == "visible":
            return (False, "watch_mode_visible") if has_display else (True, "no_display")

        env_hl = os.environ.get("BAXX_BROWSER_HEADLESS", "").strip().lower()
        if env_hl in ("1", "true", "yes", "on"):
            return True, "env_headless"
        if env_hl in ("0", "false", "no", "off"):
            return (False, "env_visible") if has_display else (True, "no_display")

        if not has_display:
            return True, "no_display"
        if os.environ.get("BAXX_ACCELERATOR", "").strip().lower() == "cpu":
            return True, "cpu_low_resource_mode"
        if os.environ.get("BAXX_LOW_RESOURCE", "").strip().lower() in ("1", "true", "yes", "on"):
            return True, "low_resource_mode"
        try:
            from core.compute.resource_mode import get_resource_profile, is_resource_mode_configured
            if is_resource_mode_configured():
                rm_prof = get_resource_profile()
                if rm_prof.get("browser_headless") is True:
                    return True, f"resource_mode_{rm_prof['mode']}"
                if rm_prof.get("browser_headless") is False:
                    return False, f"resource_mode_{rm_prof['mode']}"
        except (ImportError, OSError, ValueError, KeyError, RuntimeError) as exc:
            logger.debug("Resource mode check skipped: %s", exc)
        mem_mb = _read_mem_available_mb()
        if mem_mb is not None and mem_mb < low_ram_mb:
            return True, f"low_ram_{mem_mb}mb"
        return False, "visible_default"

    def _load_storage_state_from_vault(self) -> dict[str, Any] | None:
        if self.secret_vault is None or not self.secret_vault.is_unlocked():
            return None
        try:
            sec = self.secret_vault.get_secret_internal(BROWSER_STATE_VAULT_KEY)
            st = (sec.get("secret_fields") or {}).get("storage_state")
            return dict(st) if isinstance(st, dict) else None
        except KeyError:
            return None

    def _save_storage_state_to_vault(self, storage_state: dict[str, Any]) -> None:
        if self.secret_vault is None or not self.secret_vault.is_unlocked():
            return
        cookies = storage_state.get("cookies") or []
        domains = sorted({
            str(c.get("domain") or "").lstrip(".").lower()
            for c in cookies
            if isinstance(c, dict) and c.get("domain")
        })
        self.secret_vault.set_entry(
            BROWSER_STATE_VAULT_KEY,
            "browser_state",
            {"storage_state": storage_state},
            pinned_hosts=domains[:20],
            notes=f"Encrypted Playwright session ({len(cookies)} cookies across {len(domains)} domain(s)).",
        )

    def clear_session(self) -> bool:
        with self._lock:
            self._wipe_transient_state()
            removed = False
            if self.secret_vault is not None and self.secret_vault.is_unlocked():
                removed = self.secret_vault.delete_entry(BROWSER_STATE_VAULT_KEY)
            db_path = self._firefox_profile_dir() / "cookies.sqlite"
            if db_path.is_file() and not self._is_firefox_profile_active():
                try:
                    conn = sqlite3.connect(str(db_path), timeout=2.0)
                    try:
                        cur = conn.execute(
                            "DELETE FROM moz_cookies "
                            "WHERE LOWER(LTRIM(host, '.')) NOT IN ('127.0.0.1', 'localhost', '::1') "
                            "AND name != 'baxx_ai_profile_session'"
                        )
                        conn.commit()
                        if cur.rowcount:
                            removed = True
                    finally:
                        conn.close()
                except sqlite3.Error:
                    pass
            return removed

    def _wipe_transient_state(self) -> None:
        try:
            self._runtime_state_file.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _attach_ssrf_guard(context: Any, allow_local_ports: set[int] | None = None) -> None:
        allowed_ports = allow_local_ports or set()

        def _handle_route(route: Any) -> None:
            url = route.request.url
            if url.startswith(("data:", "blob:", "about:")):
                route.continue_()
                return
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if host in ("127.0.0.1", "localhost") and port in allowed_ports:
                route.continue_()
                return
            try:
                validate_public_url(url)
                route.continue_()
            except PermissionError:
                route.abort("blockedbyclient")

        context.route("**/*", _handle_route)

    def _load_effective_storage_state(self) -> dict[str, Any] | None:
        vault_st = self._load_storage_state_from_vault()
        sess_st = self._session_storage_state
        if vault_st and sess_st:
            merged_c = {
                self._normalize_cookie_key(c): c
                for c in (vault_st.get("cookies") or []) + (sess_st.get("cookies") or [])
                if isinstance(c, dict)
            }
            return {
                "cookies": list(merged_c.values()),
                "origins": list(sess_st.get("origins") or vault_st.get("origins") or []),
            }
        return vault_st or (dict(sess_st) if sess_st else None)

    def _save_effective_storage_state(self, state: dict[str, Any]) -> None:
        if not isinstance(state, dict):
            return
        self._session_storage_state = {
            "cookies": list(state.get("cookies") or []),
            "origins": list(state.get("origins") or []),
        }
        if self.secret_vault is not None and self.secret_vault.is_unlocked():
            with suppress(Exception):
                self._save_storage_state_to_vault(state)

    @staticmethod
    def _chromium_launch_kwargs(*, headless: bool) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "headless": headless,
            "args": [
                "--disable-gpu",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        }
        bw = detect_playwright_browser()
        cr_cached = (bw.get("playwright_engines") or {}).get("chromium")
        if not cr_cached:
            for exe in bw["system_browsers"]:
                if "chrom" in exe.lower():
                    kwargs["executable_path"] = exe
                    break
        return kwargs

    @staticmethod
    def _firefox_launch_kwargs(*, headless: bool) -> dict[str, Any]:
        return {
            "headless": headless,
            "firefox_user_prefs": {
                "layers.acceleration.disabled": True,
                "gfx.webrender.software": True,
                "signon.rememberSignons": False,
                "dom.webnotifications.enabled": False,
            },
        }

    def _get_automated_engine(self) -> str:
        if self._fallback_engine:
            return self._fallback_engine
        bw = detect_playwright_browser()
        return str(bw.get("preferred_engine") or "chromium")

    def _launch_engine_browser(self, p: Any, engine: str, *, headless: bool) -> Any:
        if engine == "firefox" and hasattr(p, "firefox"):
            return p.firefox.launch(**self._firefox_launch_kwargs(headless=headless))
        return p.chromium.launch(**self._chromium_launch_kwargs(headless=headless))

    def _run_with_headless_browser(self, fn: Any) -> Any:
        """Execute fn(browser, engine) on a warm single-thread Playwright pool (or direct if mocked)."""
        from playwright.sync_api import sync_playwright
        engine = self._get_automated_engine()
        if type(sync_playwright).__name__ in ("MagicMock", "Mock", "NonCallableMock", "PropertyMock") or hasattr(sync_playwright, "assert_called"):
            with sync_playwright() as p:
                browser = self._launch_engine_browser(p, engine, headless=True)
                try:
                    return fn(browser, engine)
                finally:
                    browser.close()

        self._ensure_warm_worker()
        done_ev = threading.Event()
        box: dict[str, Any] = {}
        self._warm_queue.put(("run", engine, fn, done_ev, box))
        done_ev.wait(timeout=90.0)
        if not done_ev.is_set():
            raise TimeoutError("Playwright browser worker timed out.")
        if "exc" in box:
            raise box["exc"]
        return box.get("result")

    def _ensure_warm_worker(self) -> None:
        import queue as _q
        with self._warm_lock:
            if self._warm_thread is not None and self._warm_thread.is_alive():
                return
            q: _q.Queue[Any] = _q.Queue()
            self._warm_queue = q
            mgr = self

            def _worker() -> None:
                from playwright.sync_api import sync_playwright
                pw = None
                browsers: dict[str, Any] = {}
                try:
                    pw = sync_playwright().start()
                    while True:
                        item = q.get()
                        if item is None:
                            break
                        _, engine, fn, done_ev, box = item
                        active_engine = engine
                        try:
                            br = browsers.get(active_engine)
                            if br is None or (hasattr(br, "is_connected") and not br.is_connected()):
                                try:
                                    br = mgr._launch_engine_browser(pw, active_engine, headless=True)
                                except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
                                    logger.debug("Warm browser launch failed for %s: %s", active_engine, exc)
                                    if active_engine == "firefox":
                                        active_engine = "chromium"
                                        mgr._fallback_engine = "chromium"
                                        br = browsers.get("chromium")
                                        if br is None or (hasattr(br, "is_connected") and not br.is_connected()):
                                            br = mgr._launch_engine_browser(pw, "chromium", headless=True)
                                    else:
                                        raise
                                browsers[active_engine] = br
                            box["result"] = fn(br, active_engine)
                        except Exception as exc:
                            bad = browsers.pop(active_engine, None)
                            if bad is not None:
                                with suppress(Exception):
                                    bad.close()
                            box["exc"] = exc
                        finally:
                            done_ev.set()
                finally:
                    for br in browsers.values():
                        with suppress(Exception):
                            br.close()
                    if pw is not None:
                        with suppress(Exception):
                            pw.stop()

            th = threading.Thread(target=_worker, name="baxx-playwright-warm", daemon=True)
            th.start()
            self._warm_thread = th

    def close(self) -> None:
        """Tear down warm headless and visible verification browser workers."""
        if self._captcha_stop_ev is not None:
            self._captcha_stop_ev.set()
        if self._captcha_thread is not None and self._captcha_thread.is_alive():
            self._captcha_thread.join(timeout=2.0)
        self._captcha_thread = None
        with self._warm_lock:
            q = self._warm_queue
            th = self._warm_thread
            self._warm_queue = None
            self._warm_thread = None
        if q is not None:
            with suppress(Exception):
                q.put(None)
        if th is not None and th.is_alive():
            th.join(timeout=3.0)

    @staticmethod
    def _require_ready_browser() -> None:
        bw = detect_playwright_browser()
        if not bw["playwright_installed"]:
            raise RuntimeError("Playwright Python package is not installed in this environment.")
        if not bw["ready"]:
            raise RuntimeError(
                "No Chromium or Firefox browser binary found for Playwright. Run `.venv-trial/bin/playwright install firefox` or `chromium` first."
            )

    def _launch_ai_browser_process(
        self,
        target_url: str,
        *,
        app_mode: bool = False,
    ) -> tuple[subprocess.Popen | None, str | None, str | None]:
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return None, None, "no graphical display (DISPLAY/WAYLAND_DISPLAY unset)"

        bw = detect_playwright_browser()
        exe = bw.get("ui_browser")
        if not exe:
            return None, None, "no Chromium or Firefox binary found for AI profile launch"

        low_exe = Path(exe).name.lower()
        if "firefox" in low_exe:
            prof = self._firefox_profile_dir()
            self._ensure_firefox_ai_profile(prof)
            with suppress(Exception):
                if self.secret_vault is not None and self.secret_vault.is_unlocked() and not self._is_firefox_profile_active():
                    self.restore_vault_cookies_to_ui()
            cmd = [exe, "--no-remote", "-profile", str(prof), "--new-window", target_url]
            engine = "firefox"
        else:
            prof = self._chromium_profile_dir()
            prof.mkdir(parents=True, exist_ok=True)
            with suppress(OSError):
                prof.chmod(0o700)
            url_arg = f"--app={target_url}" if app_mode else target_url
            cmd = [
                exe,
                f"--user-data-dir={prof}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                url_arg,
            ]
            engine = "chromium"

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return proc, f"{engine}:{prof}", None

    def open_web_ui(
        self,
        url: str,
        *,
        launch_token: str | None = None,
    ) -> tuple[subprocess.Popen | None, str | None, str | None]:
        """Launch the Baxx Web UI exclusively inside the isolated per-account AI browser profile."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host not in ("127.0.0.1", "localhost"):
            raise PermissionError(f"Blocked non-local UI target in AI browser launcher: {host!r}")

        target_url = url.rstrip("/") + "/"
        if launch_token:
            target_url = f"{target_url}?ui_token={launch_token}"
        return self._launch_ai_browser_process(target_url, app_mode=True)

    def open_url_in_ai_profile(self, url: str) -> dict[str, Any]:
        """Launch a public URL inside Baxx's isolated AI browser profile."""
        target = validate_public_url(url)
        bw = detect_playwright_browser()
        exe = bw.get("ui_browser")
        if exe and "firefox" in Path(exe).name.lower() and self._is_firefox_profile_active():
            return {
                "ok": True,
                "already_open": True,
                "url": target,
                "profile": str(self._firefox_profile_dir()),
                "note": (
                    f"Baxx AI Firefox window is already open — open {target} in a new tab of that "
                    "BAXX AI PROFILE window; cookies auto-sync into SecretVault when unlocked."
                ),
            }
        proc, desc, err = self._launch_ai_browser_process(target, app_mode=False)
        if proc is None:
            return {"ok": False, "url": target, "error": err or "failed to launch AI browser profile"}
        return {"ok": True, "url": target, "profile": desc, "pid": getattr(proc, "pid", None)}

    def open_login_session(self, url: str = "https://github.com", *, wait_seconds: float = 180.0) -> dict[str, Any]:
        """Launch visible dedicated Baxx browser window so user can log in manually, then encrypt cookies into SecretVault."""
        target = validate_public_url(url)
        with self._lock:
            bw = detect_playwright_browser()
            if not bw["ready"] and bw.get("ui_browser") and "firefox" in Path(str(bw["ui_browser"])).name.lower():
                if self._is_firefox_profile_active():
                    sync_res = self.sync_ui_cookies_to_vault()
                    return {
                        "ok": True,
                        "engine": "firefox",
                        "already_open": True,
                        "url": target,
                        "saved_to_vault": bool(sync_res.get("ok")),
                        "cookies": sync_res.get("total_vault_cookies", sync_res.get("firefox_cookies", 0)),
                        "note": (
                            f"Baxx AI Firefox profile is already open — sign in at {target} in a new tab of that window, "
                            "then run `/browser sync` (or click Sync Cookies in UI)."
                        ),
                    }
                proc, desc, err = self._launch_ai_browser_process(target, app_mode=False)
                if proc is None:
                    raise RuntimeError(err or "Failed to launch Baxx AI Firefox profile.")
                deadline = time.monotonic() + max(5.0, float(wait_seconds))
                while time.monotonic() < deadline and proc.poll() is None:
                    if self.secret_vault is not None and self.secret_vault.is_unlocked():
                        self.sync_ui_cookies_to_vault()
                    time.sleep(1.0)
                sync_res = self.sync_ui_cookies_to_vault()
                return {
                    "ok": True,
                    "engine": "firefox",
                    "profile": desc,
                    "saved_to_vault": bool(sync_res.get("ok")),
                    "cookies": sync_res.get("total_vault_cookies", sync_res.get("firefox_cookies", 0)),
                }

            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Baxx browser profile is already open; close it before launching a new session.")

            from playwright.sync_api import sync_playwright

            saved_before = self._load_storage_state_from_vault()
            with sync_playwright() as p:
                launch_kw = self._chromium_launch_kwargs(headless=False)
                browser = p.chromium.launch(**launch_kw)
                ctx_kw: dict[str, Any] = {}
                if saved_before:
                    ctx_kw["storage_state"] = saved_before
                context = browser.new_context(**ctx_kw)
                self._attach_ssrf_guard(context)
                page = context.new_page()
                page.goto(target, wait_until="domcontentloaded", timeout=30000)
                deadline = time.monotonic() + max(5.0, float(wait_seconds))
                state_snap: dict[str, Any] | None = None
                while time.monotonic() < deadline and not page.is_closed():
                    try:
                        state_snap = context.storage_state()
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.debug("Browser storage_state snapshot ended: %s", exc)
                        break
                    time.sleep(0.5)
                if state_snap is None:
                    try:
                        state_snap = context.storage_state()
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.debug("Final browser storage_state snapshot skipped: %s", exc)
                        state_snap = None
                try:
                    browser.close()
                except (OSError, RuntimeError) as exc:
                    logger.debug("Browser close ignored: %s", exc)

            if state_snap and self.secret_vault is not None and self.secret_vault.is_unlocked():
                self._save_storage_state_to_vault(state_snap)
                return {
                    "ok": True,
                    "saved_to_vault": True,
                    "cookies": len(state_snap.get("cookies") or []),
                }
            return {
                "ok": True,
                "saved_to_vault": False,
                "note": "Session closed without an unlocked SecretVault; cookies were not persisted.",
            }

    @staticmethod
    def _compute_dom_hash(snap: dict[str, Any]) -> str:
        url = str(snap.get("url") or "")
        title = str(snap.get("title") or "")
        refs = snap.get("refs") or []
        ref_sig = "|".join(
            f"{r.get('ref')}:{r.get('tag')}:{r.get('label')}:{r.get('href')}"
            for r in refs[:20]
            if isinstance(r, dict)
        )
        txt = str(snap.get("text") or "")[:800]
        raw = f"{url}\n{title}\n{ref_sig}\n{txt}"
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]

    @staticmethod
    def _extract_dom_snapshot(page: Any, max_elements: int = 45) -> dict[str, Any]:
        snap = page.evaluate(
            """(limit) => {
              const title = document.title || "";
              const url = window.location.href || "";
              const mainEl = document.querySelector("main, article") || document.body;
              const bodyHtml = (mainEl ? mainEl.innerHTML : "") || "";
              const bodyText = (document.body ? document.body.innerText : "") || "";
              const hEl = document.querySelector("h1, h2");
              const heading = hEl ? (hEl.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 120) : "";
              const selectors = "a[href], button, input, select, textarea, [role='button'], [role='link'], [role='tab'], [role='textbox'], [role='searchbox']";
              const nodes = Array.from(document.querySelectorAll(selectors));
              const sensitiveRe = /\\b(pass(word|wd)?|pin|otp|token|secret|api[_-]?key|cvv|card|ssn)\\b/i;
              const refs = [];
              let idx = 0;
              for (const el of nodes) {
                if (refs.length >= limit) break;
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) continue;
                idx += 1;
                const refId = "e" + idx;
                try { el.setAttribute("data-baxx-ref", refId); } catch (e) {}
                const tag = el.tagName.toLowerCase();
                const role = el.getAttribute("role") || "";
                const type = el.getAttribute("type") || "";
                const aria = el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.getAttribute("title") || "";
                const fieldMeta = ((el.name || "") + " " + (el.id || "") + " " + aria).toLowerCase();
                const isSecret = type.toLowerCase() === "password" || sensitiveRe.test(fieldMeta);
                const rawVal = typeof el.value === "string" ? el.value : "";
                const valPreview = isSecret ? (rawVal ? "[REDACTED]" : "") : rawVal.replace(/\\s+/g, " ").trim().slice(0, 40);
                const rawLabel = isSecret ? (el.innerText || aria || "") : (el.innerText || aria || valPreview || "");
                const label = rawLabel.replace(/\\s+/g, " ").trim().slice(0, 70);
                const href = tag === "a" ? (el.getAttribute("href") || "").slice(0, 120) : "";
                const disabled = Boolean(el.disabled || el.getAttribute("aria-disabled") === "true");
                const checked = typeof el.checked === "boolean" ? el.checked : null;
                refs.push({
                  ref: refId,
                  tag,
                  role,
                  type,
                  label,
                  href,
                  disabled,
                  checked,
                  value_preview: valPreview,
                });
              }
              return { title, url, heading, text: bodyText.slice(0, 4500), html: bodyHtml.slice(0, 60000), refs };
            }""",
            max_elements,
        )
        if not isinstance(snap, dict):
            snap = {"title": "", "url": "", "text": "", "refs": []}
        raw_html = str(snap.pop("html", "") or "")
        plain_txt = str(snap.get("text") or "")
        if raw_html:
            try:
                from core.research.fetcher import html_to_markdown
                md = html_to_markdown(raw_html)
                if md and len(md) >= min(40, len(plain_txt)):
                    snap["markdown"] = md[:5000]
                    snap["text"] = md[:5000]
            except (ImportError, OSError, ValueError, RuntimeError) as exc:
                logger.debug("HTML->Markdown upgrade skipped: %s", exc)
        snap["dom_hash"] = BrowserProfileManager._compute_dom_hash(snap)
        return snap

    @staticmethod
    def _has_captcha_gate(title: str, text: str) -> bool:
        hay = (title + " " + text[:1500]).lower()
        return any(m in hay for m in _CAPTCHA_MARKERS)

    def surf_and_extract_result(
        self,
        url: str,
        *,
        query: str = "",
        max_pages: int = 3,
        timeout_ms: int = 18000,
        use_storage_state: bool = False,
    ):
        """Typed ToolResult wrapper around `surf_and_extract()` with retryable & gate classification."""
        from core.result import ToolResult

        try:
            data = self.surf_and_extract(
                url,
                query=query,
                max_pages=max_pages,
                timeout_ms=timeout_ms,
                use_storage_state=use_storage_state,
            )
            return ToolResult.success(data, gate_decision="allow")
        except PermissionError as exc:
            return ToolResult.failure("POLICY_DENIED", str(exc), retryable=False, gate_decision="deny")
        except ValueError as exc:
            return ToolResult.failure("INVALID_ARGS", str(exc), retryable=False)
        except TimeoutError as exc:
            return ToolResult.failure("TIMEOUT", str(exc), retryable=True)
        except (RuntimeError, OSError) as exc:
            return ToolResult.failure("BROWSER_ERROR", str(exc), retryable=True)

    def fetch_rendered(
        self,
        url: str,
        *,
        allow_local_ports: set[int] | None = None,
        timeout_ms: int = 20000,
    ) -> dict[str, Any]:
        """Render a JS page inside the isolated Baxx browser profile and extract text + refs."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (host in ("127.0.0.1", "localhost") and allow_local_ports and port in allow_local_ports):
            url = validate_public_url(url)

        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.fetch_rendered",
                f"Playwright {engine} opening {url}",
                why="Rendering JS page in isolated warm browser profile (--disable-gpu)",
                details={"url": url, "engine": engine, "headless": True},
            )
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw: dict[str, Any] = {}
                if state_before:
                    ctx_kw["storage_state"] = state_before
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=4000)
                    snap = self._extract_dom_snapshot(page)
                    captcha = self._has_captcha_gate(snap.get("title", ""), snap.get("text", ""))
                    emit_trace_step(
                        "browser",
                        "core/browser.py:BrowserProfileManager._extract_dom_snapshot",
                        ("CAPTCHA detected — stopping" if captcha else f"Extracted DOM ({len(snap.get('text', ''))} chars, {len(snap.get('refs', []))} refs)"),
                        why=("Human verification gate present; pausing instead of bypassing" if captcha else "Captured rendered DOM text and interactive link refs"),
                        details={"url": snap.get("url", url), "title": snap.get("title", ""), "captcha_blocked": captcha, "refs": len(snap.get("refs", [])), "engine": _eng},
                    )
                    if not captcha:
                        with suppress(Exception):
                            self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": not captcha,
                        "captcha_blocked": captcha,
                        "engine": _eng,
                        "title": snap.get("title", ""),
                        "url": snap.get("url", url),
                        "text": snap.get("text", ""),
                        "refs": snap.get("refs", []),
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def login_with_vault(self, vault_entry_name: str, target_url: str | None = None) -> dict[str, Any]:
        """Brokered deterministic login using SecretVault credentials strictly on pinned origin."""
        if self.secret_vault is None or not self.secret_vault.is_unlocked():
            raise PermissionError("SecretVault is locked; unlock it via `/vault unlock` before brokered login.")

        sec = self.secret_vault.get_secret_internal(vault_entry_name)
        if sec.get("kind") != "login":
            raise ValueError(f"Vault entry {vault_entry_name!r} is kind={sec.get('kind')!r}, expected 'login'.")

        url = validate_public_url(target_url or sec.get("url") or "")
        target_host = (urlparse(url).hostname or "").lower()
        pinned = sec.get("pinned_hosts") or []
        if not pinned or not any(target_host == h or target_host.endswith("." + h) for h in pinned):
            raise PermissionError(
                f"Blocked credential fill: {target_host!r} is not in vault entry's pinned hosts {pinned}."
            )

        fields = sec.get("secret_fields") or {}
        username = str(sec.get("username") or fields.get("username") or "").strip()
        password = str(fields.get("password") or "")
        if not username or not password:
            raise ValueError(f"Vault entry {vault_entry_name!r} is missing username or password.")

        with self._lock:
            self._require_ready_browser()
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    snap_pre = self._extract_dom_snapshot(page)
                    if self._has_captcha_gate(snap_pre.get("title", ""), snap_pre.get("text", "")):
                        return {"ok": False, "captcha_blocked": True, "engine": _eng, "url": page.url, "message": "Human verification/CAPTCHA required."}

                    user_loc = page.locator("input[type='email'], input[type='text'], input[name*='user' i], input[name*='login' i]").first
                    pwd_loc = page.locator("input[type='password']").first
                    user_loc.fill(username, timeout=5000)
                    pwd_loc.fill(password, timeout=5000)
                    pwd_loc.press("Enter")
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=6000)
                    snap_post = self._extract_dom_snapshot(page)
                    captcha_post = self._has_captcha_gate(snap_post.get("title", ""), snap_post.get("text", ""))
                    if not captcha_post:
                        self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": not captcha_post,
                        "captcha_blocked": captcha_post,
                        "engine": _eng,
                        "url": snap_post.get("url", page.url),
                        "title": snap_post.get("title", ""),
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def search_via_browser(
        self,
        query: str,
        *,
        max_results: int = 5,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        """Search the web using headless Playwright Chromium in Baxx's isolated profile."""
        from urllib.parse import parse_qs, quote_plus, unquote

        q = (query or "").strip()
        if not q:
            return {"ok": True, "captcha_blocked": False, "results": []}

        search_url = validate_public_url(f"https://html.duckduckgo.com/html/?q={quote_plus(q)}")
        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
            use_headless = not (getattr(self, "_watch_mode", "auto") == "visible" and has_display)
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.search_via_browser",
                f"Browser searching via {engine} ({'headless' if use_headless else 'visible'}): {q}",
                why=(
                    "Navigating isolated warm headless browser to search engine page"
                    if use_headless
                    else "Navigating visible AI browser window (watch_mode=visible) to search engine page"
                ),
                details={"query": q, "url": search_url, "engine": engine, "headless": use_headless},
            )
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw: dict[str, Any] = {}
                if state_before:
                    ctx_kw["storage_state"] = state_before
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context)
                    page = context.new_page()
                    page.goto(search_url, wait_until="domcontentloaded", timeout=timeout_ms)
                    snap = self._extract_dom_snapshot(page, max_elements=60)
                    title = str(snap.get("title") or "")
                    text = str(snap.get("text") or "")
                    if self._has_captcha_gate(title, text):
                        return {
                            "ok": False,
                            "captcha_blocked": True,
                            "engine": _eng,
                            "url": str(snap.get("url") or search_url),
                            "title": title,
                            "results": [],
                        }

                    raw_items = page.evaluate(
                        """(limit) => {
                          const out = [];
                          const links = document.querySelectorAll("a.result__a, a.result-link, .web-result a[href]");
                          for (const a of links) {
                            if (out.length >= limit) break;
                            const href = a.getAttribute("href") || "";
                            const t = (a.innerText || "").replace(/\\s+/g, " ").trim();
                            if (!t || !href) continue;
                            const card = a.closest(".result, .web-result, tr") || a.parentElement;
                            const snipEl = card ? card.querySelector(".result__snippet, .result-snippet") : null;
                            const body = snipEl ? (snipEl.innerText || "").replace(/\\s+/g, " ").trim() : "";
                            out.push({ title: t, href, body });
                          }
                          return out;
                        }""",
                        max(5, int(max_results) * 2),
                    )
                    results: list[dict[str, str]] = []
                    seen: set[str] = set()
                    for item in (raw_items or []):
                        href = str(item.get("href") or "").strip()
                        if href.startswith("//"):
                            href = "https:" + href
                        elif href.startswith("/"):
                            href = "https://html.duckduckgo.com" + href
                        parsed = urlparse(href)
                        if "duckduckgo.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/l/"):
                            uddg = (parse_qs(parsed.query).get("uddg") or [""])[0]
                            if uddg:
                                href = unquote(uddg)
                        try:
                            safe = validate_public_url(href)
                        except (PermissionError, ValueError):
                            continue
                        key = safe.lower().rstrip("/")
                        if key in seen:
                            continue
                        seen.add(key)
                        results.append({
                            "title": str(item.get("title") or safe)[:200],
                            "href": safe,
                            "body": str(item.get("body") or "")[:400],
                            "source": "browser_search",
                        })
                        if len(results) >= max_results:
                            break
                    with suppress(Exception):
                        self._save_effective_storage_state(context.storage_state())
                    emit_trace_step(
                        "browser",
                        "core/browser.py:BrowserProfileManager.search_via_browser",
                        f"Extracted {len(results)} search link(s)",
                        why="Parsed & SSRF-validated search result anchors in browser DOM",
                        details={"query": q, "urls": [r["href"] for r in results], "engine": _eng},
                    )
                    return {"ok": True, "captcha_blocked": False, "engine": _eng, "url": str(snap.get("url") or search_url), "results": results}
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_browser(_task, headless=use_headless)

    def surf_and_extract(
        self,
        url: str,
        *,
        query: str = "",
        max_pages: int = 3,
        timeout_ms: int = 18000,
        use_storage_state: bool = False,
    ) -> dict[str, Any]:
        """Visit a URL in headless Chromium, extract content, follow top relevant links, and pause on CAPTCHA.

        Defaults to an ephemeral, cookie-free browser context (`use_storage_state=False`)
        so third-party sites never receive stored session cookies unless explicitly opted in.
        """
        from urllib.parse import urljoin

        start_url = validate_public_url(url)
        if self.tool_gate is not None and callable(getattr(self.tool_gate, "authorize_policy", None)):
            allowed, reason = self.tool_gate.authorize_policy(
                "browser",
                detail=f"surf_and_extract {start_url}",
            )
            if not allowed and getattr(self.tool_gate, "mode", "enforce") == "enforce":
                raise PermissionError(f"Browser surf blocked by ToolGate: {reason}")
        q_terms = {t for t in re.findall(r"[A-Za-z0-9_]{3,}", (query or "").lower())}
        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.surf_and_extract",
                f"Starting multi-page {engine} browser surf at {start_url}",
                why="Visiting target URL and scoring relevant links in isolated ephemeral browser context" if not use_storage_state else "Visiting target URL with explicit session storage_state",
                details={"start_url": start_url, "query": query, "max_pages": max_pages, "engine": engine, "use_storage_state": bool(use_storage_state)},
            )
            state_before = self._load_effective_storage_state() if use_storage_state else None

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context)
                    page = context.new_page()

                    pages_out: list[dict[str, Any]] = []
                    visited: set[str] = set()
                    queue: list[str] = [start_url]
                    partial_captcha_url = ""

                    while queue and len(pages_out) < max(1, min(int(max_pages), 5)):
                        cur = queue.pop(0)
                        norm_cur = cur.lower().rstrip("/")
                        if norm_cur in visited:
                            continue
                        visited.add(norm_cur)
                        try:
                            safe_cur = validate_public_url(cur)
                        except (PermissionError, ValueError):
                            continue
                        page.goto(safe_cur, wait_until="domcontentloaded", timeout=timeout_ms)
                        with suppress(Exception):
                            page.wait_for_load_state("networkidle", timeout=3500)
                        snap = self._extract_dom_snapshot(page, max_elements=50)
                        title = str(snap.get("title") or "")
                        text = str(snap.get("text") or "")
                        final_u = str(snap.get("url") or safe_cur)
                        if self._has_captcha_gate(title, text):
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.surf_and_extract",
                                f"CAPTCHA gate encountered at {final_u}",
                                why="Stopping automated surfing to ask user to verify human check",
                                details={"url": final_u, "title": title, "engine": _eng},
                            )
                            if not pages_out:
                                return {
                                    "ok": False,
                                    "captcha_blocked": True,
                                    "engine": _eng,
                                    "url": final_u,
                                    "title": title,
                                    "pages": [],
                                }
                            partial_captcha_url = final_u
                            break
                        emit_trace_step(
                            "browser",
                            "core/browser.py:BrowserProfileManager.surf_and_extract",
                            f"Surfed page {len(pages_out) + 1}: {final_u}",
                            why="Extracted rendered DOM text & clickable refs",
                            details={"url": final_u, "title": title, "chars": len(text), "refs": len(snap.get("refs") or []), "engine": _eng},
                        )
                        pages_out.append({
                            "url": final_u,
                            "title": title,
                            "text": text,
                            "refs": snap.get("refs") or [],
                        })

                        if len(pages_out) >= max_pages:
                            break
                        scored_links: list[tuple[int, str]] = []
                        cur_host = (urlparse(final_u).hostname or "").lower()
                        for ref in (snap.get("refs") or []):
                            if ref.get("tag") != "a":
                                continue
                            raw_href = str(ref.get("href") or "").strip()
                            if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:")):
                                continue
                            cand_u = urljoin(final_u, raw_href)
                            try:
                                safe_cand = validate_public_url(cand_u)
                            except (PermissionError, ValueError):
                                continue
                            if safe_cand.lower().rstrip("/") in visited or safe_cand in queue:
                                continue
                            lbl = str(ref.get("label") or "").lower()
                            score = sum(2 for tok in q_terms if tok in lbl or tok in safe_cand.lower())
                            if (urlparse(safe_cand).hostname or "").lower() == cur_host:
                                score += 1
                            scored_links.append((score, safe_cand))
                        scored_links.sort(key=lambda pair: pair[0], reverse=True)
                        for _, link_u in scored_links[:2]:
                            queue.append(link_u)

                    with suppress(Exception):
                        self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": bool(pages_out),
                        "captcha_blocked": False,
                        "partial_captcha_url": partial_captcha_url,
                        "engine": _eng,
                        "url": pages_out[0]["url"] if pages_out else start_url,
                        "title": pages_out[0]["title"] if pages_out else "",
                        "pages": pages_out,
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def _run_with_browser(self, fn: Any, *, headless: bool = True) -> Any:
        """Run fn(browser, engine) in warm headless pool or in a dedicated visible browser session."""
        if headless:
            return self._run_with_headless_browser(fn)
        from playwright.sync_api import sync_playwright
        engine = self._get_automated_engine()
        with sync_playwright() as p:
            try:
                browser = self._launch_engine_browser(p, engine, headless=False)
                active_engine = engine
            except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
                logger.debug("Playwright engine %s launch failed: %s", engine, exc)
                if engine == "firefox":
                    active_engine = "chromium"
                    self._fallback_engine = "chromium"
                    browser = self._launch_engine_browser(p, "chromium", headless=False)
                else:
                    raise
            try:
                return fn(browser, active_engine)
            finally:
                with suppress(Exception):
                    browser.close()

    @staticmethod
    def _resolve_target_locator(page: Any, step: dict[str, Any]) -> tuple[Any, str]:
        ref = str(step.get("ref") or "").strip()
        sel = str(step.get("selector") or "").strip()
        lbl = str(step.get("label") or step.get("name") or "").strip()
        txt = str(step.get("text") or "").strip()
        if ref:
            return page.locator(f'[data-baxx-ref="{ref}"]').first, ref
        if sel:
            return page.locator(sel).first, sel
        if lbl:
            return page.get_by_label(lbl, exact=False).first, lbl
        if txt:
            return page.get_by_text(txt, exact=False).first, txt
        return None, ""

    def _execute_action_steps(
        self,
        page: Any,
        steps: list[dict[str, Any]],
        *,
        allow_local_ports: set[int] | None = None,
        allow_submit: bool = False,
        timeout_ms: int = 18000,
        ref_map: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        executed: list[dict[str, Any]] = []
        rmap = ref_map or {}
        for step in steps:
            if not isinstance(step, dict):
                continue
            act = str(step.get("action") or "").strip().lower()
            ref = str(step.get("ref") or "").strip()
            sel = str(step.get("selector") or "").strip()
            txt = str(step.get("text") or step.get("label") or step.get("name") or "").strip()
            ref_info = rmap.get(ref) or {}
            meta_hay = " ".join([
                act,
                sel,
                txt,
                str(ref_info.get("type") or ""),
                str(ref_info.get("label") or ""),
                str(ref_info.get("href") or ""),
                str(ref_info.get("role") or ""),
            ])

            if act == "goto":
                target_u = str(step.get("url") or "").strip()
                tp = urlparse(target_u)
                th = (tp.hostname or "").lower()
                tport = tp.port or (443 if tp.scheme == "https" else 80)
                if not (th in ("127.0.0.1", "localhost") and allow_local_ports and tport in allow_local_ports):
                    target_u = validate_public_url(target_u)
                page.goto(target_u, wait_until="domcontentloaded", timeout=timeout_ms)
                with suppress(Exception):
                    page.wait_for_load_state("networkidle", timeout=2500)
                executed.append({"action": "goto", "url": target_u})
            elif act == "fill":
                loc, target_desc = self._resolve_target_locator(page, step)
                val = str(step.get("value") or "")
                if loc is not None:
                    try:
                        loc.fill(val)
                        executed.append({"action": "fill", "target": target_desc})
                    except Exception as exc:
                        if "not an <input>" in str(exc) or "not editable" in str(exc).lower():
                            executed.append({"action": "fill_skipped", "target": target_desc, "reason": "non_editable_element"})
                        else:
                            raise
            elif act == "select":
                loc, target_desc = self._resolve_target_locator(page, step)
                val = str(step.get("value") or "")
                if loc is not None:
                    loc.select_option(val)
                    executed.append({"action": "select", "target": target_desc})
            elif act == "check":
                loc, target_desc = self._resolve_target_locator(page, step)
                if loc is not None:
                    loc.check()
                    executed.append({"action": "check", "target": target_desc})
            elif act == "press_enter":
                loc, target_desc = self._resolve_target_locator(page, step)
                if loc is not None:
                    loc.press("Enter")
                elif hasattr(page, "keyboard"):
                    page.keyboard.press("Enter")
                with suppress(Exception):
                    page.wait_for_load_state("networkidle", timeout=2500)
                executed.append({"action": "press_enter", "target": target_desc or "Enter"})
            elif act == "scroll":
                direction = str(step.get("direction") or "down").strip().lower()
                delta = -650 if direction == "up" else 650
                with suppress(Exception):
                    page.evaluate(f"() => window.scrollBy(0, {delta})")
                executed.append({"action": "scroll", "direction": direction})
            elif act in ("click", "submit"):
                is_submit_target = (
                    act == "submit"
                    or str(ref_info.get("type") or "").lower() == "submit"
                    or bool(_SENSITIVE_ACTION_RE.search(meta_hay))
                )
                if is_submit_target and not allow_submit:
                    cur_u = ""
                    with suppress(Exception):
                        cur_u = str(page.url or "")
                    target_desc = txt or sel or str(ref_info.get("label") or "") or ref or act
                    raise BrowserApprovalNeededError(
                        f"Form submission / sensitive action ({target_desc}) blocked unless confirmed via ToolGate.",
                        url=cur_u,
                        action_summary=f"{act}:{target_desc}",
                    )
                loc, target_desc = self._resolve_target_locator(page, step)
                if loc is not None:
                    loc.click(timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=3000)
                    executed.append({"action": act, "target": target_desc})
        return executed

    def run_actions(
        self,
        url: str,
        actions: list[dict[str, Any]],
        *,
        allow_local_ports: set[int] | None = None,
        allow_submit: bool = False,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        """Execute bounded, SSRF-checked Playwright steps (click/fill/select/check; submit gated)."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (host in ("127.0.0.1", "localhost") and allow_local_ports and port in allow_local_ports):
            url = validate_public_url(url)

        steps = list(actions or [])[:8]
        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.run_actions",
                f"Interactive {engine} browser session at {url} ({len(steps)} action(s))",
                why="Executing explicit multi-step browser actions in isolated warm profile",
                details={"url": url, "actions_count": len(steps), "allow_submit": allow_submit, "engine": engine},
            )
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=3500)

                    pre_snap = self._extract_dom_snapshot(page, max_elements=50)
                    ref_map = {
                        str(r.get("ref")): r
                        for r in (pre_snap.get("refs") or [])
                        if isinstance(r, dict) and r.get("ref")
                    }
                    executed = self._execute_action_steps(
                        page,
                        steps,
                        allow_local_ports=allow_local_ports,
                        allow_submit=allow_submit,
                        timeout_ms=timeout_ms,
                        ref_map=ref_map,
                    )

                    snap = self._extract_dom_snapshot(page, max_elements=50)
                    captcha = self._has_captcha_gate(snap.get("title", ""), snap.get("text", ""))
                    if not captcha:
                        with suppress(Exception):
                            self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": not captcha,
                        "captcha_blocked": captcha,
                        "engine": _eng,
                        "url": snap.get("url", url),
                        "title": snap.get("title", ""),
                        "text": snap.get("text", ""),
                        "markdown": snap.get("markdown", snap.get("text", "")),
                        "refs": snap.get("refs") or [],
                        "steps_executed": executed,
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def run_interactive_session(
        self,
        url: str,
        step_planner_cb: Any,
        *,
        max_steps: int = 5,
        allow_local_ports: set[int] | None = None,
        allow_submit: bool = False,
        headless: bool | None = None,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        """Run a stateful single-session Comet-Lite observe -> batch-act loop inside Playwright."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (host in ("127.0.0.1", "localhost") and allow_local_ports and port in allow_local_ports):
            url = validate_public_url(url)

        capped_steps = max(1, min(int(max_steps or 5), 6))
        use_headless, vis_reason = self.should_use_headless_browser(explicit_headless=headless)

        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.run_interactive_session",
                f"Starting Comet-Lite {engine} session at {url} (headless={use_headless}, reason={vis_reason})",
                why="Running stateful interactive DOM-ref loop locally in isolated browser profile",
                details={"url": url, "max_steps": capped_steps, "headless": use_headless, "visibility_reason": vis_reason, "engine": engine},
            )
            state_before = self._load_effective_storage_state()
            authenticated_session = bool(state_before and (state_before.get("cookies") or []))

            def _task(browser: Any, active_engine: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                pages_collected: list[dict[str, Any]] = []
                seen_page_keys: set[str] = set()
                steps_log: list[dict[str, Any]] = []
                prev_hash = ""
                stall_count = 0
                stopped_reason = "completed"
                approval_detail = ""
                approval_url = ""
                captcha_url = ""
                captcha_title = ""

                try:
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=3500)

                    for step_idx in range(1, capped_steps + 1):
                        t_step = time.perf_counter()
                        snap = self._extract_dom_snapshot(page, max_elements=45)
                        cur_u = str(snap.get("url") or url)
                        title = str(snap.get("title") or "")
                        text = str(snap.get("text") or "")
                        dom_hash = str(snap.get("dom_hash") or "")

                        if self._has_captcha_gate(title, text):
                            captcha_url = cur_u
                            captcha_title = title
                            stopped_reason = "captcha_blocked"
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.run_interactive_session",
                                f"Step {step_idx}/{capped_steps}: CAPTCHA gate at {cur_u}",
                                why="Pausing Comet-Lite loop for manual human verification",
                                details={"step": step_idx, "url": cur_u, "title": title, "engine": active_engine},
                            )
                            break

                        page_key = f"{cur_u}|{dom_hash}"
                        if page_key not in seen_page_keys and text.strip():
                            seen_page_keys.add(page_key)
                            pages_collected.append({
                                "url": cur_u,
                                "title": title,
                                "text": str(snap.get("markdown") or text),
                                "refs": snap.get("refs") or [],
                            })

                        if steps_log and prev_hash and dom_hash == prev_hash:
                            stall_count += 1
                            if stall_count >= 2:
                                stopped_reason = "stall_detected"
                                emit_trace_step(
                                    "browser",
                                    "core/browser.py:BrowserProfileManager.run_interactive_session",
                                    f"Step {step_idx}/{capped_steps}: DOM unchanged for 2 attempts at {cur_u}; stopping cleanly",
                                    why="Loop/stall guard prevented redundant clicks",
                                    details={"step": step_idx, "url": cur_u, "stall_count": stall_count},
                                )
                                break
                        elif prev_hash and dom_hash != prev_hash:
                            stall_count = 0
                        prev_hash = dom_hash

                        plan = step_planner_cb(step_idx, snap, steps_log) or {}
                        actions = list(plan.get("actions") or [])[:3]
                        done = bool(plan.get("done")) or not actions
                        reason = str(plan.get("reason") or "")
                        ref_map = {
                            str(r.get("ref")): r
                            for r in (snap.get("refs") or [])
                            if isinstance(r, dict) and r.get("ref")
                        }

                        if done:
                            stopped_reason = str(plan.get("reason") or "goal_satisfied")
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.run_interactive_session",
                                f"Step {step_idx}/{capped_steps}: Finished browsing at {cur_u}",
                                why=reason or "Planner indicated extracted content satisfies the goal",
                                details={
                                    "step": step_idx,
                                    "url": cur_u,
                                    "refs_count": len(ref_map),
                                    "duration_ms": round((time.perf_counter() - t_step) * 1000.0, 1),
                                },
                            )
                            break

                        try:
                            executed = self._execute_action_steps(
                                page,
                                actions,
                                allow_local_ports=allow_local_ports,
                                allow_submit=allow_submit,
                                timeout_ms=timeout_ms,
                                ref_map=ref_map,
                            )
                        except BrowserApprovalNeededError as exc:
                            stopped_reason = "approval_needed"
                            approval_detail = exc.action_summary
                            approval_url = exc.url or cur_u
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.run_interactive_session",
                                f"Step {step_idx}/{capped_steps}: Paused on confirmation gate ({approval_detail})",
                                why="Submit/login/purchase actions require explicit user approval",
                                details={"step": step_idx, "url": approval_url, "action": approval_detail},
                            )
                            break

                        step_rec = {
                            "step": step_idx,
                            "url": cur_u,
                            "actions": executed,
                            "reason": reason,
                            "stall_count": stall_count,
                            "duration_ms": round((time.perf_counter() - t_step) * 1000.0, 1),
                        }
                        steps_log.append(step_rec)
                        emit_trace_step(
                            "browser",
                            "core/browser.py:BrowserProfileManager.run_interactive_session",
                            f"Step {step_idx}/{capped_steps}: Executed {len(executed)} action(s) at {cur_u}",
                            why=reason or "Advancing interactive Comet-Lite browser session",
                            details={**step_rec, "refs_count": len(ref_map), "headless": use_headless},
                        )

                        if step_idx == capped_steps:
                            # Capture post-action final page snapshot before finishing
                            final_snap = self._extract_dom_snapshot(page, max_elements=45)
                            fin_u = str(final_snap.get("url") or cur_u)
                            fin_t = str(final_snap.get("title") or "")
                            fin_txt = str(final_snap.get("text") or "")
                            fin_hash = str(final_snap.get("dom_hash") or "")
                            if self._has_captcha_gate(fin_t, fin_txt):
                                captcha_url = fin_u
                                captcha_title = fin_t
                                stopped_reason = "captcha_blocked"
                            else:
                                fin_key = f"{fin_u}|{fin_hash}"
                                if fin_key not in seen_page_keys and fin_txt.strip():
                                    pages_collected.append({
                                        "url": fin_u,
                                        "title": fin_t,
                                        "text": str(final_snap.get("markdown") or fin_txt),
                                        "refs": final_snap.get("refs") or [],
                                    })
                                stopped_reason = "max_steps_reached"

                    if not captcha_url:
                        with suppress(Exception):
                            self._save_effective_storage_state(context.storage_state())

                    last_pg = pages_collected[-1] if pages_collected else {"url": url, "title": "", "text": ""}
                    return {
                        "ok": (not captcha_url) and (stopped_reason != "approval_needed") and bool(pages_collected),
                        "captcha_blocked": bool(captcha_url),
                        "captcha_url": captcha_url,
                        "captcha_title": captcha_title,
                        "approval_needed": stopped_reason == "approval_needed",
                        "approval_detail": approval_detail,
                        "approval_url": approval_url,
                        "engine": active_engine,
                        "headless": use_headless,
                        "visibility_reason": vis_reason,
                        "authenticated_session": authenticated_session,
                        "url": last_pg.get("url", url),
                        "title": last_pg.get("title", ""),
                        "pages": pages_collected,
                        "steps_log": steps_log,
                        "stopped_reason": stopped_reason,
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_browser(_task, headless=use_headless)

    def open_captcha_in_ai_profile(self, url: str) -> dict[str, Any]:
        """Open the CAPTCHA URL in a visible window of the SAME Playwright engine used for automation so human verification cookies carry over."""
        target = validate_public_url(url)
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if not has_display:
            return {"ok": False, "opened": False, "url": target, "reason": "No graphical DISPLAY available."}

        bw = detect_playwright_browser()
        engine = self._get_automated_engine()
        has_pw_bin = bool((bw.get("playwright_engines") or {}).get(engine))
        if not bw.get("playwright_installed") or not has_pw_bin:
            return self.open_url_in_ai_profile(target)

        if self._captcha_stop_ev is not None:
            self._captcha_stop_ev.set()
        stop_ev = threading.Event()
        self._captcha_stop_ev = stop_ev
        self._captcha_last_url = target
        mgr = self

        def _visible_verify_worker() -> None:
            from playwright.sync_api import sync_playwright
            state_before = mgr._load_effective_storage_state()
            with suppress(Exception):
                with sync_playwright() as p:
                    browser = mgr._launch_engine_browser(p, engine, headless=False)
                    try:
                        ctx_kw = {"storage_state": state_before} if state_before else {}
                        context = browser.new_context(**ctx_kw)
                        mgr._attach_ssrf_guard(context)
                        page = context.new_page()
                        page.goto(target, wait_until="domcontentloaded", timeout=30000)
                        deadline = time.monotonic() + 300.0
                        while time.monotonic() < deadline and not stop_ev.is_set() and not page.is_closed():
                            with suppress(Exception):
                                mgr._save_effective_storage_state(context.storage_state())
                            time.sleep(0.8)
                        with suppress(Exception):
                            mgr._save_effective_storage_state(context.storage_state())
                    finally:
                        with suppress(Exception):
                            browser.close()

        th = threading.Thread(target=_visible_verify_worker, name="baxx-captcha-verify", daemon=True)
        th.start()
        self._captcha_thread = th
        return {
            "ok": True,
            "opened": True,
            "engine": engine,
            "url": target,
            "note": f"Opened {target} in a visible Playwright {engine} window for you to solve manually.",
        }

    def complete_captcha_session(self) -> dict[str, Any]:
        """Close the visible verification window cleanly after capturing updated cookies into RAM/SecretVault."""
        if self._captcha_stop_ev is not None:
            self._captcha_stop_ev.set()
        if self._captcha_thread is not None and self._captcha_thread.is_alive():
            self._captcha_thread.join(timeout=3.0)
        self._captcha_thread = None
        cookies = len((self._session_storage_state or {}).get("cookies") or [])
        return {"ok": True, "captured_cookies": cookies, "engine": self._get_automated_engine()}
