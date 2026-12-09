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

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.config import BASE_DIR
from core.integration.security import validate_public_url

DEFAULT_BROWSER_PROFILE_DIR = BASE_DIR / "data" / "browser_profile"
BROWSER_STATE_VAULT_KEY = "browser_profile_state"

_CAPTCHA_MARKERS = (
    "verify you are human",
    "cf-turnstile",
    "g-recaptcha",
    "hcaptcha",
    "captcha",
    "checking your browser before accessing",
)


def detect_playwright_browser() -> dict[str, Any]:
    """Detect whether Playwright Python bindings & a browser binary exist locally."""
    try:
        import playwright  # noqa: F401
        pkg_ok = True
    except ImportError:
        pkg_ok = False

    cache_root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or (Path.home() / ".cache" / "ms-playwright"))
    cached_bins: list[str] = []
    if cache_root.is_dir():
        for pat in ("chromium*/chrome-linux*/chrome", "chromium_headless_shell*/chrome-headless-shell*/chrome-headless-shell"):
            cached_bins.extend(str(p) for p in cache_root.glob(pat) if p.is_file())

    sys_bins = [
        p for p in (
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
            shutil.which("google-chrome"),
            shutil.which("firefox"),
        )
        if p
    ]
    ui_browser = None
    for cand in cached_bins + sys_bins:
        if cand and Path(cand).is_file():
            ui_browser = cand
            break
    return {
        "playwright_installed": pkg_ok,
        "playwright_browsers": cached_bins,
        "system_browsers": sys_bins,
        "ui_browser": ui_browser,
        "ready": bool(pkg_ok and (cached_bins or any("chrom" in b.lower() for b in sys_bins))),
        "ui_ready": bool(ui_browser),
    }


class BrowserProfileManager:
    """Isolated dedicated browser profile + SecretVault-encrypted cookie storage."""

    def __init__(
        self,
        profile_dir: str | Path | None = None,
        *,
        secret_vault: Any = None,
    ) -> None:
        env_dir = os.environ.get("BAXX_BROWSER_PROFILE_DIR", "").strip()
        self.profile_dir = Path(profile_dir) if profile_dir else (Path(env_dir) if env_dir else DEFAULT_BROWSER_PROFILE_DIR)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.profile_dir.chmod(0o700)
        except OSError:
            pass
        self.secret_vault = secret_vault
        self._lock = threading.RLock()
        self._runtime_state_file = self.profile_dir / ".active_storage_state.json"

    def _is_profile_locked(self) -> bool:
        for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket", ".parentlock", "lock"):
            if (self.profile_dir / lock_name).exists():
                return True
        return False

    def status(self) -> dict[str, Any]:
        bw = detect_playwright_browser()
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
        return {
            "profile_dir": str(self.profile_dir),
            "profile_in_use": self._is_profile_locked(),
            "vault_unlocked": vault_unlocked,
            "has_encrypted_session": has_saved_cookies,
            "cookie_count": cookie_count,
            "origin_count": origin_count,
            **bw,
        }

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
        if not bw["playwright_browsers"]:
            for exe in bw["system_browsers"]:
                if "chrom" in exe.lower():
                    kwargs["executable_path"] = exe
                    break
        return kwargs

    @staticmethod
    def _require_ready_browser() -> None:
        bw = detect_playwright_browser()
        if not bw["playwright_installed"]:
            raise RuntimeError("Playwright Python package is not installed in this environment.")
        if not bw["ready"]:
            raise RuntimeError(
                "No Chromium browser binary found for Playwright. Run `.venv-trial/bin/playwright install chromium` first."
            )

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
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return None, None, "no graphical display (DISPLAY/WAYLAND_DISPLAY unset)"

        bw = detect_playwright_browser()
        exe = bw.get("ui_browser")
        if not exe:
            return None, None, "no Chromium or Firefox binary found for AI profile launch"

        target_url = url.rstrip("/") + "/"
        if launch_token:
            target_url = f"{target_url}?ui_token={launch_token}"

        low_exe = Path(exe).name.lower()
        if "firefox" in low_exe:
            prof = (self.profile_dir / "ui_firefox").resolve()
            prof.mkdir(parents=True, exist_ok=True)
            try:
                prof.chmod(0o700)
            except OSError:
                pass
            cmd = [exe, "--no-remote", "-profile", str(prof), "--new-window", target_url]
            engine = "firefox"
        else:
            prof = (self.profile_dir / "ui_chromium").resolve()
            prof.mkdir(parents=True, exist_ok=True)
            try:
                prof.chmod(0o700)
            except OSError:
                pass
            cmd = [
                exe,
                f"--user-data-dir={prof}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                f"--app={target_url}",
            ]
            engine = "chromium"

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return proc, f"{engine}:{prof}", None

    def open_login_session(self, url: str = "https://github.com", *, wait_seconds: float = 180.0) -> dict[str, Any]:
        """Launch visible dedicated Baxx browser window so user can log in manually, then encrypt cookies into SecretVault."""
        target = validate_public_url(url)
        with self._lock:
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
                    except Exception:
                        break
                    time.sleep(0.5)
                if state_snap is None:
                    try:
                        state_snap = context.storage_state()
                    except Exception:
                        state_snap = None
                try:
                    browser.close()
                except Exception:
                    pass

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
    def _extract_dom_snapshot(page: Any, max_elements: int = 45) -> dict[str, Any]:
        return page.evaluate(
            """(limit) => {
              const title = document.title || "";
              const url = window.location.href || "";
              const bodyText = (document.body ? document.body.innerText : "") || "";
              const selectors = "a[href], button, input, select, textarea, [role='button']";
              const nodes = Array.from(document.querySelectorAll(selectors));
              const refs = [];
              let idx = 0;
              for (const el of nodes) {
                if (refs.length >= limit) break;
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) continue;
                idx += 1;
                const tag = el.tagName.toLowerCase();
                const type = el.getAttribute("type") || "";
                const aria = el.getAttribute("aria-label") || el.getAttribute("placeholder") || "";
                const label = (el.innerText || el.value || aria || "").replace(/\\s+/g, " ").trim().slice(0, 70);
                const href = tag === "a" ? (el.getAttribute("href") || "").slice(0, 120) : "";
                refs.push({
                  ref: "e" + idx,
                  tag,
                  type,
                  label,
                  href,
                });
              }
              return { title, url, text: bodyText.slice(0, 4500), refs };
            }""",
            max_elements,
        )

    @staticmethod
    def _has_captcha_gate(title: str, text: str) -> bool:
        hay = (title + " " + text[:1500]).lower()
        return any(m in hay for m in _CAPTCHA_MARKERS)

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
            from playwright.sync_api import sync_playwright

            state_before = self._load_storage_state_from_vault()
            with sync_playwright() as p:
                browser = p.chromium.launch(**self._chromium_launch_kwargs(headless=True))
                try:
                    ctx_kw: dict[str, Any] = {}
                    if state_before:
                        ctx_kw["storage_state"] = state_before
                    context = browser.new_context(**ctx_kw)
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    try:
                        page.wait_for_load_state("networkidle", timeout=4000)
                    except Exception:
                        pass
                    snap = self._extract_dom_snapshot(page)
                    captcha = self._has_captcha_gate(snap.get("title", ""), snap.get("text", ""))
                    if not captcha and self.secret_vault is not None and self.secret_vault.is_unlocked():
                        try:
                            self._save_storage_state_to_vault(context.storage_state())
                        except Exception:
                            pass
                    return {
                        "ok": not captcha,
                        "captcha_blocked": captcha,
                        "title": snap.get("title", ""),
                        "url": snap.get("url", url),
                        "text": snap.get("text", ""),
                        "refs": snap.get("refs", []),
                    }
                finally:
                    browser.close()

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
            from playwright.sync_api import sync_playwright

            state_before = self._load_storage_state_from_vault()
            with sync_playwright() as p:
                browser = p.chromium.launch(**self._chromium_launch_kwargs(headless=True))
                try:
                    ctx_kw = {"storage_state": state_before} if state_before else {}
                    context = browser.new_context(**ctx_kw)
                    self._attach_ssrf_guard(context)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    snap_pre = self._extract_dom_snapshot(page)
                    if self._has_captcha_gate(snap_pre.get("title", ""), snap_pre.get("text", "")):
                        return {"ok": False, "captcha_blocked": True, "url": page.url, "message": "Human verification/CAPTCHA required."}

                    user_loc = page.locator("input[type='email'], input[type='text'], input[name*='user' i], input[name*='login' i]").first
                    pwd_loc = page.locator("input[type='password']").first
                    user_loc.fill(username, timeout=5000)
                    pwd_loc.fill(password, timeout=5000)
                    pwd_loc.press("Enter")
                    try:
                        page.wait_for_load_state("networkidle", timeout=6000)
                    except Exception:
                        pass
                    snap_post = self._extract_dom_snapshot(page)
                    captcha_post = self._has_captcha_gate(snap_post.get("title", ""), snap_post.get("text", ""))
                    if not captcha_post:
                        self._save_storage_state_to_vault(context.storage_state())
                    return {
                        "ok": not captcha_post,
                        "captcha_blocked": captcha_post,
                        "url": snap_post.get("url", page.url),
                        "title": snap_post.get("title", ""),
                    }
                finally:
                    browser.close()
