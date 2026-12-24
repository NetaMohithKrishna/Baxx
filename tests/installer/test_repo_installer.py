"""Tests for safe Git repo archive installer, permission cycle gate, Web UI server, and /ui command."""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.activation.manager import ActivationManager
from core.agents.test_runner import TestRunner
from core.installer import RepoInstaller, safe_extract_archive
from core.integration.manager import IntegrationManager
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.integration.tool_gate import ToolGate
from core.mcp import MCPManager, MCPServerConfig, MCPStdioClient
from core.mcp.client import MCPError
from core.resources.capabilities import CapabilityRegistry
from core.resources.manager import ResourceManager
from core.resources.registry import ResourceRegistry
from core.subsystem_commands import handle_subsystem_command
from core.ui.server import BaxxUIApp, make_handler
from http.server import ThreadingHTTPServer
from tools.obsidian import ObsidianVault
import threading


def _make_zip_bytes(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _make_targz_bytes(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def _build_stack(ws: Path):
    ir = IntegrationRegistry(path=str(ws / "integration_registry.json"))
    im = IntegrationManager(registry=ir)
    cr = CapabilityRegistry(integration_registry=ir, path=str(ws / "capabilities.json"))
    rm = ResourceManager(ResourceRegistry(), cr)
    am = ActivationManager(ir, cr, rm, path=str(ws / "activation.json"))
    perm_path = ws / "permissions.json"
    audit_path = ws / "audit.jsonl"
    gate = ToolGate(
        activation=am,
        integration=im,
        mode="enforce",
        permissions_path=perm_path,
        audit_path=audit_path,
    )
    mcp = MCPManager(config_path=ws / "servers.json")
    installer = RepoInstaller(
        staging_dir=ws / "staging",
        install_dir=ws / "installed_tools",
        audit_path=audit_path,
    )
    return ir, im, cr, am, gate, mcp, installer


def _encode_multipart(fields: dict[str, str], field_name: str, filename: str, data: bytes) -> tuple[str, bytes]:
    boundary = "----BaxxTestBoundary123456"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                f"{v}\r\n"
            ).encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        + data
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


class RepoInstallerAndUITests(unittest.TestCase):
    def test_archive_traversal_and_symlink_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)

            # Zip-Slip attempt
            bad_zip = ws / "slip.zip"
            bad_zip.write_bytes(_make_zip_bytes({"../evil.py": "print('pwn')"}))
            with self.assertRaises(PermissionError):
                safe_extract_archive(bad_zip, ws / "out_zip")

            # Tar-Slip attempt
            bad_tar = ws / "slip.tar.gz"
            bad_tar.write_bytes(_make_targz_bytes({"../../evil.py": "print('pwn')"}))
            with self.assertRaises(PermissionError):
                safe_extract_archive(bad_tar, ws / "out_tar")

            # Tar symlink attempt
            sym_tar = ws / "sym.tar.gz"
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                ti = tarfile.TarInfo(name="leak")
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            sym_tar.write_bytes(buf.getvalue())
            with self.assertRaises(PermissionError):
                safe_extract_archive(sym_tar, ws / "out_sym")

    def test_inspect_zip_and_targz_static_no_execution_and_ssrf_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _, _, _, _, _, _, installer = _build_stack(ws)
            marker = ws / "MUST_NOT_EXIST"

            # Native MCP Python repo in .zip with side-effect code that must NOT run
            zpath = ws / "native_mcp.zip"
            zpath.write_bytes(
                _make_zip_bytes(
                    {
                        "native-mcp-main/pyproject.toml": '[project]\nname = "native-tool"\nversion = "1.2.3"\n',
                        "native-mcp-main/server.py": (
                            "import subprocess\n"
                            "from pathlib import Path\n"
                            f"Path({str(marker)!r}).write_text('executed')\n"
                            "# uses FastMCP\n"
                            "def ping():\n"
                            "    return 'pong'\n"
                        ),
                    }
                )
            )

            # Private URL must be rejected
            with self.assertRaises(PermissionError):
                installer.inspect_archive(zpath, repo_url="http://127.0.0.1:9000/repo.git")

            prop = installer.inspect_archive(zpath, repo_url="https://github.com/example/native-tool")
            self.assertFalse(marker.exists(), "Static inspect must never execute repo code")
            self.assertEqual(prop.tool_name, "native-tool")
            self.assertEqual(prop.version, "1.2.3")
            self.assertEqual(prop.detected_kind, "mcp_python")
            self.assertEqual(prop.entrypoint, "server.py")
            self.assertTrue(any("subprocess" in w for w in prop.security_warnings))
            installer.discard_staging(prop.staging_id)

            # Plain Python library inside .tar.gz
            tpath = ws / "text_ops.tar.gz"
            tpath.write_bytes(
                _make_targz_bytes(
                    {
                        "text-ops-main/README.md": "# Title\nUseful text utilities for Baxx.\n",
                        "text-ops-main/ops.py": (
                            "def slugify(text):\n"
                            '    """Convert text to lowercase slug."""\n'
                            "    return text.strip().lower().replace(' ', '-')\n"
                        ),
                    }
                )
            )
            prop2 = installer.inspect_archive(tpath, repo_url="https://github.com/example/text-ops")
            self.assertEqual(prop2.detected_kind, "python_library")
            self.assertEqual(prop2.tool_name, "text-ops")
            self.assertIn("Useful text utilities for Baxx.", prop2.description)
            self.assertIn("mcp:text-ops:slugify", prop2.proposed_capabilities)

    def test_verify_install_waits_for_permission_before_capability_registry_and_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ir, im, cr, am, gate, mcp, installer = _build_stack(ws)

            tpath = ws / "slugger.tar.gz"
            tpath.write_bytes(
                _make_targz_bytes(
                    {
                        "slugger-main/ops.py": (
                            "def slugify(text):\n"
                            '    """Convert text to slug."""\n'
                            "    return str(text).strip().lower().replace(' ', '-')\n"
                        ),
                    }
                )
            )
            prop = installer.inspect_archive(tpath, repo_url="https://github.com/example/slugger")

            # User verifies details -> installs on disk, STILL LOCKED / NOT in cycle
            install_res = installer.verify_and_install(
                staging_id=prop.staging_id,
                verified={
                    "tool_name": "slugger",
                    "version": "0.2.0",
                    "description": "Verified slug tool",
                    "repo_url": "https://github.com/example/slugger",
                    "detected_kind": prop.detected_kind,
                    "entrypoint": prop.entrypoint,
                },
                integration_manager=im,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            self.assertEqual(install_res["tool"], "mcp:slugger")
            self.assertFalse(install_res["capability_registry_registered"])
            self.assertEqual(install_res["permission"], "deny")

            # Integration exists only as AWAITING_APPROVAL, not INTEGRATED
            rec = ir.get("mcp:slugger")
            self.assertIsNotNone(rec)
            self.assertEqual(rec.state, IntegrationState.AWAITING_APPROVAL)
            self.assertFalse(im.is_integrated("mcp:slugger"))

            # CapabilityRegistry MUST NOT contain its capabilities yet
            self.assertEqual(cr.all(), ())
            self.assertEqual(list(cr.providers("mcp:slugger:slugify")), [])

            # Even though installed in servers.json, Baxx MUST NOT treat it as active in cycle
            self.assertFalse(
                mcp.has_active_tools(
                    integration_manager=im,
                    capability_registry=cr,
                    permission_policy=gate.policy,
                )
            )
            self.assertEqual(
                mcp.format_tools_for_llm(
                    integration_manager=im,
                    capability_registry=cr,
                    permission_policy=gate.policy,
                ),
                "",
            )
            ok, _ = gate.check("mcp:slugger")
            self.assertFalse(ok)

            # Step 3a: User grants permission with 'ask' -> enters CapabilityRegistry, prompts in non-TTY
            grant_ask = installer.grant_permission(
                "mcp:slugger",
                policy="ask",
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            self.assertEqual(grant_ask["policy"], "ask")
            self.assertTrue(im.is_integrated("mcp:slugger"))
            self.assertIn("mcp:slugger:slugify", [b.capability for b in cr.all()])
            self.assertTrue(
                mcp.has_active_tools(
                    integration_manager=im,
                    capability_registry=cr,
                    permission_policy=gate.policy,
                )
            )
            with mock.patch("sys.stdin.isatty", return_value=False):
                ok_ask, reason_ask = gate.check("mcp:slugger")
                self.assertFalse(ok_ask)
                self.assertEqual(reason_ask, "policy:confirmation-denied")

            # Step 3b: User grants 'allow' -> executes auto-generated MCP wrapper tool end-to-end
            installer.grant_permission(
                "mcp:slugger",
                policy="allow",
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            call_res = mcp.call_tool(
                "slugger",
                "slugify",
                {"text": "Hello Baxx World"},
                tool_gate=gate,
                integration_manager=im,
            )
            self.assertTrue(call_res.ok, call_res.error)
            self.assertEqual(call_res.text, "hello-baxx-world")

            # Step 4: Revoke -> removed from cycle and blocked
            installer.revoke_permission(
                "mcp:slugger",
                activation_manager=am,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            self.assertFalse(
                mcp.has_active_tools(
                    integration_manager=im,
                    capability_registry=cr,
                    permission_policy=gate.policy,
                )
            )
            blocked_res = mcp.call_tool(
                "slugger",
                "slugify",
                {"text": "Blocked"},
                tool_gate=gate,
                integration_manager=im,
            )
            self.assertFalse(blocked_res.ok)
            mcp.close_all()

    def test_web_ui_http_endpoints_and_ui_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ir, im, cr, am, gate, mcp, installer = _build_stack(ws)
            fake_baxx = SimpleNamespace(
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
                tool_gate=gate,
                mcp_manager=mcp,
            )
            app = BaxxUIApp(baxx=fake_baxx, installer=installer)
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"

                # GET / serves HTML with per-session CSRF meta tag
                with urllib.request.urlopen(f"{base}/") as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn("Baxx", html)
                    m_csrf = re.search(r'<meta name="baxx-csrf" content="([^"]+)">', html)
                    self.assertIsNotNone(m_csrf)
                    csrf_token = m_csrf.group(1)

                # Host header check blocks non-local Host
                req_bad = urllib.request.Request(f"{base}/api/tools", headers={"Host": "evil.example"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_bad)
                self.assertEqual(ctx.exception.code, 403)

                # POST without CSRF token is blocked (403)
                req_nocsrf = urllib.request.Request(
                    f"{base}/api/tools/approve",
                    data=json.dumps({"tool": "mcp:greeter", "policy": "allow"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_nc:
                    urllib.request.urlopen(req_nocsrf)
                self.assertEqual(ctx_nc.exception.code, 403)

                # POST with foreign Origin is blocked (403)
                req_origin = urllib.request.Request(
                    f"{base}/api/tools/approve",
                    data=json.dumps({"tool": "mcp:greeter", "policy": "allow"}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "X-Baxx-CSRF": csrf_token,
                        "Origin": "https://evil.example",
                    },
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_or:
                    urllib.request.urlopen(req_origin)
                self.assertEqual(ctx_or.exception.code, 403)

                # GET /favicon.ico returns 204 and /api/health reports status
                with urllib.request.urlopen(f"{base}/favicon.ico") as resp:
                    self.assertEqual(resp.status, 204)
                with urllib.request.urlopen(f"{base}/api/health") as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(health["ok"])
                    self.assertIn("sandbox_mode", health)

                # POST /api/repo/inspect multipart .zip (including Windows path filename & multiple functions)
                zbytes = _make_zip_bytes(
                    {
                        "greeter-main/greet.py": (
                            "def hello(name):\n"
                            "    return f'hi {name}'\n"
                            "def unused_helper():\n"
                            "    return 'skip'\n"
                        )
                    }
                )
                ctype, body = _encode_multipart(
                    {"repo_url": "https://github.com/example/greeter"},
                    "archive",
                    r"C:\downloads\greeter.zip",
                    zbytes,
                )
                req_insp = urllib.request.Request(
                    f"{base}/api/repo/inspect",
                    data=body,
                    headers={"Content-Type": ctype, "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_insp) as resp:
                    insp_data = json.loads(resp.read().decode("utf-8"))
                prop = insp_data["proposal"]
                self.assertEqual(prop["tool_name"], "greeter")

                # Reject empty selected_functions list cleanly (400)
                req_empty_fn = urllib.request.Request(
                    f"{base}/api/repo/verify-install",
                    data=json.dumps(
                        {
                            "staging_id": prop["staging_id"],
                            "tool_name": "greeter",
                            "selected_functions": [],
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_empty:
                    urllib.request.urlopen(req_empty_fn)
                self.assertEqual(ctx_empty.exception.code, 400)

                # POST /api/repo/verify-install selecting only 'hello'
                req_inst = urllib.request.Request(
                    f"{base}/api/repo/verify-install",
                    data=json.dumps(
                        {
                            "staging_id": prop["staging_id"],
                            "tool_name": "greeter",
                            "description": "Greeter tool",
                            "repo_url": "https://github.com/example/greeter",
                            "selected_functions": ["hello"],
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_inst) as resp:
                    inst_res = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(inst_res["capability_registry_registered"])

                # POST /api/tools/test dry-run discovery stays locked
                req_dry = urllib.request.Request(
                    f"{base}/api/tools/test",
                    data=json.dumps({"tool": "mcp:greeter"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_dry) as resp:
                    dry_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(dry_res["still_locked"])
                self.assertEqual([t["name"] for t in dry_res["discovered_tools"]], ["hello"])

                # GET /api/tools shows awaiting approval & not in CapabilityRegistry
                with urllib.request.urlopen(f"{base}/api/tools") as resp:
                    tools_res = json.loads(resp.read().decode("utf-8"))
                entry = next(x for x in tools_res["tools"] if x["name"] == "mcp:greeter")
                self.assertEqual(entry["permission"], "deny")
                self.assertFalse(entry["in_capability_registry"])

                # POST /api/tools/approve with ask
                req_app = urllib.request.Request(
                    f"{base}/api/tools/approve",
                    data=json.dumps({"tool": "mcp:greeter", "policy": "ask"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_app) as resp:
                    app_res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(app_res["policy"], "ask")
                self.assertIn("mcp:greeter:hello", [b.capability for b in cr.all()])

                # GET /api/audit has recorded events
                with urllib.request.urlopen(f"{base}/api/audit") as resp:
                    audit_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(len(audit_res["events"]) >= 2)

                # POST /api/tools/uninstall clears CapabilityRegistry & IntegrationRegistry
                req_un = urllib.request.Request(
                    f"{base}/api/tools/uninstall",
                    data=json.dumps({"tool": "mcp:greeter"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_un) as resp:
                    un_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(un_res["removed"])
                self.assertEqual(cr.all(), ())
                self.assertIsNone(ir.get("mcp:greeter"))

                # POST /api/ui/shutdown stops server from browser button cleanly
                req_shut = urllib.request.Request(
                    f"{base}/api/ui/shutdown",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_shut) as resp:
                    shut_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(shut_res["closing"])
            finally:
                mcp.close_all()
                httpd.shutdown()
                httpd.server_close()

        # Test /ui and /ui stop command handler
        cli_baxx = SimpleNamespace()
        with mock.patch("core.ui.server.start_ui_server") as m_start:
            mock_srv = mock.MagicMock()
            m_start.return_value = (mock_srv, "http://127.0.0.1:8765")
            self.assertTrue(handle_subsystem_command(cli_baxx, "/ui"))
            m_start.assert_called_once()
            self.assertIs(cli_baxx._ui_server, mock_srv)
            self.assertTrue(handle_subsystem_command(cli_baxx, "/ui stop"))
            mock_srv.shutdown.assert_called_once()
            self.assertIsNone(cli_baxx._ui_server)

    def test_security_isolation_env_stripping_entrypoint_src_layout_and_cli_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ir, im, cr, am, gate, mcp, installer = _build_stack(ws)

            # 1. JS static risk warnings + entrypoint traversal blocked
            js_zip = ws / "node_tool.zip"
            js_zip.write_bytes(
                _make_zip_bytes(
                    {
                        "js-tool/package.json": json.dumps(
                            {
                                "name": "js-tool",
                                "version": "1.0.0",
                                "dependencies": {"@modelcontextprotocol/sdk": "^1.0.0"},
                            }
                        ),
                        "js-tool/index.js": "const cp = require('child_process'); console.log(process.env.GROQ_API_KEY);\n",
                    }
                )
            )
            p_js = installer.inspect_archive(js_zip, repo_url="https://github.com/example/js-tool")
            self.assertEqual(p_js.detected_kind, "mcp_node")
            self.assertTrue(any("child_process" in w for w in p_js.security_warnings))
            with self.assertRaises(PermissionError):
                installer.verify_and_install(
                    staging_id=p_js.staging_id,
                    verified={"tool_name": "js-tool", "entrypoint": "../../evil.js"},
                    integration_manager=im,
                    mcp_manager=mcp,
                    permission_policy=gate.policy,
                )
            installer.discard_staging(p_js.staging_id)

            # 2. src/ layout Python repo generates working MCP wrapper
            src_zip = ws / "src_pkg.zip"
            src_zip.write_bytes(
                _make_zip_bytes(
                    {
                        "my-lib/src/mypkg/calc.py": (
                            "def double(n, prefix='val:'):\n"
                            "    return f'{prefix}{int(n) * 2}'\n"
                        )
                    }
                )
            )
            p_src = installer.inspect_archive(src_zip, repo_url="https://github.com/example/my-lib")
            installer.verify_and_install(
                staging_id=p_src.staging_id,
                verified={"tool_name": "mylib"},
                integration_manager=im,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            installer.grant_permission(
                "mcp:mylib",
                policy="allow",
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            r_src = mcp.call_tool("mylib", "double", {"n": "21", "prefix": None, "extra_ignored": 1}, tool_gate=gate, integration_manager=im)
            self.assertTrue(r_src.ok, r_src.error)
            self.assertEqual(r_src.text, "val:42")
            mcp.close_all()

            # 3. MCPStdioClient & TestRunner strip parent API keys/secrets from child env
            env_srv = ws / "env_probe.py"
            env_srv.write_text(
                "import json, os, sys\n"
                "for line in sys.stdin:\n"
                "    m = json.loads(line)\n"
                "    rid = m.get('id')\n"
                "    if rid is None: continue\n"
                "    if m['method'] == 'initialize': res = {'protocolVersion': '2025-03-26', 'capabilities': {}}\n"
                "    elif m['method'] == 'tools/call':\n"
                "        leaked = {k: v for k, v in os.environ.items() if 'API_KEY' in k or 'SECRET' in k}\n"
                "        res = {'content': [{'type': 'text', 'text': json.dumps(leaked)}], 'isError': False}\n"
                "    else: res = {'tools': []}\n"
                "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': rid, 'result': res}) + '\\n'); sys.stdout.flush()\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"GROQ_API_KEY": "gsk_leak_test_1234567890", "OPENAI_API_KEY": "sk-leak-1234567890"}):
                c = MCPStdioClient(MCPServerConfig(name="probe", command=[sys.executable, str(env_srv)]))
                try:
                    out = c.call_tool("check", {})
                    self.assertTrue(out.ok, out.error)
                    self.assertEqual(out.text, "{}")
                finally:
                    c.close()

                # Blocked LD_PRELOAD injection in config.env
                bad_env_client = MCPStdioClient(
                    MCPServerConfig(name="badenv", command=[sys.executable, str(env_srv)], env={"LD_PRELOAD": "/tmp/evil.so"})
                )
                with self.assertRaises(MCPError):
                    bad_env_client.initialize()

                # TestRunner also strips parent secrets
                tr = TestRunner()
                tres = tr.run([sys.executable, "-c", "import os; print(os.environ.get('GROQ_API_KEY', 'CLEAN'))"], cwd=str(ws))
                self.assertTrue(tres.passed)
                self.assertEqual(tres.output.strip(), "CLEAN")

            # 4. ObsidianVault blocks symlink notes
            vault_dir = ws / "vault"
            vault = ObsidianVault(vault_path=vault_dir)
            secret_file = ws / "secret.md"
            secret_file.write_text("TOP_SECRET", encoding="utf-8")
            try:
                (vault_dir / "escape.md").symlink_to(secret_file)
                with self.assertRaises(PermissionError):
                    vault.read_note("escape")
                self.assertEqual(vault.list_notes(), [])
            except OSError:
                pass  # platform does not permit symlinks

            # 5. CLI /agents and /obsidian fail closed under ToolGate
            cli_baxx = SimpleNamespace(tool_gate=gate)
            self.assertTrue(handle_subsystem_command(cli_baxx, "/agents write app | pytest"))
            self.assertTrue(handle_subsystem_command(cli_baxx, "/obsidian read secret"))
            self.assertTrue(handle_subsystem_command(cli_baxx, "/rag query something"))

    def test_bwrap_sandbox_command_and_enforce_mode(self):
        from core.mcp.client import build_bwrap_command

        with tempfile.TemporaryDirectory() as tmp:
            tool_dir = Path(tmp) / "installed_tools" / "demo"
            tool_dir.mkdir(parents=True)
            argv = build_bwrap_command(
                [sys.executable, str(tool_dir / "srv.py")],
                allow_network=False,
                extra_ro_dirs=[tool_dir],
                cwd=str(tool_dir),
            )
            self.assertIn("--unshare-pid", argv)
            self.assertIn("--unshare-net", argv)
            self.assertIn("--tmpfs", argv)
            self.assertIn("/home", argv)
            self.assertIn(str(tool_dir.resolve()), argv)
            self.assertNotIn(str(Path.home().resolve()), argv)
            # --tmpfs /home MUST precede extra_ro_dirs so paths under /home are not masked
            home_idx = argv.index("/home")
            tool_idx = argv.index(str(tool_dir.resolve()))
            self.assertLess(home_idx, tool_idx)

            argv_net = build_bwrap_command(
                [sys.executable, str(tool_dir / "srv.py")],
                allow_network=True,
                extra_ro_dirs=[tool_dir],
            )
            self.assertNotIn("--unshare-net", argv_net)

            # Enforce mode fails closed if bwrap namespaces are unavailable
            c = MCPStdioClient(MCPServerConfig(name="strict", command=[sys.executable, "-c", "pass"]))
            with mock.patch.dict(os.environ, {"BAXX_MCP_SANDBOX": "enforce"}):
                with mock.patch("core.mcp.client.is_bwrap_available", return_value=False):
                    with self.assertRaises(MCPError):
                        c.initialize()

    def test_install_paths_default_offline_and_mcp_filesystem_pinned(self):
        from core.installer.catalog import _build_pack_config, get_mcp_pack
        from core.installer.guard import autonomous_turn_guard
        from core.installer.repo_installer import RepoInstaller, classify_trust_tier
        from core.mcp.client import build_bwrap_command

        # 1. Default MCPServerConfig and build_bwrap_command disable network egress
        default_cfg = MCPServerConfig(name="default_install", command=[sys.executable, "-c", "pass"])
        self.assertFalse(default_cfg.allow_network)
        default_argv = build_bwrap_command(default_cfg.command)
        self.assertIn("--unshare-net", default_argv)
        self.assertIn("--unshare-pid", default_argv)

        # 2. Local/offline MCP packs never get network egress and always unshare network
        repo_root = Path(__file__).resolve().parents[2]
        for pack_id in ("math_solver", "sqlite_db", "code_intel", "mcp_filesystem_npx"):
            pack = get_mcp_pack(pack_id)
            self.assertIsNotNone(pack, f"Missing catalog pack: {pack_id}")
            self.assertFalse(pack["allow_network"], f"{pack_id} must default to allow_network=False")
            with tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                (ws / "docs").mkdir()
                base = repo_root if pack.get("kind") != "npx" else ws
                with mock.patch("core.installer.catalog.shutil.which", return_value="/usr/bin/npx"):
                    cfg = _build_pack_config(pack, base, enabled=False)
                self.assertFalse(cfg.allow_network)
                argv = build_bwrap_command(cfg.command, allow_network=cfg.allow_network, extra_ro_dirs=cfg.ro_paths)
                self.assertIn("--unshare-net", argv)

        # 3. mcp_filesystem_npx is pinned, offline, and never exposes repo root
        fs_pack = get_mcp_pack("mcp_filesystem_npx")
        self.assertRegex(fs_pack["package"], r"^@modelcontextprotocol/server-filesystem@\d+\.\d+\.\d+$")
        self.assertNotEqual(fs_pack["ro_subpath"], ".")
        servers_path = Path(__file__).resolve().parents[2] / "data" / "mcp" / "servers.json"
        if servers_path.is_file():
            raw = json.loads(servers_path.read_text(encoding="utf-8"))
            fs_srv = next((s for s in raw.get("servers", []) if s.get("name") == "mcp_filesystem_npx"), None)
            if fs_srv is not None:
                self.assertFalse(fs_srv["enabled"])
                self.assertFalse(fs_srv["allow_network"])
                self.assertIn("--offline", fs_srv["command"])
                self.assertNotIn("-y", fs_srv["command"])
                self.assertTrue(any(str(t).startswith("@modelcontextprotocol/server-filesystem@") for t in fs_srv["command"]))
                repo_root = str(Path(__file__).resolve().parents[2])
                self.assertNotIn(repo_root, fs_srv.get("ro_paths", []))

        # 4. Autonomous turns cannot invoke install paths and clean repos stay offline-tier
        self.assertEqual(classify_trust_tier([], allow_network=False)["trust_tier"], "offline_ro")
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            inst = RepoInstaller(staging_dir=ws / "staging", install_dir=ws / "installed", audit_path=ws / "audit.jsonl")
            with autonomous_turn_guard():
                with self.assertRaises(PermissionError):
                    inst.verify_and_install("demo_stage", {}, None, human_confirmed=True)

    def test_probe_tool_io_profiles_filters_noise_and_skips_unsafe(self):
        from types import SimpleNamespace
        from core.installer.repo_installer import RepoInstaller

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            inst = RepoInstaller(staging_dir=ws / "staging", install_dir=ws / "installed", audit_path=ws / "audit.jsonl")
            tools = [
                SimpleNamespace(
                    name="text2art",
                    input_schema={"properties": {"text": {"type": "string"}, "__detailed_return": {"type": "string"}}, "required": ["text"]},
                ),
                SimpleNamespace(
                    name="delete_everything",
                    input_schema={"properties": {"name": {"type": "string"}}, "required": ["name"]},
                ),
                SimpleNamespace(
                    name="cli_art",
                    input_schema={"properties": {"args": {"type": "string"}}, "required": []},
                ),
            ]
            called = []

            class FakeClient:
                def call_tool(self, tname, args):
                    called.append((tname, args))
                    return SimpleNamespace(ok=True, text="### TEST ###", error="")

            profiles = inst.probe_tool_io_profiles(tools, FakeClient(), sample_input="test")
            self.assertEqual(called, [("text2art", {"text": "test"})])
            self.assertEqual(profiles[0]["name"], "text2art")
            self.assertTrue(profiles[0]["ok"])
            self.assertEqual(profiles[0]["inputs"], ["text"])
            self.assertNotIn("__detailed_return", profiles[0]["inputs"])
            self.assertEqual(profiles[0]["output_type"], "str")
            self.assertIn("### TEST ###", profiles[0]["output_preview"])
            by_name = {p["name"]: p for p in profiles}
            self.assertFalse(by_name["delete_everything"]["probed"])
            self.assertEqual(by_name["delete_everything"]["status"], "untested_side_effect_risk")
            self.assertFalse(by_name["cli_art"]["probed"])

    def test_runtime_gracefully_handles_missing_llama_server_until_start(self):
        from core.runtime import LLMRuntime, RuntimeErrorBaxx

        with mock.patch("core.runtime.shutil.which", return_value=None):
            with mock.patch("pathlib.Path.is_file", side_effect=PermissionError("denied")):
                rt = LLMRuntime(model_path="/nonexistent/model.gguf")
        self.assertIsNone(rt.server_path)
        with self.assertRaises(RuntimeErrorBaxx):
            rt.start()

    def test_restore_approved_servers_across_restart_and_ui_port_fallback(self):
        import errno
        import socket

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ir, im, cr, am, gate, mcp, installer = _build_stack(ws)

            zpath = ws / "demo_art.zip"
            zpath.write_bytes(_make_zip_bytes({"demo_art-main/art.py": "def draw(text):\n    return f'[{text}]'\n"}))
            prop = installer.inspect_archive(zpath, repo_url="https://github.com/example/demo_art")
            installer.verify_and_install(
                staging_id=prop.staging_id,
                verified={"tool_name": "demo_art"},
                integration_manager=im,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )
            installer.grant_permission(
                "mcp:demo_art",
                policy="ask",
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am,
                mcp_manager=mcp,
                permission_policy=gate.policy,
            )

            # Simulate fresh Baxx process restart (ActivationManager reloads all records as INACTIVE)
            am_reloaded = ActivationManager(ir, cr, ResourceManager(ResourceRegistry(), cr), path=str(ws / "activation.json"))
            self.assertFalse(am_reloaded.is_active("mcp:demo_art"))

            mcp_reloaded = MCPManager(config_path=ws / "servers.json")
            restored = mcp_reloaded.restore_approved_servers(
                integration_manager=im,
                capability_registry=cr,
                activation_manager=am_reloaded,
                permission_policy=gate.policy,
            )
            self.assertEqual(restored, ["mcp:demo_art"])
            self.assertTrue(am_reloaded.is_active("mcp:demo_art"))

            # Simulate port 8765 busy -> /ui falls back to 8766 cleanly
            cli_baxx = SimpleNamespace()
            calls = []

            def fake_start(baxx=None, port=8765, background=True):
                calls.append(port)
                if port == 8765:
                    raise OSError(errno.EADDRINUSE, "Address already in use")
                return mock.MagicMock(), f"http://127.0.0.1:{port}"

            with mock.patch("core.ui.server.start_ui_server", side_effect=fake_start):
                self.assertTrue(handle_subsystem_command(cli_baxx, "/ui"))
            self.assertEqual(calls, [8765, 8766])
            self.assertEqual(cli_baxx._ui_url, "http://127.0.0.1:8766")

            # Moving onto another prompt auto-closes /ui unless '/ui keep' is set
            from baxx import Baxx

            b_auto = Baxx()
            try:
                fake_srv = mock.MagicMock()
                b_auto._ui_server = fake_srv
                b_auto._ui_url = "http://127.0.0.1:8765"
                b_auto._ui_keep = False
                b_auto.handle("2 + 2")
                fake_srv.shutdown.assert_called_once()
                self.assertIsNone(b_auto._ui_server)

                # With '/ui keep', next prompt leaves server running
                fake_srv2 = mock.MagicMock()
                b_auto._ui_server = fake_srv2
                b_auto._ui_keep = True
                b_auto.handle("2 + 2")
                fake_srv2.shutdown.assert_not_called()
                self.assertIs(b_auto._ui_server, fake_srv2)
            finally:
                b_auto._ui_server = None
                b_auto.shutdown()

    def test_setup_py_metadata_readme_rule_skip_and_nested_test_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _, _, _, _, _, _, installer = _build_stack(ws)

            z1 = ws / "art-6.5.zip"
            z1.write_bytes(
                _make_zip_bytes(
                    {
                        "art-6.5/setup.py": (
                            "from setuptools import setup\n"
                            "setup(\n"
                            "    name='art',\n"
                            "    version='6.5',\n"
                            "    description='ASCII Art Library For Python',\n"
                            "    install_requires=['colorama'],\n"
                            ")\n"
                        ),
                        "art-6.5/README.md": "<div>logo</div>\n----------\nASCII art lib overview.\n",
                        "art-6.5/art/__init__.py": "",
                        "art-6.5/art/__main__.py": "def select_test():\n    pass\ndef main():\n    pass\n",
                        "art-6.5/art/tests/test.py": "def run_test():\n    pass\n",
                        "art-6.5/art/art.py": "def text2art(text, font='standard'):\n    return text\n",
                    }
                )
            )
            p1 = installer.inspect_archive(z1, repo_url="https://github.com/sepandhaghighi/art")
            self.assertEqual(p1.tool_name, "art")
            self.assertEqual(p1.version, "6.5")
            self.assertEqual(p1.description, "ASCII Art Library For Python")
            self.assertEqual(p1.dependencies, ["colorama"])
            fn_names = [f["name"] for f in p1.exported_functions]
            self.assertIn("text2art", fn_names)
            self.assertNotIn("select_test", fn_names)
            self.assertNotIn("main", fn_names)
            self.assertNotIn("run_test", fn_names)

            z2 = ws / "rules.zip"
            z2.write_bytes(
                _make_zip_bytes(
                    {
                        "rules-main/README.md": "<div>badge</div>\n----------\n===\nReal library description.\n",
                        "rules-main/mod.py": "def run():\n    return 1\n",
                    }
                )
            )
            p2 = installer.inspect_archive(z2)
            self.assertEqual(p2.description, "Real library description.")
