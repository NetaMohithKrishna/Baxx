"""Tests for SecretVault (AES-GCM + Obsidian index), WebAPIManager, and BrowserProfileManager."""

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

            with patch("core.apis.build_opener", return_value=SimpleNamespace(open=_fake_open)):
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

            # Raw cookie must never leak into Obsidian Index
            idx_md = (ws / "vault" / "Credentials" / "Index.md").read_text(encoding="utf-8")
            self.assertIn(BROWSER_STATE_VAULT_KEY, idx_md)
            self.assertNotIn("cookie_secret_xyz", idx_md)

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
                        # Raw secret never returned in HTTP response
                        self.assertNotIn("tvly_secret_999", json.dumps(un))
                        self.assertTrue(any(e["name"] == "tavily" for e in un["entries"]))

                        apis_res = _get("/api/web-apis")
                        tav = next(a for a in apis_res["apis"] if a["name"] == "tavily")
                        self.assertTrue(tav["credential_ready"])
                        self.assertEqual(tav["credential_source"], "vault://tavily")

                        br_res = _get("/api/browser/status")
                        self.assertTrue(br_res["ok"])

                        lk = _post("/api/vault/lock", {})
                        self.assertFalse(lk["status"]["unlocked"])
                    finally:
                        app._closed.set()
                        app.notify_change()
                        httpd.shutdown()
                        httpd.server_close()
                finally:
                    b.shutdown()


if __name__ == "__main__":
    unittest.main()
