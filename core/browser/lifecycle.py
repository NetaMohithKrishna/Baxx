"""Playwright warm-worker lifecycle, SSRF route guard, and AI profile window helpers."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.integration.security import validate_public_url

from .models import detect_playwright_browser

logger = logging.getLogger(__name__)


def _browser_pkg():
    import core.browser as pkg
    return pkg


class _LifecycleMixin:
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
        bw = _browser_pkg().detect_playwright_browser()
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
        bw = _browser_pkg().detect_playwright_browser()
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
        bw = _browser_pkg().detect_playwright_browser()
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

        bw = _browser_pkg().detect_playwright_browser()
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

        proc = _browser_pkg().subprocess.Popen(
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
        bw = _browser_pkg().detect_playwright_browser()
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
            bw = _browser_pkg().detect_playwright_browser()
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

    def open_captcha_in_ai_profile(self, url: str) -> dict[str, Any]:
        """Open the CAPTCHA URL in a visible window of the SAME Playwright engine used for automation so human verification cookies carry over."""
        target = validate_public_url(url)
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if not has_display:
            return {"ok": False, "opened": False, "url": target, "reason": "No graphical DISPLAY available."}

        bw = _browser_pkg().detect_playwright_browser()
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
