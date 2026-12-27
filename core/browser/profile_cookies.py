"""Profile isolation, Firefox AI profile setup, cookie sync, and resource-aware watch mode."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .models import (
    BROWSER_STATE_VAULT_KEY,
    DEFAULT_BROWSER_PROFILE_DIR,
    _LOCAL_COOKIE_HOSTS,
    _MOZ_COOKIES_DDL,
    detect_playwright_browser,
)

logger = logging.getLogger(__name__)


def _browser_pkg():
    import core.browser as pkg
    return pkg


class _ProfileCookiesMixin:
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
        bw = _browser_pkg().detect_playwright_browser()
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
        mem_mb = _browser_pkg()._read_mem_available_mb()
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
