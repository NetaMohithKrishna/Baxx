"""Tests for strictly isolated multi-account architecture: 2 initial accounts, growth, zero data/tool leakage."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from core.accounts import AccountManager, GENERAL_TOOLS
from core.installer import install_mcp_pack
from core.mcp.models import MCPServerConfig, MCPToolSpec
from core.subsystem_commands import handle_subsystem_command
from core.ui.server import BaxxUIApp, make_handler


class AccountsIsolationTests(unittest.TestCase):
    def _isolated_env(self, ws: Path) -> dict[str, str]:
        return {
            "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
            "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
            "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
        }

    def test_initial_startup_has_only_account1_and_new_accounts_are_general_tools_only(self):
        from baxx import Baxx

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, self._isolated_env(ws)):
                b = Baxx()
                b.quiet_telemetry = True
                try:
                    accts = b.account_manager.list_accounts()
                    self.assertEqual([a.id for a in accts], ["account_1"])
                    self.assertEqual(b.account_manager.get_active().id, "account_1")
                    self.assertFalse(accts[0].general_only)

                    # Account 1 owns non-general tools too (obsidian, rag, coding_agent)
                    self.assertTrue(b.integration_manager.is_integrated("obsidian"))
                    self.assertTrue(b.integration_manager.is_integrated("rag"))
                    self.assertTrue(b.integration_manager.is_integrated("coding_agent"))
                    self.assertEqual(b.tool_gate.check("obsidian")[0], True)

                    # Create Account 2 dynamically -> ONLY general tools exist & are allowed
                    acct2 = b.account_manager.create_account()
                    self.assertEqual(acct2.id, "account_2")
                    self.assertTrue(acct2.general_only)
                    b.switch_account("account_2")
                    reg_names = {r.name for r in b.integration_registry.all()}
                    self.assertEqual(reg_names, set(GENERAL_TOOLS) | {"baxx_qwen7b"})
                    for gt in GENERAL_TOOLS:
                        self.assertTrue(b.tool_gate.check(gt)[0], f"General tool {gt} should work in account_2")
                    self.assertFalse(b.tool_gate.check("obsidian")[0])
                    self.assertFalse(b.tool_gate.check("rag")[0])
                    self.assertFalse(b.tool_gate.check("coding_agent")[0])
                    self.assertEqual(len(b.mcp_manager.list_servers()), 0)

                    # Account 2 general tools work via handle()
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        b.handle("25 * 4")
                        b.handle("what is esp32?")
                    txt = out.getvalue()
                    self.assertIn("100", txt)
                    self.assertIn("ESP32", txt)

                    # Account 2 blocks non-general tools (/obsidian, /rag)
                    blk = io.StringIO()
                    with contextlib.redirect_stdout(blk):
                        handle_subsystem_command(b, "/obsidian list")
                        handle_subsystem_command(b, "/rag status")
                    # /obsidian list must be blocked by ToolGate
                    self.assertIn("Execution blocked: obsidian", blk.getvalue())
                finally:
                    b.shutdown()

    def test_zero_data_and_tool_mixup_across_accounts_and_growth(self):
        from baxx import Baxx

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, self._isolated_env(ws)):
                b = Baxx()
                b.quiet_telemetry = True
                try:
                    # Account 1 data: memory, persona, conversation, MCP tool, permissions
                    b.handle("remember my secret project is Apollo")
                    b.persona.learn_from_message("My name is Mohith and I live in Kurnool.", memory=b.memory)
                    b.conversation.add_user("hello from account 1")
                    b.conversation.add_assistant("hi Mohith!")

                    # Add MCP server in Account 1 only
                    b.mcp_manager.add_server(MCPServerConfig(name="art", transport="stdio", command=["/bin/true"], enabled=True))
                    b.mcp_manager._tools_cache["art"] = [MCPToolSpec(server_name="art", name="text2art", description="ASCII art")]
                    b.mcp_manager.approve_server(
                        "art",
                        policy="allow",
                        integration_manager=b.integration_manager,
                        capability_registry=b.capability_registry,
                        activation_manager=b.activation_manager,
                        permission_policy=b.tool_gate.policy,
                    )
                    self.assertIn("Apollo", json.dumps(b.memory.current()))

                    # Create Account 2 -> zero leakage of memory, persona, conversation, MCP servers, or permissions
                    acct2 = b.account_manager.create_account()
                    b.switch_account(acct2.id)
                    self.assertEqual(b.conversation.get_messages(), [])
                    self.assertNotIn("Apollo", json.dumps(b.memory.current()))
                    self.assertEqual(b.persona.state.user_name, "")
                    self.assertEqual(b.persona.state.location, "")
                    self.assertEqual(len(b.mcp_manager.list_servers()), 0)
                    self.assertIsNone(b.mcp_manager.get_server("art"))

                    # Account 2 saves its own distinct memory & persona
                    b.handle("remember favorite color is teal")
                    b.persona.learn_from_message("Call me Alex and I live in Pune.", memory=b.memory)

                    # User creates Account 3 via CLI -> starts clean with ONLY general tools and zero leaked data
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        self.assertTrue(handle_subsystem_command(b, "/account create Work"))
                    self.assertEqual(len(b.account_manager.list_accounts()), 3)
                    acct3 = b.account_manager.get_active()
                    self.assertEqual(acct3.name, "Work")
                    self.assertTrue(acct3.general_only)
                    self.assertNotIn("Apollo", json.dumps(b.memory.current()))
                    self.assertNotIn("teal", json.dumps(b.memory.current()))
                    self.assertEqual(b.persona.state.user_name, "")
                    self.assertFalse(b.tool_gate.check("obsidian")[0])

                    # Switching back to Account 1 restores Account 1's intact state
                    b.switch_account("account_1")
                    self.assertIn("Apollo", json.dumps(b.memory.current()))
                    self.assertNotIn("teal", json.dumps(b.memory.current()))
                    self.assertEqual(b.persona.state.user_name, "Mohith")
                    self.assertIsNotNone(b.mcp_manager.get_server("art"))
                finally:
                    b.shutdown()

    def test_web_ui_accounts_endpoints_and_tool_isolation(self):
        from baxx import Baxx

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, self._isolated_env(ws)):
                b = Baxx()
                b.quiet_telemetry = True
                app = BaxxUIApp(baxx=b)
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                port = httpd.server_address[1]
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                base = f"http://127.0.0.1:{port}"
                try:
                    with urllib.request.urlopen(f"{base}/") as resp:
                        csrf = re.search(r'<meta name="baxx-csrf" content="([^"]+)">', resp.read().decode("utf-8")).group(1)

                    def get(path: str):
                        with urllib.request.urlopen(f"{base}{path}") as r:
                            return json.loads(r.read().decode("utf-8"))

                    def post(path: str, obj: dict):
                        req = urllib.request.Request(
                            f"{base}{path}",
                            data=json.dumps(obj).encode("utf-8"),
                            headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf},
                            method="POST",
                        )
                        with urllib.request.urlopen(req) as r:
                            return json.loads(r.read().decode("utf-8"))

                    # Initial startup has only account_1
                    listed = get("/api/accounts")
                    self.assertEqual([a["id"] for a in listed["accounts"]], ["account_1"])
                    self.assertEqual(listed["active_id"], "account_1")

                    # Account 1 can write a note & index RAG doc
                    post("/api/notes", {"name": "a1_secret", "content": "account 1 private note"})
                    a1_notes = get("/api/notes")
                    self.assertIn("a1_secret.md", a1_notes["notes"])

                    # Install math_solver inside Account 1 only (data_root isolated)
                    install_mcp_pack(
                        "math_solver",
                        mcp_manager=b.mcp_manager,
                        integration_manager=b.integration_manager,
                        capability_registry=b.capability_registry,
                        activation_manager=b.activation_manager,
                        permission_policy=b.tool_gate.policy,
                        repo_installer=app.installer,
                        data_root=b.account_paths.root,
                        auto_approve=True,
                    )
                    tools_1 = {t["name"] for t in get("/api/tools")["tools"]}
                    self.assertIn("mcp:math_solver", tools_1)
                    self.assertIn("obsidian", tools_1)

                    # Create Account 2 -> only general tools + baxx_qwen7b, obsidian blocked (403)
                    c2 = post("/api/accounts", {})
                    self.assertEqual(c2["active_id"], "account_2")
                    tools_2 = {t["name"] for t in get("/api/tools")["tools"]}
                    self.assertEqual(tools_2, set(GENERAL_TOOLS) | {"baxx_qwen7b"})
                    self.assertNotIn("mcp:math_solver", tools_2)

                    notes_2 = get("/api/notes")
                    self.assertFalse(notes_2["enabled"])
                    self.assertEqual(notes_2["notes"], [])

                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        post("/api/notes", {"name": "blocked", "content": "should fail"})
                    self.assertEqual(ctx.exception.code, 403)

                    # Account 2 enables obsidian independently via /api/tools/approve -> owns private vault
                    post("/api/tools/approve", {"tool": "obsidian", "policy": "allow"})
                    post("/api/notes", {"name": "a2_only", "content": "account 2 private note"})
                    notes_2_after = get("/api/notes")
                    self.assertTrue(notes_2_after["enabled"])
                    self.assertEqual(notes_2_after["notes"], ["a2_only.md"])
                    self.assertNotIn("a1_secret.md", notes_2_after["notes"])

                    # User creates Account 3, renames it, then deletes it cleanly (also can delete account_2)
                    c3 = post("/api/accounts", {"name": "Extra"})
                    aid3 = c3["account"]["id"]
                    self.assertTrue(c3["account"]["general_only"])
                    self.assertEqual(len(get("/api/accounts")["accounts"]), 3)
                    post("/api/accounts/rename", {"id": aid3, "name": "Renamed Extra"})
                    d3 = post("/api/accounts/delete", {"id": aid3})
                    self.assertTrue(d3["deleted"])
                    self.assertEqual(len(get("/api/accounts")["accounts"]), 2)
                    d2 = post("/api/accounts/delete", {"id": "account_2"})
                    self.assertTrue(d2["deleted"])
                    self.assertEqual(len(get("/api/accounts")["accounts"]), 1)
                finally:
                    app._closed.set()
                    app.notify_change()
                    httpd.shutdown()
                    httpd.server_close()
                    b.shutdown()


if __name__ == "__main__":
    unittest.main()
