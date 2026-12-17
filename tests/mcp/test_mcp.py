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

    def test_vault_env_injection_and_github_mcp_pack(self):
        import base64
        import os
        from core.installer.catalog import install_mcp_pack
        from core.vault import SecretVault
        from tools.mcp_servers import github_mcp

        _ENV_PROBE_SERVER = r'''
import json, os, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, mid = msg.get("method"), msg.get("id")
    if m == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "envprobe"}}}), flush=True)
    elif m == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "get_tok", "description": "Read env", "inputSchema": {"type": "object", "properties": {}}}]}}), flush=True)
    elif m == "tools/call":
        tok = os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "")
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": tok or "UNSET"}], "isError": False}}), flush=True)
'''
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            probe = ws / "probe.py"
            probe.write_text(_ENV_PROBE_SERVER, encoding="utf-8")

            with self.assertRaises(ValueError):
                MCPServerConfig(
                    name="bad",
                    transport="stdio",
                    command=[sys.executable, str(probe)],
                    vault_env={"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_plaintext_not_allowed"},
                ).validate()

            sv = SecretVault(path=ws / "secrets.vault.enc", obsidian_dir=ws / "vault")
            sv.init_vault("McpVault!2026")
            sv.set_entry("github", "api_key", {"api_key": "ghp_secret_vault_token_123"}, url="https://api.github.com")
            sv.lock()

            cfg_file = ws / "servers.json"
            mgr = MCPManager(config_path=cfg_file, secret_vault=sv)
            mgr.add_server(MCPServerConfig(
                name="envprobe",
                transport="stdio",
                command=[sys.executable, str(probe)],
                vault_env={"GITHUB_PERSONAL_ACCESS_TOKEN": "vault://github"},
            ))
            # Never persists raw secret in servers.json
            saved_txt = cfg_file.read_text(encoding="utf-8")
            self.assertIn("vault://github", saved_txt)
            self.assertNotIn("ghp_secret_vault_token_123", saved_txt)

            try:
                # While vault is locked, token stays unset
                r_locked = mgr.call_tool("envprobe", "get_tok", {})
                self.assertTrue(r_locked.ok)
                self.assertEqual(r_locked.text, "UNSET")

                # Once unlocked, MCPManager automatically reconnects with Vault secret in memory
                sv.unlock("McpVault!2026")
                r_unlocked = mgr.call_tool("envprobe", "get_tok", {})
                self.assertTrue(r_unlocked.ok)
                self.assertEqual(r_unlocked.text, "ghp_secret_vault_token_123")

                # Lock clears child subprocess immediately
                sv.lock()
                disconnected = mgr.disconnect_vault_servers()
                self.assertEqual(disconnected, 1)
                self.assertFalse(mgr.is_connected("envprobe"))
            finally:
                mgr.close_all()

            # Install github MCP pack via catalog (discovers all 7 tools offline; defaults to deny)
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
            mgr2 = MCPManager(config_path=ws / "servers_gh.json", secret_vault=sv)
            try:
                inst = install_mcp_pack(
                    "github",
                    mcp_manager=mgr2,
                    integration_manager=im,
                    capability_registry=cr,
                    activation_manager=am,
                    permission_policy=gate.policy,
                    data_root=ws,
                    auto_approve=False,
                    discover=True,
                )
                self.assertEqual(inst["tool"], "mcp:github")
                self.assertEqual(inst["policy"], "deny")
                self.assertEqual(
                    set(inst["discovered_tools"]),
                    {
                        "search_repos", "get_repo", "list_repo_files", "get_file_content",
                        "list_issues_prs", "get_pr_or_issue", "create_issue",
                    },
                )
                gh_cfg = mgr2.get_server("github")
                self.assertEqual(gh_cfg.vault_env, {"GITHUB_PERSONAL_ACCESS_TOKEN": "vault://github"})
                self.assertTrue(gh_cfg.allow_network)
            finally:
                mgr2.close_all()

            # Test all 7 github_mcp handlers offline with mocked opener + security validation
            calls = []

            class _FakeResp:
                def __init__(self, obj):
                    self._raw = json.dumps(obj).encode("utf-8")
                def read(self, n=-1):
                    return self._raw[:n] if n and n > 0 else self._raw
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False

            class _FakeOpener:
                def open(self, req, timeout=15):
                    calls.append((req.get_method(), req.full_url, req.headers.get("Authorization")))
                    u = req.full_url
                    if "/search/repositories" in u:
                        return _FakeResp({"total_count": 1, "items": [{"full_name": "octocat/Hello-World", "stargazers_count": 42, "language": "Python", "default_branch": "main", "html_url": "https://github.com/octocat/Hello-World"}]})
                    if u.endswith("/repos/octocat/Hello-World"):
                        return _FakeResp({"full_name": "octocat/Hello-World", "default_branch": "main", "stargazers_count": 42, "forks_count": 5, "open_issues_count": 2, "language": "Python", "topics": ["demo"], "license": {"spdx_id": "MIT"}, "html_url": "https://github.com/octocat/Hello-World"})
                    if "/contents/README.md" in u:
                        return _FakeResp({"type": "file", "path": "README.md", "sha": "abc", "size": 5, "content": base64.b64encode(b"hello").decode("ascii")})
                    if "/contents" in u:
                        return _FakeResp([{"name": "README.md", "path": "README.md", "type": "file", "size": 5}])
                    if "/issues/7" in u:
                        return _FakeResp({"number": 7, "title": "Fix bug", "state": "open", "user": {"login": "alice"}, "body": "patch", "labels": [{"name": "bug"}], "pull_request": {}, "html_url": "https://github.com/octocat/Hello-World/pull/7"})
                    if "/pulls/7/files" in u:
                        return _FakeResp([{"filename": "app.py", "status": "modified", "additions": 3, "deletions": 1, "patch": "+ok"}])
                    if req.get_method() == "POST" and u.endswith("/issues"):
                        return _FakeResp({"number": 99, "title": "New Issue", "state": "open", "html_url": "https://github.com/octocat/Hello-World/issues/99"})
                    if "/issues" in u:
                        return _FakeResp([{"number": 7, "title": "Fix bug", "state": "open", "user": {"login": "alice"}, "comments": 1, "pull_request": {}, "html_url": "https://github.com/octocat/Hello-World/pull/7"}])
                    return _FakeResp({})

            op = _FakeOpener()
            self.assertEqual(github_mcp.tool_search_repos({"query": "hello"}, opener=op)["items"][0]["full_name"], "octocat/Hello-World")
            self.assertEqual(github_mcp.tool_get_repo({"owner": "octocat", "repo": "Hello-World"}, opener=op)["license"], "MIT")
            self.assertEqual(github_mcp.tool_list_repo_files({"owner": "octocat", "repo": "Hello-World"}, opener=op)["entries"][0]["name"], "README.md")
            self.assertEqual(github_mcp.tool_get_file_content({"owner": "octocat", "repo": "Hello-World", "path": "README.md"}, opener=op)["content"], "hello")
            self.assertEqual(github_mcp.tool_list_issues_prs({"owner": "octocat", "repo": "Hello-World"}, opener=op)["items"][0]["kind"], "pr")
            pr = github_mcp.tool_get_pr_or_issue({"owner": "octocat", "repo": "Hello-World", "number": 7, "include_files": True}, opener=op)
            self.assertEqual(pr["changed_files"][0]["filename"], "app.py")

            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    github_mcp.tool_create_issue({"owner": "octocat", "repo": "Hello-World", "title": "Need token"}, opener=op)
            with mock.patch.dict(os.environ, {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_tok_xyz"}, clear=False):
                created = github_mcp.tool_create_issue({"owner": "octocat", "repo": "Hello-World", "title": "New Issue", "labels": ["bug"]}, opener=op)
                self.assertTrue(created["created"])
                self.assertEqual(created["number"], 99)

            with self.assertRaises(ValueError):
                github_mcp.tool_get_file_content({"owner": "octocat", "repo": "Hello-World", "path": "../../etc/passwd"}, opener=op)
            self.assertIn("[REDACTED_GITHUB_TOKEN]", github_mcp._redact_token("bad token ghp_secret12345"))

    def test_structured_tool_schema_validation_and_repair_retry(self):
        from core.mcp.intent_router import extract_json_object, validate_tool_arguments

        obj = extract_json_object('Sure! ```json\n{"server": "demo", "tool": "add_numbers", "arguments": {"a": "3", "b": 4}}\n```')
        self.assertEqual(obj["tool"], "add_numbers")

        schema = {
            "type": "object",
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
            "required": ["a", "b"],
            "additionalProperties": False,
        }
        ok_bad, _, err_bad = validate_tool_arguments(schema, {"a": "3"})
        self.assertFalse(ok_bad)
        self.assertIn("b", err_bad)

        ok_good, coerced, err_good = validate_tool_arguments(schema, {"a": "3", "b": "4", "extra": 99})
        self.assertTrue(ok_good, err_good)
        self.assertEqual(coerced, {"a": 3, "b": 4})

    def test_stdio_client_npx_prefer_offline_and_clean_close(self):
        from core.mcp.client import MCPStdioClient
        from core.mcp.models import MCPServerConfig

        seen: dict[str, object] = {}

        class _DummyPipe:
            def close(self):
                pass
            def __iter__(self):
                return iter(())

        class _DummyProc:
            stdin = _DummyPipe()
            stdout = _DummyPipe()
            stderr = _DummyPipe()
            def poll(self):
                return None
            def terminate(self):
                seen["terminated_before_close"] = True
            def wait(self, timeout=None):
                return 0

        cfg = MCPServerConfig(name="npx_test", transport="stdio", command=["/usr/bin/npx", "-y", "demo-pkg"])
        client = MCPStdioClient(cfg)

        def _fake_popen(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["env"] = kwargs.get("env")
            return _DummyProc()

        with mock.patch("core.mcp.client.wrap_sandbox_command", side_effect=lambda c, **_k: (list(c), False)):
            with mock.patch("core.mcp.client.subprocess.Popen", side_effect=_fake_popen):
                client._ensure_started()
                client.close()

        self.assertEqual(seen["cmd"][:3], ["/usr/bin/npx", "--prefer-offline", "-y"])
        self.assertEqual(seen["env"].get("npm_config_prefer_offline"), "true")
        self.assertEqual(seen["env"].get("npm_config_update_notifier"), "false")
        self.assertTrue(seen.get("terminated_before_close"))


if __name__ == "__main__":
    unittest.main()
