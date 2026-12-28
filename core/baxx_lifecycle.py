"""Lifecycle helpers (UI teardown, startup, REPL loop, shutdown) for Baxx."""

from __future__ import annotations

import logging
import os

from core.output import emit

logger = logging.getLogger(__name__)


def close_ui_server(self, quiet: bool = False) -> None:
    bproc = getattr(self, "_ui_browser_proc", None)
    if bproc is not None:
        try:
            bproc.terminate()
            bproc.wait(timeout=3)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            try:
                bproc.kill()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in baxx.py: %s", exc)
        self._ui_browser_proc = None
    tproc = getattr(self, "_ui_tunnel_proc", None)
    if tproc is not None:
        try:
            tproc.terminate()
            tproc.wait(timeout=3)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            try:
                tproc.kill()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in baxx.py: %s", exc)
        self._ui_tunnel_proc = None
        self._ui_remote_url = None
    srv = getattr(self, "_ui_server", None)
    if srv is not None:
        ui_app = getattr(srv, "_baxx_ui_app", None)
        if ui_app is not None:
            try:
                ui_app._closed.set()
                ui_app.notify_change()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in baxx.py: %s", exc)
        try:
            srv.shutdown()
            srv.server_close()
        except Exception as exc:
            if not quiet:
                emit(f"UI server shutdown error: {exc}")
        self._ui_server = None
        self._ui_url = None
        self._ui_keep = False
        if not quiet:
            emit("[UI] Closed local Web UI (port freed).")


def start_baxx(
    self,
    *,
    startup_mode: str = "prompt",
    resume_chat_id: str | None = None,
    initial_prompt: str | None = None,
    remote_control: bool = False,
):
    import atexit
    import signal

    atexit.register(self._close_ui_server, True)

    def _term_handler(signum, frame):
        self.running = False
        self._close_ui_server(quiet=True)
        raise KeyboardInterrupt

    for sig_name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _term_handler)
            except (OSError, ValueError):
                pass

    from core.cli_theme import render_startup_banner; from core.output import emit; emit(render_startup_banner(self))

    try:
        from core.nlu.reranker import warmup_reranker
        warmup_reranker(background=True, quiet=True)
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in baxx.py: %s", exc)

    try:
        from core.compute.resource_mode import prompt_resource_mode_cli
        prompt_resource_mode_cli()
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in baxx.py: %s", exc)

    self._apply_startup_chat(startup_mode=startup_mode, resume_chat_id=resume_chat_id)
    self.running = True

    if remote_control:
        from core.subsystem_commands import handle_subsystem_command
        handle_subsystem_command(self, "/ui remote")

    if initial_prompt:
        self.handle(initial_prompt)

    try:
        self.loop()

    except KeyboardInterrupt:
        emit()

    finally:
        self.shutdown()


def loop_baxx(self):

    self._configure_tty_readline()

    while self.running:

        try:
            user_input = self._read_repl_input()

        except EOFError:
            break

        except KeyboardInterrupt:
            emit()
            break

        if not user_input:
            continue

        if user_input.lower() in (
            "/exit",
            "/quit",
            "/q",
        ):
            break

        try: self.handle(user_input)
        except KeyboardInterrupt:
            from core.cli_theme import badge; from core.output import emit
            self._pending_continuation = None; emit(f"\n{badge('warn')} Cancelled current turn."); continue
        from core.terminal_popup import handle_cli_popups
        handle_cli_popups(self)


def shutdown_baxx(self):

    if getattr(self, "trace_bus", None) is not None:
        try:
            self.trace_bus.close()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    if getattr(self, "secret_vault", None) is not None and self.secret_vault.is_unlocked():
        if getattr(self, "browser_manager", None) is not None:
            try:
                self.browser_manager.sync_ui_cookies_to_vault()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in baxx.py: %s", exc)
    if getattr(self, "browser_manager", None) is not None and hasattr(self.browser_manager, "close"):
        try:
            self.browser_manager.close()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    if getattr(self, "secret_vault", None) is not None:
        try:
            self.secret_vault.lock()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    self._close_ui_server(quiet=True)

    try:
        if hasattr(self, "mcp_manager") and self.mcp_manager:
            self.mcp_manager.close_all()
    except Exception as exc:
        emit(f"MCP shutdown error: {exc}")

    try:

        self.runtime.stop()

    except Exception as exc:

        emit(
            f"Runtime shutdown error: {exc}"
        )

    self.running = False

    emit(
        "Baxx stopped."
    )


def build_trace_profile_snapshot(self) -> dict:
    """Assemble non-secret active profile/system state for live trace & saved docs."""
    from core.browser import detect_playwright_browser
    persona_mgr = getattr(self, "persona", None)
    persona_dict = {}
    if persona_mgr is not None and getattr(persona_mgr, "state", None) is not None:
        st = persona_mgr.state
        persona_dict = {
            "tone": getattr(st, "tone", ""),
            "mood": getattr(st, "mood", ""),
            "expressiveness": getattr(st, "expressiveness", ""),
            "use_emojis": getattr(st, "use_emojis", True),
        }
    mcp_count = len(self.mcp_manager.list_servers()) if getattr(self, "mcp_manager", None) else 0
    enabled_apis = 0
    if getattr(self, "web_api_manager", None) is not None:
        try:
            enabled_apis = sum(1 for a in self.web_api_manager.list_apis() if a.get("enabled"))
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    try:
        bw = detect_playwright_browser()
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
        bw = {}
    bm = getattr(self, "browser_manager", None)
    watch_mode = str(getattr(bm, "_watch_mode", "auto") or "auto") if bm is not None else "auto"
    eff_headless = True
    if bm is not None and callable(getattr(bm, "should_use_headless_browser", None)):
        try:
            eff_headless, _ = bm.should_use_headless_browser()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    return {
        "privacy_level": os.environ.get("BAXX_PRIVACY_LEVEL", "local_only"),
        "persona": persona_dict,
        "browser_ready": bool(bw.get("ready")),
        "preferred_engine": str(getattr(bm, "_fallback_engine", "") or bw.get("preferred_engine") or "chromium") if bm is not None else str(bw.get("preferred_engine") or "chromium"),
        "watch_mode": watch_mode,
        "effective_headless": bool(eff_headless),
        "ui_browser": bw.get("ui_browser") or "",
        "mcp_count": mcp_count,
        "enabled_apis_count": enabled_apis,
    }
