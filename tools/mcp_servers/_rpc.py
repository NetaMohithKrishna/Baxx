"""Minimal, pure-stdlib MCP JSON-RPC 2.0 stdio transport server helper.

Implements newline-delimited JSON-RPC 2.0 matching core.mcp.client.MCPStdioClient
so local MCP servers work inside bubblewrap without requiring extra PyPI packages.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any, Callable

MCP_PROTOCOL_VERSION = "2025-03-26"


@dataclass(frozen=True)
class MCPToolDef:
    """Definition and handler for one MCP tool exposed over stdio."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]

    def to_wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class StdioMCPServer:
    """Line-delimited JSON-RPC 2.0 server over stdin/stdout."""

    def __init__(self, name: str, version: str = "1.0.0") -> None:
        self.name = name
        self.version = version
        self._tools: dict[str, MCPToolDef] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        handler: Callable[[dict[str, Any]], Any],
    ) -> None:
        self._tools[name] = MCPToolDef(
            name=name,
            description=description,
            input_schema=input_schema,
            handler=handler,
        )

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process one decoded JSON-RPC message; return response dict or None for notifications."""
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        if not isinstance(method, str):
            if msg_id is None:
                return None
            return _error_response(msg_id, -32600, "Invalid Request: missing method")

        # JSON-RPC notifications have no id (or start with notifications/)
        if msg_id is None or method.startswith("notifications/"):
            return None

        if method == "initialize":
            return _ok_response(
                msg_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": self.name, "version": self.version},
                },
            )

        if method == "ping":
            return _ok_response(msg_id, {})

        if method == "tools/list":
            return _ok_response(
                msg_id,
                {"tools": [tool.to_wire() for tool in self._tools.values()]},
            )

        if method == "tools/call":
            return _ok_response(msg_id, self._dispatch_tool(params))

        return _error_response(msg_id, -32601, f"Method not found: {method}")

    def _dispatch_tool(self, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            return _tool_result("Error: tools/call params must be an object.", is_error=True)

        tool_name = str(params.get("name") or "").strip()
        tool = self._tools.get(tool_name)
        if not tool:
            return _tool_result(f"Error: unknown tool '{tool_name}'.", is_error=True)

        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _tool_result("Error: tool arguments must be a JSON object.", is_error=True)

        try:
            result = tool.handler(args)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            return _tool_result(f"Error: {exc}", is_error=True)
        except Exception as exc:
            return _tool_result(f"Error: {type(exc).__name__}: {exc}", is_error=True)

        if isinstance(result, str):
            text = result
        else:
            text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
        return _tool_result(text, is_error=False)

    def serve_forever(self) -> int:
        """Read newline-delimited JSON-RPC messages from stdin until EOF."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                _write_line(_error_response(None, -32700, f"Parse error: {exc}"))
                continue

            if not isinstance(payload, dict):
                _write_line(_error_response(None, -32600, "Invalid Request: expected JSON object"))
                continue

            reply = self.handle_message(payload)
            if reply is not None:
                _write_line(reply)
        return 0


def _ok_response(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error_response(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _tool_result(text: str, *, is_error: bool) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def _write_line(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()
