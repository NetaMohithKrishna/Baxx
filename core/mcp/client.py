"""Spec-compliant MCP (Model Context Protocol) JSON-RPC 2.0 clients.

Supports:
  - stdio transport (newline-delimited JSON-RPC over subprocess stdin/stdout)
  - Streamable HTTP transport (JSON-RPC POST via httpx, handling JSON & SSE)
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from .models import MCPCallResult, MCPServerConfig, MCPToolSpec
from core.integration.security import (
    build_bwrap_command,
    build_safe_child_env as _build_safe_child_env,
    extra_ro_dirs_for_binary,
    is_bwrap_available,
    wrap_sandbox_command,
)

MCP_PROTOCOL_VERSION = "2025-03-26"


def build_safe_child_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Delegate to shared child-env sanitizer, raising MCPError on blocked vars."""
    try:
        return _build_safe_child_env(extra_env)
    except PermissionError as exc:
        raise MCPError(str(exc)) from exc


class MCPError(RuntimeError):
    """Raised when an MCP transport or JSON-RPC protocol exchange fails."""


def _extract_text_blocks(content: Any) -> tuple[str, list[dict[str, Any]]]:
    if not isinstance(content, list):
        return (str(content) if content is not None else "", [])

    blocks: list[dict[str, Any]] = []
    texts: list[str] = []
    for item in content:
        if isinstance(item, dict):
            blocks.append(item)
            itype = item.get("type")
            if itype == "text" and "text" in item:
                texts.append(str(item["text"]))
            elif itype == "resource" and isinstance(item.get("resource"), dict):
                res = item["resource"]
                if "text" in res:
                    texts.append(str(res["text"]))
                elif "uri" in res:
                    texts.append(f"[resource: {res['uri']}]")
            elif "text" in item:
                texts.append(str(item["text"]))
        else:
            texts.append(str(item))
    return ("\n".join(t for t in texts if t).strip("\r\n"), blocks)


class _BaseMCPClient:
    """Shared MCP handshake and tool-listing/calling logic."""

    def __init__(self, config: MCPServerConfig) -> None:
        config.validate()
        self.config = config
        self._next_id = 0
        self._id_lock = threading.Lock()
        self._initialized = False
        self.server_info: dict[str, Any] = {}

    def _alloc_id(self) -> int:
        with self._id_lock:
            self._next_id += 1
            return self._next_id

    def _send_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        raise NotImplementedError

    def _send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        raise NotImplementedError

    def initialize(self) -> dict[str, Any]:
        if self._initialized:
            return self.server_info
        from core.config import APP_VERSION
        result = self._send_request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "baxx", "version": APP_VERSION},
            },
        )
        self.server_info = result if isinstance(result, dict) else {}
        self._send_notification("notifications/initialized", {})
        self._initialized = True
        return self.server_info

    def list_tools(self) -> list[MCPToolSpec]:
        self.initialize()
        tools: list[MCPToolSpec] = []
        cursor: str | None = None

        while True:
            params: dict[str, Any] = {}
            if cursor is not None:
                params["cursor"] = cursor
            res = self._send_request("tools/list", params or None)
            raw_tools = (res or {}).get("tools") or []
            for t in raw_tools:
                if not isinstance(t, dict) or not t.get("name"):
                    continue
                tools.append(
                    MCPToolSpec(
                        server_name=self.config.name,
                        name=str(t["name"]),
                        description=str(t.get("description") or ""),
                        input_schema=dict(t.get("inputSchema") or t.get("input_schema") or {}),
                    )
                )
            cursor = (res or {}).get("nextCursor")
            if not cursor:
                break

        return tools

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> MCPCallResult:
        from core.trace_store import emit_trace_step
        self.initialize()
        arg_keys = sorted(str(k) for k in (arguments or {}).keys())
        t0 = time.monotonic()
        emit_trace_step(
            "mcp",
            f"core/mcp/client.py:{self.config.name}.{tool_name}",
            f"Calling MCP tool {self.config.name}:{tool_name}",
            why="Executing sandboxed MCP tool invocation",
            details={"server": self.config.name, "tool": tool_name, "arg_keys": arg_keys},
        )
        try:
            res = self._send_request(
                "tools/call",
                {"name": tool_name, "arguments": dict(arguments or {})},
            )
        except MCPError as exc:
            emit_trace_step(
                "mcp",
                f"core/mcp/client.py:{self.config.name}.{tool_name}",
                f"MCP tool {self.config.name}:{tool_name} failed",
                why=str(exc)[:180],
                details={"server": self.config.name, "tool": tool_name, "ms": round((time.monotonic() - t0) * 1000.0, 1)},
            )
            return MCPCallResult(
                ok=False,
                server_name=self.config.name,
                tool_name=tool_name,
                is_error=True,
                error=str(exc),
            )

        is_err = bool((res or {}).get("isError", False))
        text, raw_blocks = _extract_text_blocks((res or {}).get("content"))
        if not text and isinstance(res, dict) and "structuredContent" in res:
            text = json.dumps(res["structuredContent"], ensure_ascii=False)

        emit_trace_step(
            "mcp",
            f"core/mcp/client.py:{self.config.name}.{tool_name}",
            f"MCP tool {self.config.name}:{tool_name} {'error' if is_err else 'ok'} ({len(text)} chars)",
            why="Completed sandboxed MCP call",
            details={"server": self.config.name, "tool": tool_name, "ok": not is_err, "ms": round((time.monotonic() - t0) * 1000.0, 1)},
        )

        return MCPCallResult(
            ok=not is_err,
            server_name=self.config.name,
            tool_name=tool_name,
            text=text,
            raw_content=raw_blocks,
            is_error=is_err,
            error=(text or "MCP tool returned isError=true") if is_err else None,
        )

    def close(self) -> None:
        self._initialized = False


class MCPStdioClient(_BaseMCPClient):
    """MCP JSON-RPC 2.0 client over subprocess stdin/stdout."""

    def __init__(self, config: MCPServerConfig) -> None:
        super().__init__(config)
        self._proc: subprocess.Popen[str] | None = None
        self._io_lock = threading.Lock()
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr_tail: list[str] = []
        self._reader_thread: threading.Thread | None = None

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_started(self) -> None:
        if self.is_alive():
            return

        env = build_safe_child_env(self.config.env)
        launch_src = list(self.config.command)
        if launch_src and Path(launch_src[0]).name == "npx":
            env.setdefault("npm_config_prefer_offline", "true")
            env.setdefault("npm_config_update_notifier", "false")
            if "--prefer-offline" not in launch_src and "--offline" not in launch_src:
                launch_src = [launch_src[0], "--prefer-offline", *launch_src[1:]]

        # Confine cwd and collect read-only / read-write mounts for sandboxed MCP server
        child_cwd: str | None = None
        extra_ro_dirs: list[Path] = []
        extra_rw_dirs: list[Path] = []
        if self.config.command:
            extra_ro_dirs.extend(extra_ro_dirs_for_binary(self.config.command[0]))
        for part in self.config.command:
            try:
                p = Path(part).resolve()
                if "installed_tools" in p.parts and p.parent.is_dir():
                    child_cwd = str(p.parent)
                    extra_ro_dirs.append(p.parent)
                elif p.is_file() and not str(p).startswith(("/usr/", "/bin/")):
                    extra_ro_dirs.append(p.parent)
            except OSError:
                continue
        for ro_item in self.config.ro_paths:
            if ro_item:
                extra_ro_dirs.append(Path(ro_item))
        for rw_item in self.config.rw_paths:
            if rw_item:
                rw_dir = Path(rw_item)
                if not rw_dir.suffix:
                    rw_dir.mkdir(parents=True, exist_ok=True)
                extra_rw_dirs.append(rw_dir)

        launch_cmd, sandboxed = wrap_sandbox_command(
            launch_src,
            env_var="BAXX_MCP_SANDBOX",
            allow_network=self.config.allow_network,
            extra_ro_dirs=extra_ro_dirs,
            extra_rw_dirs=extra_rw_dirs,
            cwd=child_cwd,
            error_cls=MCPError,
            available_fn=is_bwrap_available,
        )

        try:
            self._proc = subprocess.Popen(
                launch_cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=env,
                cwd=child_cwd if not sandboxed else None,
            )
        except OSError as exc:
            raise MCPError(f"Failed to start MCP server {self.config.name!r}: {exc}") from exc

        self._lines = queue.Queue()
        self._stderr_tail = []

        def _read_stdout() -> None:
            proc = self._proc
            stdout = proc.stdout if proc else None
            try:
                if stdout is not None:
                    for line in stdout:
                        self._lines.put(line)
            except (ValueError, OSError):
                pass
            finally:
                self._lines.put(None)

        def _read_stderr() -> None:
            proc = self._proc
            stderr = proc.stderr if proc else None
            if stderr is None:
                return
            try:
                for line in stderr:
                    clean = line.rstrip()
                    if clean:
                        self._stderr_tail.append(clean)
                        if len(self._stderr_tail) > 20:
                            self._stderr_tail.pop(0)
            except (ValueError, OSError):
                pass

        self._reader_thread = threading.Thread(target=_read_stdout, daemon=True)
        self._reader_thread.start()
        threading.Thread(target=_read_stderr, daemon=True).start()

    def _write_message(self, payload: dict[str, Any]) -> None:
        self._ensure_started()
        assert self._proc and self._proc.stdin
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        try:
            self._proc.stdin.write(raw + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            raise MCPError(f"Write to MCP server {self.config.name!r} failed: {exc}") from exc

    def _send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        with self._io_lock:
            self._write_message(msg)

    def _send_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._alloc_id()
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params

        with self._io_lock:
            self._write_message(msg)
            timeout = self.config.timeout
            import time as _time
            deadline = _time.monotonic() + timeout

            while True:
                remaining = deadline - _time.monotonic()
                if remaining <= 0:
                    raise MCPError(
                        f"MCP server {self.config.name!r} timed out on {method} after {timeout}s"
                    )
                try:
                    line = self._lines.get(timeout=remaining)
                except queue.Empty as exc:
                    raise MCPError(
                        f"MCP server {self.config.name!r} timed out on {method} after {timeout}s"
                    ) from exc

                if line is None:
                    stderr_msg = "; ".join(self._stderr_tail[-3:])
                    raise MCPError(
                        f"MCP server {self.config.name!r} exited unexpectedly"
                        + (f": {stderr_msg}" if stderr_msg else "")
                    )

                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    resp = json.loads(stripped)
                except json.JSONDecodeError:
                    continue

                if not isinstance(resp, dict) or resp.get("id") != req_id:
                    # Skip server notifications or unrelated messages
                    continue

                if "error" in resp and resp["error"] is not None:
                    err = resp["error"]
                    if isinstance(err, dict):
                        raise MCPError(
                            f"MCP error {err.get('code')}: {err.get('message', err)}"
                        )
                    raise MCPError(f"MCP error: {err}")

                return resp.get("result") or {}

    def close(self) -> None:
        super().close()
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


class MCPHttpClient(_BaseMCPClient):
    """MCP JSON-RPC 2.0 client over Streamable HTTP (JSON or SSE responses)."""

    def __init__(self, config: MCPServerConfig, http_client: httpx.Client | None = None) -> None:
        super().__init__(config)
        if http_client is None and os.environ.get("BAXX_ALLOW_LOCAL_MCP_HTTP") != "1":
            from core.integration.security import validate_public_url
            validate_public_url(config.url)
        for hk, hv in (config.headers or {}).items():
            if any(c in str(hk) or c in str(hv) for c in ("\r", "\n", "\x00")):
                raise MCPError(f"Blocked invalid CRLF/null header for MCP HTTP server {config.name!r}")
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=config.timeout, follow_redirects=False)
        self._session_id: str | None = None

    def _headers(self) -> dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        hdrs.update(self.config.headers)
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        return hdrs

    @staticmethod
    def _parse_sse_for_id(body: str, req_id: int) -> dict[str, Any] | None:
        for line in body.splitlines():
            if not line.startswith("data:"):
                continue
            raw = line[len("data:"):].strip()
            if not raw or raw == "[DONE]":
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("id") == req_id:
                return obj
        return None

    def _send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        try:
            resp = self._client.post(self.config.url, json=msg, headers=self._headers())
            if resp.status_code >= 400:
                raise MCPError(
                    f"MCP HTTP notification {method} failed: HTTP {resp.status_code}"
                )
        except httpx.HTTPError as exc:
            raise MCPError(f"MCP HTTP notification {method} failed: {exc}") from exc

    def _send_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._alloc_id()
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params

        try:
            resp = self._client.post(self.config.url, json=msg, headers=self._headers())
        except httpx.HTTPError as exc:
            raise MCPError(f"MCP HTTP request {method} failed: {exc}") from exc

        sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
        if sid:
            self._session_id = sid

        if resp.status_code >= 400:
            raise MCPError(
                f"MCP HTTP {method} returned HTTP {resp.status_code}: {resp.text[:200]}"
            )

        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in ctype:
            parsed = self._parse_sse_for_id(resp.text, req_id)
            if parsed is None:
                raise MCPError(f"MCP SSE stream contained no response for id={req_id}")
        else:
            try:
                parsed = resp.json()
            except ValueError as exc:
                raise MCPError(f"Invalid JSON from MCP HTTP server: {exc}") from exc

        if not isinstance(parsed, dict):
            raise MCPError("Unexpected non-object JSON-RPC response from MCP server")

        if "error" in parsed and parsed["error"] is not None:
            err = parsed["error"]
            if isinstance(err, dict):
                raise MCPError(f"MCP error {err.get('code')}: {err.get('message', err)}")
            raise MCPError(f"MCP error: {err}")

        return parsed.get("result") or {}

    def close(self) -> None:
        super().close()
        if self._owns_client:
            self._client.close()


def connect_mcp_client(config: MCPServerConfig) -> MCPStdioClient | MCPHttpClient:
    """Create the appropriate MCP client for the configured transport."""
    config.validate()
    if config.transport == "stdio":
        return MCPStdioClient(config)
    return MCPHttpClient(config)
