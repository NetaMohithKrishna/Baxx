"""Tests for debug report capture, telemetry/tool/system snapshots, CLI /report, Web UI API, and per-account isolation."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import stat
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from core.llm import LLMError
from core.reports import ReportManager
from core.subsystem_commands import handle_subsystem_command
from core.ui.server import BaxxUIApp, make_handler


class DebugReportTests(unittest.TestCase):
    def _isolated_env(self, ws: Path) -> dict[str, str]:
        return {
            "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
            "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
            "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
        }

    def test_report_manager_persistence_permissions_and_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            rfile = Path(tmp) / "reports.jsonl"
            rm = ReportManager(path=rfile)
            saved = rm.save_report({
                "report_id": "rpt_demo_1",
                "reason": "incorrect_output",
                "prompt": "my token is sk-1234567890abcdefghijklmnop",
                "output": "bad output",
            })
            self.assertTrue(rfile.exists())
            self.assertEqual(stat.S_IMODE(rfile.stat().st_mode), 0o600)
            self.assertNotIn("sk-1234567890", saved["prompt"])
            self.assertIn("[REDACTED_TOKEN]", saved["prompt"])

            listed = rm.list_reports()
            self.assertEqual(len(listed), 1)
            self.assertEqual(rm.get_report("rpt_demo_1")["output"], "bad output")
            self.assertTrue(rm.clear_reports())
            self.assertEqual(rm.list_reports(), [])

    def test_baxx_report_last_and_auto_error_capture_and_cli(self):
        from baxx import Baxx

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, self._isolated_env(ws)):
                b = Baxx()
                b.quiet_telemetry = True
                try:
                    # 1. Run a deterministic prompt & report it via CLI /report
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        b.handle("25 * 4")
                        self.assertTrue(handle_subsystem_command(b, "/report formatting unwanted decimal"))

                    items = b.report_manager.list_reports()
                    self.assertEqual(len(items), 1)
                    rep = items[0]
                    self.assertEqual(rep["reason"], "formatting")
                    self.assertEqual(rep["note"], "unwanted decimal")
                    self.assertEqual(rep["prompt"], "25 * 4")
                    self.assertIn("100", rep["output"])
                    self.assertIsNotNone(rep["telemetry"])
                    self.assertEqual(rep["account"]["id"], "account_1")
                    self.assertIn("systems", rep)
                    self.assertIn("tool_gate", rep["systems"])
                    self.assertIn("sandbox", rep["systems"])
                    self.assertIn("runtime", rep["systems"])
                    self.assertTrue(len(rep["tools"]) >= 4)

                    # CLI list & show
                    cli_buf = io.StringIO()
                    with contextlib.redirect_stdout(cli_buf):
                        self.assertTrue(handle_subsystem_command(b, "/report list"))
                        self.assertTrue(handle_subsystem_command(b, "/report show latest"))
                    cli_txt = cli_buf.getvalue()
                    self.assertIn(rep["report_id"], cli_txt)
                    self.assertIn("25 * 4", cli_txt)

                    # 2. Auto-capture when LLMError happens inside handle()
                    b.runtime.start = lambda: None
                    with patch.object(b.llm, "generate", side_effect=LLMError("runtime crashed test")):
                        err_buf = io.StringIO()
                        with contextlib.redirect_stdout(err_buf):
                            b.handle("tell me something creative")

                    items_after = b.report_manager.list_reports()
                    self.assertEqual(len(items_after), 2)
                    auto_rep = items_after[0]
                    self.assertTrue(auto_rep["auto_captured"])
                    self.assertEqual(auto_rep["reason"], "error")
                    self.assertIn("runtime crashed test", auto_rep["error"])
                    self.assertEqual(auto_rep["prompt"], "tell me something creative")

                    # 3. Switching to newly created Account 2 keeps reports completely isolated
                    acct2 = b.account_manager.create_account()
                    b.switch_account(acct2.id)
                    self.assertEqual(b.report_manager.list_reports(), [])
                    with contextlib.redirect_stdout(io.StringIO()):
                        b.handle("10 + 5")
                        handle_subsystem_command(b, "/report incorrect_output account 2 test")
                    self.assertEqual(len(b.report_manager.list_reports()), 1)
                    b.switch_account("account_1")
                    self.assertEqual(len(b.report_manager.list_reports()), 2)
                finally:
                    b.shutdown()

    def test_web_ui_reports_endpoints_and_chat_telemetry(self):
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

                    chat_res = post("/api/chat", {"message": "6 * 7"})
                    self.assertIn("42", chat_res["reply"])
                    self.assertIsNotNone(chat_res["telemetry"])

                    rep_res = post("/api/reports", {
                        "reason": "unwanted_behavior",
                        "note": "Test Web UI report button",
                        "prompt": "6 * 7",
                        "output": chat_res["reply"],
                    })
                    self.assertTrue(rep_res["ok"])
                    rid = rep_res["report"]["report_id"]
                    self.assertEqual(rep_res["report"]["account"]["id"], "account_1")
                    self.assertIn("telemetry", rep_res["report"])

                    listed = get("/api/reports")
                    self.assertEqual(len(listed["reports"]), 1)
                    listed_sum = get("/api/reports?summary=1")
                    self.assertEqual(len(listed_sum["reports"]), 1)
                    self.assertTrue(listed_sum["reports"][0]["summary_only"])
                    self.assertNotIn("llm_prompt_preview", listed_sum["reports"][0])
                    self.assertEqual(app.reports.count_reports(), 1)
                    single = get(f"/api/reports?id={rid}")
                    self.assertEqual(single["report"]["note"], "Test Web UI report button")

                    # Verify HTTP/1.1 Connection: close & SSE headers cleanly prevent socket stalls
                    req_health = urllib.request.urlopen(f"{base}/api/health")
                    self.assertEqual(req_health.headers.get("Connection"), "close")
                    req_sse = urllib.request.urlopen(f"{base}/api/events", timeout=3)
                    try:
                        self.assertEqual(req_sse.headers.get("X-Accel-Buffering"), "no")
                        self.assertEqual(req_sse.headers.get("Cache-Control"), "no-cache, no-store")
                    finally:
                        req_sse.close()

                    cleared = post("/api/reports/clear", {})
                    self.assertTrue(cleared["cleared"])
                    self.assertEqual(app.reports.count_reports(), 0)
                    self.assertEqual(get("/api/reports")["reports"], [])
                finally:
                    app._closed.set()
                    app.notify_change()
                    httpd.shutdown()
                    httpd.server_close()
                    b.shutdown()


if __name__ == "__main__":
    unittest.main()
