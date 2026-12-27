"""Auth, CSRF, Origin, security-header, JSON, HTML, and SSE helpers for Baxx UI Handler."""

from __future__ import annotations

import json
import secrets
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import urlparse

from core.integration.security import redact_secrets

from .http_helpers import MAX_UPLOAD_BYTES, _AI_PROFILE_COOKIE_NAME, _REMOTE_COOKIE_NAME, _REMOTE_LOGIN_HTML


class _HandlerHelpersMixin:
    app: Any

    def log_message(self, format: str, *args: Any) -> None:
        return  # keep interactive Baxx CLI clean

    def _req_host(self) -> str:
        return (self.headers.get("Host") or "").split(":", 1)[0].strip("[]").lower()

    def _is_remote_request(self) -> bool:
        host_hdr = self._req_host()
        if host_hdr and host_hdr not in ("127.0.0.1", "localhost"):
            return True
        return any(
            bool((self.headers.get(h) or "").strip())
            for h in ("CF-Connecting-IP", "X-Forwarded-Host", "X-Forwarded-For")
        )

    def _extract_cookie_value(self, cookie_name: str) -> str:
        raw_cookie = self.headers.get("Cookie") or ""
        if not raw_cookie:
            return ""
        c = SimpleCookie()
        try:
            c.load(raw_cookie)
            morsel = c.get(cookie_name)
            return morsel.value if morsel else ""
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            return ""

    def _extract_remote_cookie_sid(self) -> str:
        return self._extract_cookie_value(_REMOTE_COOKIE_NAME)

    def _is_ai_profile_authenticated(self) -> bool:
        if not self.app.ai_profile_only:
            return True
        sid = self._extract_cookie_value(_AI_PROFILE_COOKIE_NAME)
        if not sid:
            return False
        with self.app._sessions_lock:
            for k in list(self.app.ai_profile_sessions):
                if secrets.compare_digest(sid, k):
                    return True
        return False

    def _require_ai_profile_if_needed(self) -> bool:
        if self._is_remote_request() or not self.app.ai_profile_only:
            return True
        if self._is_ai_profile_authenticated():
            return True
        self._send_json(
            {
                "error": (
                    "Baxx Web UI is restricted to the dedicated Baxx AI Browser Profile. "
                    "Launch via `/ui` or `baxx ui`."
                )
            },
            HTTPStatus.FORBIDDEN,
        )
        return False

    def _check_ui_gate(self, tool: str, capability: str, detail: str = "") -> tuple[bool, str]:
        """Gate check for explicit user-triggered Web UI endpoints (never prompts CLI stdin)."""
        from core.integration.tool_gate import authorize_tool_access

        return authorize_tool_access(
            self.app.gate,
            tool,
            capability=capability,
            detail=detail,
            ui_direct_action=True,
        )

    def _is_remote_authenticated(self) -> bool:
        if not self.app.remote_enabled or not self.app.remote_token:
            return False
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            if secrets.compare_digest(auth[7:].strip(), self.app.remote_token):
                return True
        sid = self._extract_remote_cookie_sid()
        if sid:
            with self.app._sessions_lock:
                for k, meta in list(self.app.remote_sessions.items()):
                    if secrets.compare_digest(sid, k):
                        meta["last_seen"] = time.time()
                        return True
        return False

    def _remote_cookie_header(self, sid: str, max_age: int | None = None) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
        sec = "; Secure" if proto == "https" else ""
        age = f"; Max-Age={max_age}" if max_age is not None else ""
        return f"{_REMOTE_COOKIE_NAME}={sid}; Path=/; HttpOnly; SameSite=Lax{age}{sec}"

    def _check_local_host(self) -> bool:
        host_hdr = self._req_host()
        if not host_hdr or host_hdr in ("127.0.0.1", "localhost"):
            return True
        if self.app.remote_enabled and (
            not self.app.allowed_remote_hosts or host_hdr in self.app.allowed_remote_hosts
        ):
            return True
        self._send_json({"error": "Forbidden host header"}, HTTPStatus.FORBIDDEN)
        return False

    def _check_origin_only(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        op = urlparse(origin)
        ohost = (op.hostname or "").lower()
        req_host = self._req_host()
        if ohost in ("127.0.0.1", "localhost"):
            return True
        if self.app.remote_enabled and req_host and ohost == req_host:
            return True
        self._send_json({"error": "Blocked cross-origin request"}, HTTPStatus.FORBIDDEN)
        return False

    def _check_csrf_and_origin(self) -> bool:
        if not self._check_origin_only():
            return False
        tok = (self.headers.get("X-Baxx-CSRF") or "").strip()
        if not tok or not secrets.compare_digest(tok, self.app.csrf_token):
            self._send_json({"error": "Missing or invalid CSRF token"}, HTTPStatus.FORBIDDEN)
            return False
        return True

    def _require_remote_auth_if_needed(self) -> bool:
        if not self._is_remote_request():
            return self._require_ai_profile_if_needed()
        if not self.app.remote_enabled:
            self._send_json({"error": "Remote access disabled"}, HTTPStatus.FORBIDDEN)
            return False
        if self._is_remote_authenticated():
            return True
        self._send_json({"error": "Remote authentication required"}, HTTPStatus.UNAUTHORIZED)
        return False

    def _send_security_headers(self, cache_control: str = "no-store") -> None:
        self.close_connection = True
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'",
        )

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        if isinstance(data, dict) and "error" in data and isinstance(data["error"], str):
            data = {**data, "error": redact_secrets(data["error"])}
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(body)
            if getattr(self, "command", "") == "POST" and status == HTTPStatus.OK:
                self.app.notify_change()
        except (BrokenPipeError, ConnectionResetError):
            return

    def _start_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("X-Accel-Buffering", "no")
        self._send_security_headers(cache_control="no-cache, no-store")
        self.end_headers()
        self.close_connection = True

    def _send_sse(self, event: str, payload: Any) -> bool:
        chunk = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        try:
            self.wfile.write(chunk)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def _send_html(self, html_bytes: bytes, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_body(self) -> bytes:
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_len)
        except ValueError:
            raise ValueError("Invalid Content-Length")
        if length < 0 or length > MAX_UPLOAD_BYTES:
            raise PermissionError(f"Payload exceeds {MAX_UPLOAD_BYTES // (1024*1024)} MB limit.")
        return self.rfile.read(length)

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body()
        if not raw:
            return {}
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("Expected JSON object.")
        return obj
