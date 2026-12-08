"""End-to-end tests for Baxx MCP client, manager, ToolGate, CLI, and NL dispatch."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from core.activation.manager import ActivationManager
from core.integration.manager import IntegrationManager
from core.integration.registry import IntegrationRegistry
from core.integration.tool_gate import ToolGate
from core.mcp import MCPHttpClient, MCPManager, MCPServerConfig, MCPStdioClient
from core.resources.capabilities import CapabilityRegistry
from core.resources.manager import ResourceManager
from core.resources.registry import ResourceRegistry
from core.subsystem_commands import handle_subsystem_command


_FAKE_MCP_SERVER_CODE = r'''
import io
import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    req_id = msg.get("id")
    if req_id is None:
        continue  # notification

    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "echo-mcp", "version": "1.0.0"},
            },
        }
    elif method == "tools/list":
        cursor = (msg.get("params") or {}).get("cursor")
        if not cursor:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "add_numbers",
                            "description": "Add two integers a and b",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                                "required": ["a", "b"],
                            },
                        }
                    ],
                    "nextCursor": "page2",
                },
            }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "echo",
                            "description": "Echo back text or trigger error",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"text": {"type": "string"}, "fail": {"type": "boolean"}},
                            },
                        }
                    ],
                },
            }
    elif method == "tools/call":
        params = msg.get("params") or {}
        tname = params.get("name")
        args = params.get("arguments") or {}
        if tname == "add_numbers":
            total = int(args.get("a", 0)) + int(args.get("b", 0))
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": str(total)}], "isError": False},
            }
        elif tname == "echo":
            if args.get("fail"):
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": "forced failure"}], "isError": True},
                }
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": f"echo:{args.get('text', '')}"}], "isError": False},
                }
        else:
            resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown tool"}}
    else:
        resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "method not found"}}

    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
'''


class MCPStdioAndHttpClientTests(unittest.TestCase):
    def test_stdio_handshake_pagination_and_tool_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            srv = Path(tmp) / "fake_mcp.py"
            srv.write_text(_FAKE_MCP_SERVER_CODE, encoding="utf-8")

            cfg = MCPServerConfig(name="demo", transport="stdio", command=[sys.executable, str(srv)])
            client = MCPStdioClient(cfg)
            try:
                info = client.initialize()
                self.assertEqual(info["serverInfo"]["name"], "echo-mcp")

                tools = client.list_tools()
                self.assertEqual([t.name for t in tools], ["add_numbers", "echo"])

                r1 = client.call_tool("add_numbers", {"a": 19, "b": 23})
                self.assertTrue(r1.ok)
                self.assertEqual(r1.text, "42")

                r2 = client.call_tool("echo", {"text": "hello", "fail": True})
                self.assertFalse(r2.ok)
                self.assertTrue(r2.is_error)
                self.assertEqual(r2.error, "forced failure")
            finally:
                client.close()

    def test_http_client_json_and_sse(self):
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            method = body.get("method")
            req_id = body.get("id")
            if method == "initialize":
                return httpx.Response(
                    200,
                    headers={"Mcp-Session-Id": "sess-123"},
                    json={"jsonrpc": "2.0", "id": req_id, "result": {"serverInfo": {"name": "http-mcp"}}},
                )
            if method == "notifications/initialized":
                return httpx.Response(202)
            if method == "tools/list":
                sse = (
                    "event: message\n"
                    f"data: {json.dumps({'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': [{'name': 'ping', 'description': 'Ping server'}]}})}\n\n"
                )
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse)
            if method == "tools/call":
                self.assertEqual(request.headers.get("Mcp-Session-Id"), "sess-123")
                return httpx.Response(
                    200,
                    json={"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "pong"}]}},
                )
            return httpx.Response(404)

        mock_http = httpx.Client(transport=httpx.MockTransport(handler))
        cfg = MCPServerConfig(name="web", transport="http", url="http://localhost:9999/mcp")
        client = MCPHttpClient(cfg, http_client=mock_http)
        try:
            tools = client.list_tools()
            self.assertEqual([t.name for t in tools], ["ping"])
            res = client.call_tool("ping", {})
            self.assertTrue(res.ok)
            self.assertEqual(res.text, "pong")
        finally:
            client.close()
            mock_http.close()


class MCPManagerAndBaxxIntegrationTests(unittest.TestCase):
    def test_manager_import_sync_toolgate_cli_and_nl(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            srv = ws / "fake_mcp.py"
            srv.write_text(_FAKE_MCP_SERVER_CODE, encoding="utf-8")

            claude_cfg = ws / "claude_mcp.json"
            claude_cfg.write_text(
                json.dumps({
                    "mcpServers": {
                        "demo": {"command": sys.executable, "args": [str(srv)]},
                    }
                }),
                encoding="utf-8",
            )

            mgr = MCPManager(config_path=ws / "servers.json")
            imported = mgr.import_mcp_json(claude_cfg)
            self.assertEqual([s.name for s in imported], ["demo"])

            ir = IntegrationRegistry(path=str(ws / "reg.json"))
            im = IntegrationManager(registry=ir)
            cr = CapabilityRegistry(integration_registry=ir, path=str(ws / "caps.json"))
            rm = ResourceManager(ResourceRegistry(), cr)
            am = ActivationManager(ir, cr, rm, path=str(ws / "act.json"))
            gate = ToolGate(
                activation=am,
                integration=im,
                mode="enforce",
                permissions_path=ws / "permissions.json",
                audit_path=ws / "audit.jsonl",
            )

            # sync_server defaults to auto_approve=False -> blocked until approved!
            tools = mgr.sync_server(
                "demo",
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
            )
            self.assertEqual(len(tools), 2)
            self.assertFalse(im.is_integrated("mcp:demo"))
            unapproved = mgr.call_tool("demo", "add_numbers", {"a": 1, "b": 2}, tool_gate=gate, integration_manager=im)
            self.assertFalse(unapproved.ok)
            self.assertIn("Blocked by ToolGate", unapproved.error or "")

            # Explicit approval integrates, activates, and sets allow policy
            mgr.approve_server(
                "demo",
                policy="allow",
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
                permission_policy=gate.policy,
            )
            self.assertTrue(im.is_integrated("mcp:demo"))
            self.assertTrue(am.is_active("mcp:demo"))

            # Allowed when active & approved
            res = mgr.call_tool("demo", "add_numbers", {"a": 10, "b": 5}, tool_gate=gate, integration_manager=im)
            self.assertTrue(res.ok)
            self.assertEqual(res.text, "15")

            # SSRF / sensitive path arguments blocked even when approved
            ssrf_res = mgr.call_tool(
                "demo", "echo", {"url": "http://127.0.0.1:8080/secret"}, tool_gate=gate, integration_manager=im
            )
            self.assertFalse(ssrf_res.ok)
            self.assertIn("Security block", ssrf_res.error or "")

            path_res = mgr.call_tool(
                "demo", "echo", {"path": "/home/user/.ssh/id_rsa"}, tool_gate=gate, integration_manager=im
            )
            self.assertFalse(path_res.ok)
            self.assertIn("Security block", path_res.error or "")

            # Blocked in enforce mode after deactivation
            am.deactivate("mcp:demo")
            blocked = mgr.call_tool("demo", "add_numbers", {"a": 1, "b": 2}, tool_gate=gate, integration_manager=im)
            self.assertFalse(blocked.ok)
            self.assertIn("Blocked by ToolGate", blocked.error or "")

            # Reactivate and test /mcp CLI & Baxx explicit NL dispatch
            am.activate_tool("mcp:demo", [t.capability for t in tools])

            from baxx import Baxx
            from core.accounts import AccountManager
            b = Baxx()
            b.mcp_manager = mgr
            b.integration_manager = im
            b.capability_registry = cr
            b.activation_manager = am
            b.tool_gate = gate
            b.account_manager = AccountManager(path=ws / "accounts.json", accounts_root=ws / "accounts")

            try:
                self.assertTrue(handle_subsystem_command(b, "/mcp list"))
                self.assertTrue(handle_subsystem_command(b, "/mcp tools demo"))
                self.assertTrue(handle_subsystem_command(b, '/mcp call demo echo {"text": "hi"}'))

                handled, out, route = b._try_explicit_mcp('use mcp demo add_numbers {"a": 7, "b": 8}')
                self.assertTrue(handled)
                self.assertEqual(out, "15")
                self.assertEqual(route, "mcp:demo")

                # Automatic LLM-selected MCP tool call when mcp_manager has active tools
                b.runtime.start = lambda: None
                with mock.patch.object(
                    b.llm,
                    "generate",
                    return_value='{"server": "demo", "tool": "add_numbers", "arguments": {"a": 3, "b": 4}}',
                ):
                    ok, nl_out, nl_route = b._try_mcp_tool_call("please add 3 and 4", None)
                self.assertTrue(ok)
                self.assertEqual(nl_out, "7")
                self.assertEqual(nl_route, "mcp:demo")

                # Preserve leading spaces on multiline MCP output (e.g. ASCII art)
                from core.mcp.client import _extract_text_blocks
                extracted, _ = _extract_text_blocks([{"type": "text", "text": " _ \n| |\n|_|\n"}])
                self.assertTrue(extracted.startswith(" _ "), f"Lost leading space: {extracted!r}")
                with mock.patch.object(b, "_try_mcp_tool_call", return_value=(True, extracted, "mcp:demo")):
                    buf = io.StringIO()
                    with mock.patch("sys.stdout", buf):
                        b.handle("draw something")
                    self.assertIn("Baxx:\n _ \n| |\n|_|", buf.getvalue())
            finally:
                mgr.close_all()
                b.shutdown()


if __name__ == "__main__":
    unittest.main()
