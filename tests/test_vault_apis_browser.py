"""Tests for SecretVault (AES-GCM + Obsidian index), WebAPIManager, and BrowserProfileManager."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.accounts import AccountManager
from core.apis import WebAPIManager
from core.browser import BROWSER_STATE_VAULT_KEY, BrowserProfileManager
from core.integration.security import validate_safe_read_path
from core.subsystem_commands import handle_subsystem_command
from core.ui.server import BaxxUIApp, make_handler
from core.vault import SecretVault, VaultAuthError, VaultLockedError


class VaultApisBrowserTests(unittest.TestCase):
    def test_secret_vault_encryption_auth_ttl_and_safe_obsidian_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            vfile = ws / "secrets.vault.enc"
            obs_dir = ws / "vault"
            sv = SecretVault(path=vfile, obsidian_dir=obs_dir, default_ttl=60.0)

            self.assertFalse(sv.is_initialized())
            with self.assertRaises(VaultLockedError):
                sv.list_entries()

            sv.init_vault("MasterPass!99")
            self.assertTrue(sv.is_initialized())
            self.assertTrue(sv.is_unlocked())
            self.assertEqual(os.stat(vfile).st_mode & 0o777, 0o600)

            meta = sv.set_entry(
                "github_login",
                "login",
                {"password": "SuperSecretPassword_12345"},
                url="https://github.com/login",
                username="mohith",
            )
            self.assertEqual(meta["handle"], "vault://github_login")
            self.assertEqual(meta["pinned_hosts"], ["github.com"])
            self.assertNotIn("SuperSecretPassword_12345", json.dumps(meta))

            # Raw secret must NEVER appear in encrypted file OR Obsidian Markdown index
            raw_enc = vfile.read_text(encoding="utf-8")
            self.assertNotIn("SuperSecretPassword_12345", raw_enc)
            idx_md = (obs_dir / "Credentials" / "Index.md").read_text(encoding="utf-8")
            self.assertIn("vault://github_login", idx_md)
            self.assertIn("mohith", idx_md)
            self.assertNotIn("SuperSecretPassword_12345", idx_md)

            # Sensitive vault & API files are blocked from safe file/RAG reads
            with self.assertRaises(PermissionError):
                validate_safe_read_path(vfile)

            sv.lock()
            self.assertFalse(sv.is_unlocked())
            with self.assertRaises(VaultLockedError):
                sv.get_secret_internal("github_login")

            with self.assertRaises(VaultAuthError):
                sv.unlock("wrongpass")

            sv.unlock("MasterPass!99")
            sec = sv.get_secret_internal("github_login")
            self.assertEqual(sec["secret_fields"]["password"], "SuperSecretPassword_12345")

            rst = sv.reset_vault()
            self.assertFalse(rst["initialized"])
            self.assertFalse(rst["unlocked"])
            self.assertFalse(vfile.exists())
            idx_after_reset = (obs_dir / "Credentials" / "Index.md").read_text(encoding="utf-8")
            self.assertNotIn("vault://github_login", idx_after_reset)

    def test_web_api_manager_vault_pinning_ssrf_and_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sv = SecretVault(path=ws / "secrets.vault.enc", obsidian_dir=ws / "vault")
            sv.init_vault("StrongKey123")
            sv.set_entry(
                "brave_search",
                "api_key",
                {"api_key": "BSA_fake_token_abc123456"},
                pinned_hosts=["api.search.brave.com"],
            )
            wm = WebAPIManager(path=ws / "web_apis.json", secret_vault=sv)
            wm.set_enabled("brave_search", True)

            # Cross-host pinning check prevents leaking brave token to attacker domain
            wm.register_api(
                "evil_api",
                "https://attacker.example.com",
                auth_type="header",
                vault_entry="brave_search",
            )
            with self.assertRaises(PermissionError):
                wm.call("evil_api", "/steal")

            # SSRF URL blocked even on custom API registration
            with self.assertRaises(PermissionError):
                wm.register_api("local_ssrf", "http://127.0.0.1:8765")

            # Mocked HTTP call injects X-Subscription-Token only to pinned api.search.brave.com
            seen_headers: dict[str, str] = {}

            class _FakeHTTPResp:
                status = 200
                headers = {"Content-Type": "application/json"}
                def read(self, _n=-1):
                    return json.dumps({
                        "web": {"results": [{"title": "Baxx GitHub", "url": "https://github.com/NetaMohithKrishna/Baxx", "description": "Local AI"}]}
                    }).encode("utf-8")
                def __enter__(self):
                    return self
                def __exit__(self, *_a):
                    return False

            def _fake_open(req, timeout=12):
                seen_headers.update({k.lower(): v for k, v in req.header_items()})
                return _FakeHTTPResp()

            with (
                patch.dict(os.environ, {"BAXX_SEARXNG_URL": ""}, clear=False),
                patch("core.apis.build_opener", return_value=SimpleNamespace(open=_fake_open)),
            ):
                hits = wm.search_via_keyed_apis("baxx", max_results=3)

            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["source"], "brave_api")
            self.assertEqual(seen_headers.get("x-subscription-token"), "BSA_fake_token_abc123456")

            # Locking vault immediately revokes keyed access
            sv.lock()
            with self.assertRaises(PermissionError):
                wm.call("brave_search", "/web/search?q=test")

    def test_browser_profile_encrypted_state_and_pinning(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sv = SecretVault(path=ws / "secrets.vault.enc", obsidian_dir=ws / "vault")
            sv.init_vault("BrowserVault!1")
            bm = BrowserProfileManager(profile_dir=ws / "browser_profile", secret_vault=sv)
            self.assertEqual(os.stat(bm.profile_dir).st_mode & 0o777, 0o700)

            bm._save_storage_state_to_vault({
                "cookies": [{"name": "sid", "value": "cookie_secret_xyz", "domain": ".github.com", "path": "/"}],
                "origins": [],
            })
            st = bm.status()
            self.assertTrue(st["has_encrypted_session"])
            self.assertEqual(st["cookie_count"], 1)

            # Raw cookie AND browsing domain must never leak into Obsidian Index
            idx_md = (ws / "vault" / "Credentials" / "Index.md").read_text(encoding="utf-8")
            self.assertIn(BROWSER_STATE_VAULT_KEY, idx_md)
            self.assertNotIn("cookie_secret_xyz", idx_md)
            self.assertNotIn("github.com", idx_md)

            # Captcha detector flags anti-bot gates
            self.assertTrue(bm._has_captcha_gate("Just a moment...", "Verify you are human cf-turnstile"))
            self.assertFalse(bm._has_captcha_gate("GitHub", "Sign in to GitHub"))

            # Origin pinning blocks filling github credentials onto a phishing host
            sv.set_entry("gh_login", "login", {"password": "pw"}, url="https://github.com/login", username="u")
            with self.assertRaises(PermissionError):
                bm.login_with_vault("gh_login", "https://evil-phish.example.com/login")

            self.assertTrue(bm.clear_session())
            self.assertFalse(bm.status()["has_encrypted_session"])

    def test_cli_commands_and_web_ui_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_MEMORY_FILE": str(ws / "memory.json"),
                "BAXX_PERSONA_FILE": str(ws / "persona.json"),
                "BAXX_REPORTS_FILE": str(ws / "reports.jsonl"),
                "BAXX_CHATS_DIR": str(ws / "chats"),
                "BAXX_SECRET_VAULT_FILE": str(ws / "secrets.vault.enc"),
                "BAXX_WEB_APIS_FILE": str(ws / "web_apis.json"),
                "BAXX_BROWSER_PROFILE_DIR": str(ws / "browser_profile"),
                "BAXX_RAG_DB": str(ws / "rag" / "baxx_rag.db"),
                "BAXX_OBSIDIAN_VAULT": str(ws / "vault"),
                "BAXX_INTEGRATION_REGISTRY": str(ws / "integrations" / "registry.json"),
                "BAXX_INTEGRATION_CAPABILITIES": str(ws / "integrations" / "capabilities.json"),
                "BAXX_ACTIVATION_RECORDS": str(ws / "activation" / "records.json"),
                "BAXX_PERMISSIONS_FILE": str(ws / "permissions.json"),
                "BAXX_AUDIT_FILE": str(ws / "audit.jsonl"),
                "BAXX_MCP_SERVERS_FILE": str(ws / "mcp" / "servers.json"),
            }
            with patch.dict(os.environ, env):
                from baxx import Baxx

                b = Baxx()
                b.quiet_telemetry = True
                try:
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        handle_subsystem_command(b, "/vault init Pass!2026")
                        handle_subsystem_command(b, "/vault add-api tavily https://api.tavily.com tvly_secret_999")
                        handle_subsystem_command(b, "/api enable tavily")
                        handle_subsystem_command(b, "/api list")
                        handle_subsystem_command(b, "/browser status")
                    out_txt = buf.getvalue()
                    self.assertIn("Encrypted vault initialized", out_txt)
                    self.assertIn("vault://tavily", out_txt)
                    self.assertNotIn("tvly_secret_999", out_txt)

                    b.secret_vault.lock()
                    app = BaxxUIApp(baxx=b)
                    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                    port = httpd.server_address[1]
                    threading.Thread(target=httpd.serve_forever, daemon=True).start()
                    base = f"http://127.0.0.1:{port}"
                    try:
                        with urllib.request.urlopen(f"{base}/") as r:
                            html = r.read().decode("utf-8")
                            csrf = re.search(r'<meta name="baxx-csrf" content="([^"]+)">', html).group(1)
                        self.assertIn("Authenticated Vault, Web APIs", html)

                        def _get(p: str):
                            with urllib.request.urlopen(f"{base}{p}") as r:
                                return json.loads(r.read().decode("utf-8"))

                        def _post(p: str, payload: dict):
                            req = urllib.request.Request(
                                f"{base}{p}",
                                data=json.dumps(payload).encode("utf-8"),
                                headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf},
                                method="POST",
                            )
                            with urllib.request.urlopen(req) as r:
                                return json.loads(r.read().decode("utf-8"))

                        # While locked, entries list is empty
                        st0 = _get("/api/vault")
                        self.assertFalse(st0["status"]["unlocked"])
                        self.assertEqual(st0["entries"], [])

                        # Wrong passphrase returns 403
                        with self.assertRaises(urllib.error.HTTPError) as ctx:
                            _post("/api/vault/unlock", {"passphrase": "bad"})
                        self.assertEqual(ctx.exception.code, 403)

                        un = _post("/api/vault/unlock", {"passphrase": "Pass!2026"})
                        self.assertTrue(un["status"]["unlocked"])
                        # Raw secret never returned in HTTP unlock/list response
                        self.assertNotIn("tvly_secret_999", json.dumps(un))
                        self.assertTrue(any(e["name"] == "tavily" for e in un["entries"]))

                        # Explicit on-demand human reveal works while unlocked and fails 403 when locked
                        rev = _post("/api/vault/reveal", {"name": "tavily"})
                        self.assertEqual(rev["secret"], "tvly_secret_999")

                        apis_res = _get("/api/web-apis")
                        tav = next(a for a in apis_res["apis"] if a["name"] == "tavily")
                        self.assertTrue(tav["credential_ready"])
                        self.assertEqual(tav["credential_source"], "vault://tavily")

                        br_res = _get("/api/browser/status")
                        self.assertTrue(br_res["ok"])

                        sync_res = _post("/api/browser/sync", {})
                        self.assertTrue(sync_res["ok"])
                        with self.assertRaises(urllib.error.HTTPError) as open_ctx:
                            _post("/api/browser/open", {"url": "http://127.0.0.1:8765/"})
                        self.assertEqual(open_ctx.exception.code, 403)

                        lk = _post("/api/vault/lock", {})
                        self.assertFalse(lk["status"]["unlocked"])
                        with self.assertRaises(urllib.error.HTTPError) as rev_locked:
                            _post("/api/vault/reveal", {"name": "tavily"})
                        self.assertEqual(rev_locked.exception.code, 403)
                        with self.assertRaises(urllib.error.HTTPError) as bad_rst:
                            _post("/api/vault/reset", {"confirm": "wrong"})
                        self.assertEqual(bad_rst.exception.code, 400)
                        rst_res = _post("/api/vault/reset", {"confirm": "RESET_VAULT"})
                        self.assertFalse(rst_res["status"]["initialized"])
                        reinit = _post("/api/vault/init", {"passphrase": "NewPass!2026"})
                        self.assertTrue(reinit["status"]["unlocked"])
                        _post("/api/vault/lock", {})

                        # Notes Vault hides Credentials/Index.md and supports instant dynamic add + delete
                        notes_list = _get("/api/notes")
                        self.assertFalse(any("Credentials/" in n for n in notes_list["notes"]))
                        with self.assertRaises(urllib.error.HTTPError) as cred_ctx:
                            _get("/api/notes?name=Credentials/Index.md")
                        self.assertEqual(cred_ctx.exception.code, 403)
                        sig_before_note = app.build_live_snapshot()["notes_sig"]
                        add_note = _post("/api/notes", {"name": "user_note.md", "content": "Note body", "append": False})
                        self.assertIn("user_note.md", add_note["notes"])
                        self.assertNotEqual(app.build_live_snapshot()["notes_sig"], sig_before_note)
                        del_note = _post("/api/notes/delete", {"name": "user_note.md"})
                        self.assertTrue(del_note["deleted"])
                        self.assertNotIn("user_note.md", del_note["notes"])
                        self.assertEqual(app.build_live_snapshot()["notes_sig"], sig_before_note)

                        # RAG indexing & delete work from explicit UI clicks even while rag_index defaults to 'ask' (no CLI stdin hang),
                        # while explicit 'deny' still blocks with 403
                        sig_before_rag = app.build_live_snapshot()["rag_sig"]
                        rag_idx = _post("/api/rag/index", {"title": "ui_doc.txt", "text": "Baxx CPU RAG test content."})
                        self.assertEqual(rag_idx["chunks"], 1)
                        self.assertEqual(len(rag_idx["documents"]), 1)
                        self.assertNotEqual(app.build_live_snapshot()["rag_sig"], sig_before_rag)
                        rag_del = _post("/api/rag/delete", {"source": "ui_doc.txt"})
                        self.assertTrue(rag_del["deleted"])
                        self.assertEqual(rag_del["status"]["documents"], 0)
                        self.assertEqual(app.build_live_snapshot()["rag_sig"], sig_before_rag)

                        _post("/api/tools/deny", {"tool": "rag"})
                        with self.assertRaises(urllib.error.HTTPError) as rag_deny_ctx:
                            _post("/api/rag/index", {"title": "blocked.txt", "text": "Blocked."})
                        self.assertEqual(rag_deny_ctx.exception.code, 403)
                        _post("/api/tools/approve", {"tool": "rag", "policy": "allow"})
                    finally:
                        app._closed.set()
                        app.notify_change()
                        httpd.shutdown()
                        httpd.server_close()

                    # AI-profile-only UI mode blocks non-profile browsers & launches strictly via isolated profile
                    from core.subsystem_commands import launch_ai_profile_ui
                    from core.ui.server import start_ui_server

                    srv2, url2 = start_ui_server(baxx=b, port=0, background=True, remote_mode=True, idle_timeout=0.0)
                    app2 = srv2._baxx_ui_app
                    try:
                        fake_proc = SimpleNamespace(terminate=lambda: None, wait=lambda timeout=3: 0, kill=lambda: None)
                        with (
                            patch.dict(os.environ, {"DISPLAY": ":0", "BAXX_TEST_ALLOW_GUI_LAUNCH": "1"}),
                            patch("core.browser.detect_playwright_browser", return_value={
                                "playwright_installed": True,
                                "playwright_browsers": [],
                                "system_browsers": ["/usr/bin/firefox"],
                                "ui_browser": "/usr/bin/firefox",
                                "ready": False,
                                "ui_ready": True,
                            }),
                            patch("core.browser.Path.is_file", return_value=True),
                            patch("core.browser.subprocess.Popen", return_value=fake_proc) as popen_mock,
                        ):
                            opened, desc = launch_ai_profile_ui(b, srv2, url2)
                        self.assertTrue(opened)
                        self.assertIn("firefox:", desc)
                        self.assertTrue(app2.ai_profile_only)
                        launched_cmd = popen_mock.call_args[0][0]
                        self.assertIn("--no-remote", launched_cmd)
                        self.assertIn("-profile", launched_cmd)
                        self.assertTrue(any(f"ui_token={app2.ai_profile_token}" in a for a in launched_cmd))

                        # Direct request without AI profile cookie gets 403
                        with self.assertRaises(urllib.error.HTTPError) as err_root:
                            urllib.request.urlopen(url2 + "/")
                        self.assertEqual(err_root.exception.code, 403)
                        with self.assertRaises(urllib.error.HTTPError) as err_api:
                            urllib.request.urlopen(url2 + "/api/chats")
                        self.assertEqual(err_api.exception.code, 403)

                        # Opening with ?ui_token=... sets HttpOnly Strict cookie and unlocks local UI
                        class _NoRedirect(urllib.request.HTTPRedirectHandler):
                            def redirect_request(self, req, fp, code, msg, headers, newurl):
                                return None

                        opener = urllib.request.build_opener(_NoRedirect)
                        try:
                            opener.open(f"{url2}/?ui_token={app2.ai_profile_token}")
                        except urllib.error.HTTPError as redir:
                            self.assertEqual(redir.code, 302)
                            cookie_hdr = redir.headers.get("Set-Cookie") or ""
                            self.assertIn("baxx_ai_profile_session=", cookie_hdr)
                            self.assertIn("HttpOnly", cookie_hdr)
                            self.assertIn("SameSite=Strict", cookie_hdr)
                            cookie_pair = cookie_hdr.split(";", 1)[0]

                        authed_req = urllib.request.Request(url2 + "/", headers={"Cookie": cookie_pair})
                        with urllib.request.urlopen(authed_req) as ok_r:
                            self.assertEqual(ok_r.status, 200)
                            self.assertIn("Baxx AI Workbench", ok_r.read().decode("utf-8"))

                        # Non-local target blocked cleanly
                        with self.assertRaises(PermissionError):
                            b.browser_manager.open_web_ui("https://evil.example.com")
                    finally:
                        srv2.shutdown()
                        srv2.server_close()
                finally:
                    b.shutdown()

    def test_firefox_ai_profile_branding_cookie_sync_and_api_autolink(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sv = SecretVault(path=ws / "secrets.vault.enc", obsidian_dir=ws / "vault")
            sv.init_vault("SyncVault!2026")
            bm = BrowserProfileManager(profile_dir=ws / "browser_profile", secret_vault=sv)
            wm = WebAPIManager(path=ws / "web_apis.json", secret_vault=sv)

            # 1. Firefox AI profile visual branding + disable cleartext password popup
            ff_dir = bm._firefox_profile_dir()
            bm._ensure_firefox_ai_profile(ff_dir)
            ujs = (ff_dir / "user.js").read_text(encoding="utf-8")
            uchrome = (ff_dir / "chrome" / "userChrome.css").read_text(encoding="utf-8")
            self.assertIn('signon.rememberSignons", false', ujs)
            self.assertIn("BAXX AI PROFILE", uchrome)

            # 2. Seed ui_firefox cookies.sqlite with both local UI session + external cookie
            db_path = ff_dir / "cookies.sqlite"
            from core.browser import _MOZ_COOKIES_DDL
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(_MOZ_COOKIES_DDL)
                conn.execute(
                    "INSERT INTO moz_cookies (originAttributes, name, value, host, path, expiry, lastAccessed, creationTime, isSecure, isHttpOnly, sameSite, schemeMap, updateTime) "
                    "VALUES ('', 'baxx_ai_profile_session', 'local_tok', '127.0.0.1', '/', 1999999999, 1, 1, 0, 1, 2, 1, 1)"
                )
                conn.execute(
                    "INSERT INTO moz_cookies (originAttributes, name, value, host, path, expiry, lastAccessed, creationTime, isSecure, isHttpOnly, sameSite, schemeMap, updateTime) "
                    "VALUES ('', 'gh_sess', 'secret_gh_cookie', '.github.com', '/', 1999999999, 1, 1, 1, 1, 1, 2, 1)"
                )
                conn.commit()
            finally:
                conn.close()

            sync_up = bm.sync_ui_cookies_to_vault()
            self.assertTrue(sync_up["ok"])
            self.assertEqual(sync_up["firefox_cookies"], 1)
            self.assertEqual(sync_up["total_vault_cookies"], 1)
            st = bm.status()
            self.assertTrue(st["has_encrypted_session"])
            self.assertEqual(st["cookie_count"], 1)

            # Remove cookies.sqlite, then verify restore brings back ONLY external cookie from encrypted vault
            db_path.unlink()
            rest = bm.restore_vault_cookies_to_ui()
            self.assertTrue(rest["ok"])
            self.assertEqual(rest["restored"], 1)
            self.assertEqual(len(bm._read_firefox_cookies()), 1)
            self.assertEqual(bm._read_firefox_cookies()[0]["name"], "gh_sess")

            # clear_session wipes vault + external Firefox cookies cleanly
            self.assertTrue(bm.clear_session())
            self.assertEqual(len(bm._read_firefox_cookies()), 0)
            self.assertFalse(bm.status()["has_encrypted_session"])

            # 3. API auto-linking links existing presets (github) and registers new keyed APIs
            sv.set_entry("github", "api_key", {"api_key": "ghp_demo_123"}, url="https://api.github.com")
            linked_gh = wm.link_vault_api("github", url="https://api.github.com")
            self.assertIsNotNone(linked_gh)
            self.assertTrue(linked_gh["enabled"])
            self.assertTrue(linked_gh["credential_ready"])

            sv.set_entry("custom_ai", "api_key", {"api_key": "sk_custom_999"}, url="https://api.example.com/v1")
            linked_custom = wm.link_vault_api("custom_ai", url="https://api.example.com/v1")
            self.assertIsNotNone(linked_custom)
            self.assertEqual(linked_custom["credential_source"], "vault://custom_ai")

            # 4. SSRF guard blocks internal IP in open_url_in_ai_profile
            with self.assertRaises(PermissionError):
                bm.open_url_in_ai_profile("http://127.0.0.1:8765/")

    def test_vault_cli_aliases_lock_handling_web_ui_guard_and_trace_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_MEMORY_FILE": str(ws / "memory.json"),
                "BAXX_PERSONA_FILE": str(ws / "persona.json"),
                "BAXX_REPORTS_FILE": str(ws / "reports.jsonl"),
                "BAXX_CHATS_DIR": str(ws / "chats"),
                "BAXX_SECRET_VAULT_FILE": str(ws / "secrets.vault.enc"),
                "BAXX_WEB_APIS_FILE": str(ws / "web_apis.json"),
                "BAXX_BROWSER_PROFILE_DIR": str(ws / "browser_profile"),
                "BAXX_RAG_DB": str(ws / "rag" / "baxx_rag.db"),
                "BAXX_OBSIDIAN_VAULT": str(ws / "vault"),
                "BAXX_INTEGRATION_REGISTRY": str(ws / "integrations" / "registry.json"),
                "BAXX_INTEGRATION_CAPABILITIES": str(ws / "integrations" / "capabilities.json"),
                "BAXX_ACTIVATION_RECORDS": str(ws / "activation" / "records.json"),
                "BAXX_PERMISSIONS_FILE": str(ws / "permissions.json"),
                "BAXX_AUDIT_FILE": str(ws / "audit.jsonl"),
                "BAXX_MCP_SERVERS_FILE": str(ws / "mcp" / "servers.json"),
                "BAXX_TRACES_DIR": str(ws / "traces"),
                "BAXX_ADAPTIVE_DIR": str(ws / "adaptive"),
            }
            with patch.dict(os.environ, env):
                from baxx import Baxx

                b = Baxx()
                b.quiet_telemetry = True
                try:
                    # 1. Locking/uninitialized errors stay clean (no `[/vault] error: VaultLockedError`) and trace records output
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        b.handle("/vault list")
                        b.handle("/vault set demo_key sk-demo-1234")
                    txt0 = buf.getvalue()
                    self.assertIn("not initialized", txt0)
                    self.assertNotIn("VaultLockedError", txt0)
                    self.assertTrue((b._last_finished_trace or {}).get("output"))

                    # 2. Init + set alias + list + get + rm alias + locked list cleanly
                    buf2 = io.StringIO()
                    with contextlib.redirect_stdout(buf2):
                        b.handle("/vault init MasterPass!9")
                        b.handle("/vault set demo_key sk-demo-1234")
                        b.handle("/vault ls")
                        b.handle("/vault get demo_key")
                        b.handle("/vault rm demo_key")
                        b.handle("/vault lock")
                        b.handle("/vault list")
                    txt2 = buf2.getvalue()
                    self.assertIn("Saved encrypted secret vault://demo_key", txt2)
                    self.assertIn("vault://demo_key [secret]", txt2)
                    self.assertIn("Handle  : vault://demo_key", txt2)
                    self.assertIn("Deleted 'demo_key': True", txt2)
                    self.assertIn("Vault is LOCKED", txt2)
                    self.assertNotIn("VaultLockedError", txt2)
                    self.assertNotIn("sk-demo-1234", txt2)

                    # Trace documents redact inline vault secrets & tokens while preserving command outputs
                    docs = b.trace_store.list_documents(limit=20)
                    joined_traces = json.dumps(
                        [b.trace_store.get_document(d["trace_id"])["trace"] for d in docs]
                    )
                    joined_md = "\n".join(
                        b.trace_store.get_document(d["trace_id"])["markdown"] for d in docs
                    )
                    self.assertNotIn("MasterPass!9", joined_traces)
                    self.assertNotIn("sk-demo-1234", joined_traces)
                    self.assertNotIn("MasterPass!9", joined_md)
                    self.assertNotIn("sk-demo-1234", joined_md)
                    self.assertIn("Saved encrypted secret vault://demo_key", joined_traces)

                    # 3. Web UI mode blocks interactive getpass/stdin hang cleanly
                    b._in_web_ui = True
                    buf3 = io.StringIO()
                    with contextlib.redirect_stdout(buf3), patch("builtins.input", side_effect=AssertionError("must not prompt stdin in Web UI")):
                        b.handle("/vault unlock")
                        b.handle("/vault init")
                        b.handle("/vault set another_key")
                    self.assertIn("Setup → Vault", buf3.getvalue())

                    # 4. Web UI /api/vault/init on already initialized vault returns 400 (not 500)
                    app = BaxxUIApp(baxx=b)
                    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                    port = httpd.server_address[1]
                    threading.Thread(target=httpd.serve_forever, daemon=True).start()
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as r:
                            csrf = re.search(r'<meta name="baxx-csrf" content="([^"]+)">', r.read().decode("utf-8")).group(1)
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{port}/api/vault/init",
                            data=json.dumps({"passphrase": "AnotherPass!"}).encode("utf-8"),
                            headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf},
                            method="POST",
                        )
                        with self.assertRaises(urllib.error.HTTPError) as init_err:
                            urllib.request.urlopen(req)
                        self.assertEqual(init_err.exception.code, 400)
                    finally:
                        httpd.shutdown()
                        httpd.server_close()
                finally:
                    b.shutdown()


if __name__ == "__main__":
    unittest.main()
