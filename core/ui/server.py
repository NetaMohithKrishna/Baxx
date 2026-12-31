"""Local-only (127.0.0.1) HTTP server & REST API facade for Baxx Web UI."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from core.integration.security import redact_secrets

from .app_state import BaxxUIApp
from .chat_turn import run_chat_turn
from .handler_helpers import _HandlerHelpersMixin
from .http_helpers import (
    MAX_UPLOAD_BYTES,
    _AI_PROFILE_COOKIE_NAME,
    _REMOTE_COOKIE_NAME,
    _REMOTE_LOGIN_HTML,
    _extract_baxx_reply,
    _parse_multipart,
)
from .tunnel import (
    _TRYCLOUDFLARE_RE,
    _launch_cloudflared_once,
    _wait_tunnel_dns_ready,
    find_cloudflared_binary,
    start_quick_tunnel,
)

logger = logging.getLogger(__name__)

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"
STATIC_INSPECTOR = Path(__file__).resolve().parent / "static" / "inspector.html"


class _BaxxHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


def make_handler(app: BaxxUIApp) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to `app`."""
    _bound_app = app

    class Handler(_HandlerHelpersMixin, BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        app = _bound_app

        def _run_chat_turn(
            self,
            msg: str,
            approved_once: set[str],
            emit: Any = None,
            attached_docs: list[str] | None = None,
        ) -> dict[str, Any]:
            return run_chat_turn(self, app, msg, approved_once, emit=emit, attached_docs=attached_docs)

        def do_GET(self) -> None:
            if not self._check_local_host():
                return
            app.touch()
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                if path == "/favicon.ico":
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self._send_security_headers()
                    self.end_headers()
                    return

                static_map = {"/static/styles.css": ("styles.css", "text/css; charset=utf-8"), "/static/polish.css": ("polish.css", "text/css; charset=utf-8"), "/static/jarvis_artifacts.css": ("jarvis_artifacts.css", "text/css; charset=utf-8"), "/static/app.js": ("app.js", "application/javascript; charset=utf-8"), "/static/polish.js": ("polish.js", "application/javascript; charset=utf-8"), "/static/jarvis_artifacts.js": ("jarvis_artifacts.js", "application/javascript; charset=utf-8"), "/static/baxx-logo.jpg": ("baxx-logo.jpg", "image/jpeg"), "/static/baxx-core-icon.jpg": ("baxx-core-icon.jpg", "image/jpeg"), "/static/baxx-core-icon.svg": ("baxx-core-icon.svg", "image/svg+xml; charset=utf-8")}
                if path in static_map:
                    fname, ctype = static_map[path]
                    asset_path = STATIC_INDEX.parent / fname
                    if not asset_path.is_file():
                        self._send_json({"error": "Static asset missing"}, HTTPStatus.NOT_FOUND)
                        return
                    body = asset_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path in ("/", "/index.html", "/inspector"):
                    if self._is_remote_request() and not self._is_remote_authenticated():
                        qs = parse_qs(parsed.query)
                        q_tok = (qs.get("token") or [""])[0].strip()
                        if q_tok and app.remote_token and secrets.compare_digest(q_tok, app.remote_token):
                            sid = app.issue_remote_session(self.headers.get("User-Agent") or "")
                            self.send_response(HTTPStatus.FOUND)
                            self.send_header("Set-Cookie", self._remote_cookie_header(sid))
                            self.send_header("Location", path if path == "/inspector" else "/")
                            self._send_security_headers()
                            self.end_headers()
                            return
                        self._send_html(_REMOTE_LOGIN_HTML.encode("utf-8"))
                        return
                    if not self._is_remote_request() and app.ai_profile_only and not self._is_ai_profile_authenticated():
                        qs = parse_qs(parsed.query)
                        ui_tok = (qs.get("ui_token") or [""])[0].strip()
                        if ui_tok and app.ai_profile_token and secrets.compare_digest(ui_tok, app.ai_profile_token):
                            ai_sid = app.issue_ai_profile_session()
                            self.send_response(HTTPStatus.FOUND)
                            self.send_header(
                                "Set-Cookie",
                                f"{_AI_PROFILE_COOKIE_NAME}={ai_sid}; Path=/; HttpOnly; SameSite=Strict",
                            )
                            self.send_header("Location", path if path == "/inspector" else "/")
                            self._send_security_headers()
                            self.end_headers()
                            return
                        blocked_html = (
                            "<!doctype html><html><body style='background:#131316;color:#ececf1;font-family:sans-serif;padding:40px;'>"
                            "<h2>Baxx Web UI Locked to AI Browser Profile</h2>"
                            "<p>Direct access from regular browsers is disabled. Launch Baxx Web UI via <code>/ui</code> or <code>baxx ui</code>.</p>"
                            "</body></html>"
                        ).encode("utf-8")
                        self._send_html(blocked_html, status=HTTPStatus.FORBIDDEN)
                        return
                    asset = STATIC_INSPECTOR if path == "/inspector" else STATIC_INDEX
                    if not asset.is_file():
                        self._send_json({"error": "UI assets missing"}, HTTPStatus.NOT_FOUND)
                        return
                    html_text = asset.read_text(encoding="utf-8")
                    html_text = html_text.replace("__BAXX_CSRF__", app.csrf_token)
                    self._send_html(html_text.encode("utf-8"))
                    return

                if path == "/api/health":
                    is_rem = self._is_remote_request()
                    if is_rem and not self._is_remote_authenticated():
                        self._send_json({
                            "ok": True,
                            "remote_auth_required": True,
                            "remote_standby": bool(app.remote_enabled and len(app.remote_sessions) == 0),
                        })
                        return
                    from core.mcp.client import is_bwrap_available
                    self._send_json({
                        "ok": True,
                        "gate_mode": getattr(app.gate, "mode", "enforce"),
                        "sandbox_mode": os.environ.get("BAXX_MCP_SANDBOX", "auto"),
                        "bwrap_active": is_bwrap_available(),
                        "remote_enabled": app.remote_enabled,
                        "is_remote_client": is_rem,
                        "remote_sessions_count": len(app.remote_sessions),
                        "remote_standby": bool(app.remote_enabled and len(app.remote_sessions) == 0),
                    })
                    return

                if not self._require_remote_auth_if_needed():
                    return

                if path == "/api/traces":
                    qs = parse_qs(urlparse(self.path).query)
                    chat_id = (qs.get("chat_id") or [""])[0].strip()
                    q = (qs.get("q") or [""])[0].strip()
                    try:
                        lim = max(1, min(int((qs.get("limit") or ["80"])[0]), 200))
                    except ValueError:
                        lim = 80
                    self._send_json({
                        "ok": True,
                        "traces_dir": str(app.trace_store.traces_dir),
                        "documents": app.trace_store.list_documents(limit=lim, chat_id=chat_id, q=q),
                        "live": app.trace_bus.snapshot(),
                    })
                    return

                if path == "/api/traces/doc":
                    qs = parse_qs(urlparse(self.path).query)
                    tid = (qs.get("id") or [""])[0].strip()
                    fmt = (qs.get("format") or [""])[0].strip().lower()
                    dl = (qs.get("download") or [""])[0].strip().lower() in ("1", "true", "yes")
                    doc = app.trace_store.get_document(tid)
                    if dl and fmt == "md":
                        raw_b = doc["markdown"].encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/markdown; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw_b)))
                        self.send_header("Content-Disposition", f'attachment; filename="{doc["trace_id"]}.md"')
                        self._send_security_headers()
                        self.end_headers()
                        self.wfile.write(raw_b)
                        return
                    if dl and fmt == "json":
                        raw_b = json.dumps(doc["trace"], indent=2, ensure_ascii=False).encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw_b)))
                        self.send_header("Content-Disposition", f'attachment; filename="{doc["trace_id"]}.json"')
                        self._send_security_headers()
                        self.end_headers()
                        self.wfile.write(raw_b)
                        return
                    self._send_json({"ok": True, **doc})
                    return

                if path == "/api/trace/stream":
                    self._start_sse()
                    tb = app.trace_bus
                    last_seq = -1
                    while not app._closed.is_set():
                        snap = tb.snapshot()
                        cur_seq = int(snap.get("seq", 0))
                        if cur_seq != last_seq:
                            last_seq = cur_seq
                            if not self._send_sse("trace", snap):
                                break
                        else:
                            try:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                break
                        with tb.cond:
                            if tb.seq == last_seq:
                                tb.cond.wait(timeout=1.0)
                    return

                if path == "/api/events":
                    self._start_sse()
                    last_payload = ""
                    while not app._closed.is_set():
                        snap = app.build_live_snapshot()
                        payload_json = json.dumps(snap, sort_keys=True, ensure_ascii=False)
                        if payload_json != last_payload:
                            last_payload = payload_json
                            if not self._send_sse("snapshot", snap):
                                break
                        else:
                            try:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                break
                        with app._event_cond:
                            app._event_cond.wait(timeout=1.5)
                    return

                from core.ui.routes_security_tools import handle_security_tools_get
                if handle_security_tools_get(self, app, path):
                    return

                from core.ui.routes_knowledge_chat import handle_knowledge_chat_get
                if handle_knowledge_chat_get(self, app, path):
                    return

                from core.ui.routes_workbench import handle_workbench_get
                if handle_workbench_get(self, app, path):
                    return

                from core.ui.routes_voice import handle_voice_get
                if handle_voice_get(self, app, path):
                    return

                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:
            if not self._check_local_host():
                return
            app.touch()
            path = urlparse(self.path).path

            if path == "/api/remote/login":
                if not self._check_origin_only():
                    return
                if not app.remote_enabled or not app.remote_token:
                    self._send_json({"error": "Remote access disabled"}, HTTPStatus.FORBIDDEN)
                    return
                try:
                    data = self._read_json()
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if app.remote_fail_count >= 10:
                    time.sleep(0.5)
                tok = str(data.get("token") or "").strip()
                if not tok or not secrets.compare_digest(tok, app.remote_token):
                    app.remote_fail_count += 1
                    self._send_json({"error": "Invalid remote passcode"}, HTTPStatus.FORBIDDEN)
                    return
                sid = app.issue_remote_session(self.headers.get("User-Agent") or "")
                body = json.dumps({"ok": True, "remote_sessions_count": len(app.remote_sessions)}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Set-Cookie", self._remote_cookie_header(sid))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(body)
                return

            if not self._check_csrf_and_origin() or not self._require_remote_auth_if_needed():
                return

            try:
                if path == "/api/repo/inspect":
                    ctype = self.headers.get("Content-Type") or ""
                    body = self._read_body()
                    fields, file_part = _parse_multipart(ctype, body)
                    if not file_part:
                        self._send_json({"error": "Please select a .zip or .tar.gz archive."}, HTTPStatus.BAD_REQUEST)
                        return
                    fname, file_bytes = file_part
                    if not fname.lower().endswith((".zip", ".tar.gz", ".tgz")):
                        self._send_json({"error": "Only .zip, .tar.gz, or .tgz files are supported."}, HTTPStatus.BAD_REQUEST)
                        return
                    suffix = ".tar.gz" if fname.lower().endswith(".tar.gz") else (".tgz" if fname.lower().endswith(".tgz") else ".zip")
                    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                        tf.write(file_bytes)
                        tmp_path = Path(tf.name)
                    try:
                        proposal = app.installer.inspect_archive(
                            tmp_path,
                            repo_url=fields.get("repo_url", ""),
                            archive_filename=fname,
                        )
                    finally:
                        try:
                            tmp_path.unlink()
                        except OSError:
                            pass
                    self._send_json({"proposal": proposal.to_dict()})
                    return

                data = self._read_json()

                if path in ("/api/chat", "/api/chat/stream"):
                    msg = str(data.get("message") or "").strip()
                    if not msg:
                        self._send_json({"error": "Message cannot be empty."}, HTTPStatus.BAD_REQUEST)
                        return
                    approved_once = {
                        str(t).strip()
                        for t in (data.get("approved_tools") or [])
                        if str(t).strip()
                    }
                    attached_docs = [
                        str(d).strip()
                        for d in (data.get("attached_docs") or [])
                        if str(d).strip()
                    ][:20]
                    if path == "/api/chat/stream":
                        self._start_sse()
                        try:
                            payload = self._run_chat_turn(
                                msg,
                                approved_once,
                                emit=lambda ev, obj: self._send_sse(ev, obj),
                                attached_docs=attached_docs,
                            )
                            self._send_sse("done", payload)
                        except Exception as exc:
                            self._send_sse("error", {"error": redact_secrets(f"{type(exc).__name__}: {exc}")})
                        return

                    self._send_json(self._run_chat_turn(msg, approved_once, attached_docs=attached_docs))
                    return

                if path == "/api/remote/disconnect":
                    sid = self._extract_remote_cookie_sid()
                    if data.get("all"):
                        app.revoke_all_remote_sessions()
                        remaining = 0
                    else:
                        remaining = app.revoke_remote_session(sid)
                    payload = {
                        "ok": True,
                        "disconnected": True,
                        "standby": app.remote_enabled and remaining == 0,
                        "remote_sessions_count": remaining,
                    }
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Set-Cookie", self._remote_cookie_header("", max_age=0))
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path == "/api/ui/shutdown":
                    if self._is_remote_request():
                        # Mobile disconnect puts the laptop UI/tunnel in standby instead of terminating it
                        sid = self._extract_remote_cookie_sid()
                        remaining = app.revoke_remote_session(sid)
                        payload = {
                            "closing": True,
                            "disconnected": True,
                            "standby": app.remote_enabled and remaining == 0,
                            "remote_sessions_count": remaining,
                        }
                        body = json.dumps(payload).encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Set-Cookie", self._remote_cookie_header("", max_age=0))
                        self._send_security_headers()
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self._send_json({"closing": True, "standby": False})
                    app.request_shutdown()
                    return

                from core.ui.routes_security_tools import handle_security_tools_post
                if handle_security_tools_post(self, app, path, data):
                    return

                from core.ui.continuation_routes import handle_continuation_post
                from core.ui.routes_knowledge_chat import handle_knowledge_chat_post
                if handle_continuation_post(self, app, path, data) or handle_knowledge_chat_post(self, app, path, data):
                    return

                from core.ui.routes_workbench import handle_workbench_post
                if handle_workbench_post(self, app, path, data):
                    return

                from core.ui.routes_voice import handle_voice_post
                if handle_voice_post(self, app, path, data):
                    return

                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

            except PermissionError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except (ValueError, KeyError, FileNotFoundError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                from core.mcp.client import MCPError
                from core.vault import VaultAuthError, VaultError, VaultLockedError
                if isinstance(exc, (VaultAuthError, VaultLockedError)):
                    self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return
                if isinstance(exc, VaultError):
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if isinstance(exc, MCPError):
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                    return
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return Handler


def start_ui_server(
    baxx: Any = None,
    port: int = 8765,
    background: bool = True,
    host: str | None = None,
    idle_timeout: float | None = None,
    remote_mode: bool = False,
    remote_token: str | None = None,
    allowed_remote_hosts: set[str] | None = None,
    ai_profile_only: bool = False,
    ai_profile_token: str | None = None,
    ram_probe: Any = None,
) -> tuple[ThreadingHTTPServer, str]:
    """Start the Baxx Tool Installer & Permissions UI server (defaults to 127.0.0.1)."""
    bind_host = (host or os.environ.get("BAXX_UI_BIND", "127.0.0.1")).strip()
    if bind_host not in ("127.0.0.1", "0.0.0.0"):
        raise PermissionError(f"Blocked unsafe UI bind host: {bind_host!r}")
    env_remote = os.environ.get("BAXX_UI_REMOTE", "").strip().lower() in ("1", "true", "yes")
    env_token = os.environ.get("BAXX_UI_REMOTE_TOKEN", "").strip() or None
    env_hosts = {
        h.strip().lower()
        for h in os.environ.get("BAXX_UI_REMOTE_HOSTS", "").split(",")
        if h.strip()
    }
    env_ai_profile = os.environ.get("BAXX_UI_AI_PROFILE_ONLY", "").strip().lower() in ("1", "true", "yes")
    use_remote = bool(remote_mode or env_remote or remote_token or env_token)
    effective_idle = (0.0 if use_remote else 600.0) if idle_timeout is None else float(idle_timeout)
    app = BaxxUIApp(
        baxx=baxx,
        remote_enabled=use_remote,
        remote_token=remote_token or env_token,
        allowed_remote_hosts=allowed_remote_hosts or env_hosts,
        ai_profile_only=bool(ai_profile_only or env_ai_profile),
        ai_profile_token=ai_profile_token,
        ram_probe=ram_probe,
    )
    httpd = _BaxxHTTPServer((bind_host, port), make_handler(app))
    httpd._baxx_ui_app = app  # type: ignore[attr-defined]
    app.httpd = httpd
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}"

    if effective_idle > 0:
        def _idle_watchdog() -> None:
            while not app._closed.is_set():
                time.sleep(min(15.0, max(0.5, effective_idle / 4.0)))
                if time.monotonic() - app.last_activity >= effective_idle:
                    app.request_shutdown()
                    break

        threading.Thread(target=_idle_watchdog, daemon=True).start()

    if background:
        try:
            from core.nlu.reranker import warmup_reranker
            warmup_reranker(background=True, quiet=True)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        return httpd, url

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app._closed.set()
        httpd.shutdown()
        httpd.server_close()
    return httpd, url
