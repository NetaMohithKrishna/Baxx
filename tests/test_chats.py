"""Tests for multi-chat persistence, max-3 recent + gzip compression, summaries, CLI /chats, Web API, and math cleanup."""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from core.chats import RECENT_VISIBLE_LIMIT, ChatStore, PendingFeedbackError
from core.subsystem_commands import handle_subsystem_command
from core.ui.server import BaxxUIApp, make_handler


class MultiChatTests(unittest.TestCase):
    def _isolated_env(self, ws: Path) -> dict[str, str]:
        return {
            "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
            "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
            "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
        }

    def test_chat_store_preserves_history_compresses_over_5_and_summarizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            cs = ChatStore(chats_dir=Path(tmp) / "chats")
            ids: list[str] = []

            # Create 7 distinct chats cleanly via append_turn + start_new_chat
            for i in range(1, 8):
                active = cs.get_active_chat()
                cid = active["id"]
                cs.append_turn(f"Question {i} about topic {i}", f"Detailed answer {i} for user.")
                ids.append(cid)
                if i < 7:
                    if i == 1:
                        with self.assertRaises(PendingFeedbackError):
                            cs.start_new_chat(require_feedback=True)
                    cs.save_chat(cid, feedback=f"good session {i}")
                    new_chat, prev_summary = cs.start_new_chat(require_feedback=True)
                    self.assertIsNotNone(prev_summary)
                    self.assertEqual(prev_summary["id"], cid)
                    self.assertIn("Exchanges:", prev_summary["summary"])
                    self.assertIn(f"Question {i}", prev_summary["summary"])
                    self.assertNotEqual(new_chat["id"], cid)

            view = cs.list_view()
            self.assertEqual(view["total_count"], 7)
            self.assertEqual(len(view["recent"]), RECENT_VISIBLE_LIMIT)
            self.assertEqual(len(view["recent"]), 5)
            self.assertEqual(view["archived_count"], 2)

            # Previous chats are never auto-deleted; newest 5 are raw .json, oldest 2 are .json.gz
            for c in view["recent"]:
                raw_p = cs.chats_dir / f"{c['id']}.json"
                gz_p = cs.chats_dir / f"{c['id']}.json.gz"
                self.assertTrue(raw_p.exists())
                self.assertFalse(gz_p.exists())
                self.assertFalse(c["compressed"])

            for c in view["archived"]:
                raw_p = cs.chats_dir / f"{c['id']}.json"
                gz_p = cs.chats_dir / f"{c['id']}.json.gz"
                self.assertFalse(raw_p.exists())
                self.assertTrue(gz_p.exists())
                self.assertTrue(c["compressed"])
                self.assertEqual(stat.S_IMODE(gz_p.stat().st_mode), 0o600)
                with gzip.open(gz_p, "rt", encoding="utf-8") as fh:
                    payload = json.load(fh)
                self.assertEqual(len(payload["messages"]), 2)

            # Explicit rename, search (across compressed .gz & raw), takeaway, save & delete choices
            oldest_id = view["archived"][-1]["id"]
            renamed = cs.rename_chat(oldest_id, "Algebra Homework Session")
            self.assertEqual(renamed["title"], "Algebra Homework Session")
            search_hits = cs.search_chats("Question 1")
            self.assertTrue(any(h["id"] == oldest_id and h["compressed"] for h in search_hits))
            takeaway = cs.suggest_takeaway(oldest_id)
            self.assertIn("Algebra Homework Session", takeaway)

            reopened = cs.switch_chat(oldest_id)
            self.assertTrue(reopened["was_compressed"])
            self.assertEqual(reopened["id"], oldest_id)
            self.assertEqual(len(reopened["messages"]), 2)
            self.assertIn("Question 1", reopened["messages"][0]["text"])

            # Explicit save & delete choices
            saved = cs.save_chat(oldest_id)
            self.assertTrue(saved["saved"])
            target_del = view["recent"][1]["id"]
            self.assertTrue(cs.delete_chat(target_del))
            self.assertEqual(cs.list_view()["total_count"], 6)

    def test_security_audit_logger_rotation(self):
        from core.integration.security import SecurityAuditLogger

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "audit.jsonl"
            logger = SecurityAuditLogger(path=log_path)
            logger.MAX_BYTES = 1500
            logger.KEEP_LINES = 5
            for idx in range(40):
                logger.log("gate", f"tool_{idx}", "allow", reason="test rotation", detail=f"entry {idx}")
            lines = log_path.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 15)
            self.assertIn("tool_39", lines[-1])

    def test_cli_chats_command_and_account_isolation(self):
        from baxx import Baxx

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, self._isolated_env(ws)):
                b = Baxx()
                b.quiet_telemetry = True
                try:
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        b.handle("2 + 3")
                        first_id = b.chat_store.get_active_chat()["id"]
                        # Blocked without feedback first
                        self.assertTrue(handle_subsystem_command(b, "/chats new"))
                        self.assertEqual(b.chat_store.get_active_chat()["id"], first_id)
                        # Give feedback via save, then /chats new succeeds
                        self.assertTrue(handle_subsystem_command(b, f"/chats save {first_id}"))
                        self.assertTrue(handle_subsystem_command(b, "/chats new"))
                        b.handle("6 * 7")
                        second_id = b.chat_store.get_active_chat()["id"]
                        self.assertNotEqual(first_id, second_id)
                        self.assertTrue(handle_subsystem_command(b, "/chats list"))
                        self.assertTrue(handle_subsystem_command(b, f"/chats rename {first_id} Renamed CLI Chat"))
                        self.assertTrue(handle_subsystem_command(b, "/chats search Renamed CLI"))
                        self.assertTrue(handle_subsystem_command(b, f"/chats remember {first_id}"))
                        self.assertTrue(handle_subsystem_command(b, f"/chats finish {second_id}"))
                        self.assertTrue(handle_subsystem_command(b, f"/chats use {first_id}"))
                        self.assertTrue(handle_subsystem_command(b, f"/chats delete {second_id}"))

                    txt = out.getvalue()
                    self.assertIn("Cannot jump to a new chat yet", txt)
                    self.assertIn("Previous chat ended:", txt)
                    self.assertIn("Renamed CLI Chat", txt)
                    self.assertIn("Matching Chats", txt)
                    self.assertIn("Stored takeaway in long-term memory.", txt)
                    self.assertIn("Chat Summary", txt)
                    self.assertIn(f"Deleted chat {second_id}", txt)
                    self.assertTrue(b.chat_store.get_chat(first_id)["saved"])
                    self.assertTrue(any("Renamed CLI Chat" in item.get("text", "") for item in b.memory.long))

                    # CLI startup chooser asks whether to continue existing chat or start new (with feedback)
                    prompts_seen: list[str] = []

                    def _fake_input_continue(prompt_str: str) -> str:
                        prompts_seen.append(prompt_str)
                        return "1"

                    startup_out = io.StringIO()
                    with contextlib.redirect_stdout(startup_out):
                        chosen = b._prompt_startup_chat_selection(input_fn=_fake_input_continue)
                    self.assertEqual(chosen, first_id)
                    self.assertIn("Continue: Renamed CLI Chat", startup_out.getvalue())
                    self.assertIn("Start a New Chat", startup_out.getvalue())
                    self.assertTrue(any("Choose chat" in p for p in prompts_seen))

                    # Switch to a new account: chats must not mix across accounts
                    acct2 = b.account_manager.create_account("Work")
                    b.switch_account(acct2.id)
                    acct2_view = b.chat_store.list_view()
                    self.assertEqual(acct2_view["total_count"], 1)
                    self.assertNotEqual(acct2_view["active_id"], first_id)
                    self.assertEqual(len(acct2_view["active_chat"]["messages"]), 0)
                finally:
                    b.shutdown()

    def test_web_ui_chats_endpoints_and_math_humanizer(self):
        from baxx import Baxx

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            with patch.dict(os.environ, self._isolated_env(ws)):
                b = Baxx()
                b.quiet_telemetry = True
                app = BaxxUIApp(baxx=b)
                srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                base = f"http://127.0.0.1:{srv.server_port}"
                try:
                    def _get(path: str) -> dict:
                        with urllib.request.urlopen(base + path, timeout=5) as resp:
                            return json.loads(resp.read().decode("utf-8"))

                    def _post(path: str, payload: dict) -> dict:
                        req = urllib.request.Request(
                            base + path,
                            data=json.dumps(payload).encode("utf-8"),
                            method="POST",
                            headers={
                                "Content-Type": "application/json",
                                "X-Baxx-CSRF": app.csrf_token,
                            },
                        )
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            return json.loads(resp.read().decode("utf-8"))

                    import urllib.error
                    # Send turns across multiple chats via /api/chat and /api/chats/*
                    r1 = _post("/api/chat", {"message": "11 + 22"})
                    self.assertTrue(r1["ok"])
                    c1 = r1["active_chat_id"]

                    # Cannot jump to new chat while c1 is not closed with feedback -> HTTP 409
                    with self.assertRaises(urllib.error.HTTPError) as ctx_blk:
                        _post("/api/chats/new", {})
                    self.assertEqual(ctx_blk.exception.code, 409)
                    err_body = json.loads(ctx_blk.exception.read().decode("utf-8"))
                    self.assertTrue(err_body["needs_feedback"])
                    self.assertEqual(err_body["summary"]["id"], c1)

                    # Submit Save feedback -> unlocks new chat and offers session chooser
                    res_fb = _post("/api/chats/save", {"id": c1, "feedback": "accurate math"})
                    self.assertTrue(res_fb["ask_session_choice"])
                    self.assertEqual(res_fb["chat"]["feedback"], "accurate math")

                    r_new = _post("/api/chats/new", {})
                    self.assertTrue(r_new["ok"])
                    self.assertIsNotNone(r_new["previous_summary"])
                    self.assertEqual(r_new["previous_summary"]["id"], c1)

                    r2 = _post("/api/chat", {"message": "9 * 9"})
                    c2 = r2["active_chat_id"]
                    self.assertNotEqual(c1, c2)

                    # Previous chat data still exists
                    prev_fetched = _get(f"/api/chats?id={c1}")["chat"]
                    self.assertEqual(len(prev_fetched["messages"]), 2)

                    # Rename, search, save, remember takeaway on c1; finish & delete c2
                    res_ren = _post("/api/chats/rename", {"id": c1, "title": "Math Addition Session"})
                    self.assertEqual(res_ren["chat"]["title"], "Math Addition Session")
                    res_search = _get("/api/chats/search?q=33")
                    self.assertTrue(any(h["id"] == c1 for h in res_search["results"]))
                    res_rem = _post("/api/chats/remember", {"id": c1})
                    self.assertTrue(res_rem["ok"])
                    self.assertTrue(res_rem["stored"])
                    self.assertTrue(any("Math Addition Session" in m.get("text", "") for m in b.memory.long))

                    res_save = _post("/api/chats/save", {"id": c1})
                    self.assertTrue(res_save["chat"]["saved"])
                    res_fin = _post("/api/chats/finish", {"id": c2})
                    self.assertIn("summary", res_fin["summary"])
                    res_del = _post("/api/chats/delete", {"id": c2})
                    self.assertTrue(res_del["deleted"])

                    # Create 6 more chats via API (saving each with feedback) so c1 gets gzip-compressed (>5 recent),
                    # verify it is still searchable via /api/chats/search, and dynamically
                    # uncompressed & opened via /api/chats/switch
                    for k in range(3, 9):
                        _post("/api/chats/save", {"feedback": f"done {k}"})
                        _post("/api/chats/new", {})
                        _post("/api/chat", {"message": f"{k} * 10"})
                    comp_hits = _get("/api/chats/search?q=Math%20Addition")
                    c1_hit = next((h for h in comp_hits["results"] if h["id"] == c1), None)
                    self.assertIsNotNone(c1_hit)
                    self.assertTrue(c1_hit["compressed"])
                    # Verify ?msg_limit slices active_chat.messages while returning truncation counts
                    for extra in range(4):
                        _post("/api/chat", {"message": f"{extra + 1} + 1"})
                    lim_view = _get("/api/chats?msg_limit=3")
                    ac_lim = lim_view["active_chat"]
                    self.assertEqual(len(ac_lim["messages"]), 3)
                    self.assertEqual(ac_lim["total_messages"], 10)
                    self.assertEqual(ac_lim["truncated_messages"], 7)
                    res_sw = _post("/api/chats/switch", {"id": c1})
                    self.assertTrue(res_sw["ok"])
                    self.assertTrue(res_sw["was_compressed"])
                    self.assertEqual(len(res_sw["chat"]["messages"]), 2)
                    self.assertEqual(len(res_sw["view"]["recent"]), 5)
                    baxx_msg = next(m for m in res_sw["chat"]["messages"] if m["who"] == "baxx")
                    self.assertFalse(str(baxx_msg.get("metaText", "")).startswith("Baxx •"))

                    static_dir = Path(__file__).resolve().parent.parent / "core" / "ui" / "static"
                    html = (static_dir / "index.html").read_text(encoding="utf-8") + "\n" + (static_dir / "app.js").read_text(encoding="utf-8")
                    self.assertIn("Recent Chats (Max 5)", html)
                    self.assertIn("End Chat &amp; Summarize", html)
                    self.assertIn("Save Takeaway to Memory", html)
                    self.assertIn("id=\"chat-search-input\"", html)
                    self.assertIn("id=\"chat-summary-prompt\"", html)
                    self.assertIn("INITIAL_CHAT_MSG_LIMIT", html)
                    self.assertIn("/api/reports?summary=1", html)
                    self.assertIn("createDocumentFragment", html)
                    self.assertIn("closeEventStream", html)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    b.shutdown()

        node = shutil.which("node")
        if node:
            html = (Path(__file__).resolve().parent.parent / "core" / "ui" / "static" / "app.js").read_text(encoding="utf-8")
            m_seg = re.search(r"function humanizeMathSegment\(s\) \{[\s\S]*?\n\}", html)
            m_md = re.search(r"function humanizeMathMarkdown\(rawText\) \{[\s\S]*?\n\}", html)
            m_cap = re.search(r"const MAX_INLINE_TABLE_ROWS = \d+;", html)
            m_tbl = re.search(r"function buildHtmlTable\([^)]*\) \{[\s\S]*?\n\}", html)
            m_bytes = re.search(r"function formatBytes\(n\) \{[\s\S]*?\n\}", html)
            m_hval = re.search(r"function formatHumanValue\(val\) \{[\s\S]*?\n\}", html)
            m_mcp = re.search(r"function tryRenderStructuredMcp\(rawText\) \{[\s\S]*?\n\}", html)
            self.assertIsNotNone(m_seg)
            self.assertIsNotNone(m_md)
            self.assertIsNotNone(m_cap)
            self.assertIsNotNone(m_tbl)
            self.assertIsNotNone(m_mcp)
            sample = (
                "1. Identify coefficients\n"
                "2. Formula:\n\n"
                " x = (-b ± √(b² - 4ac)) / (2a)\n"
                "   \\]\n\n"
                "3. Result:\n"
                "\\[\n"
                " x_1 = \\frac{5 + 1}{2} = 3\n"
                "\\]\n"
            )
            db_json = json.dumps({
                "database_dir": "/tmp/dbs",
                "databases": [{"name": "demo.db", "size_bytes": 8192, "tables": 1}, {"name": "workspace.db", "size_bytes": 0, "tables": 0}],
                "db_name": "workspace.db",
                "tables": [],
            })
            git_sym_json = json.dumps({
                "is_git_repo": True,
                "branch": "master",
                "status_lines": [],
                "recent_commits": ["5c80294 feat: raise recent chat limit to 5"],
                "path": "core/accounts.py",
                "total_lines": 495,
                "symbols": [{"kind": "class", "name": "AccountManager", "line": 115, "end_line": 495, "doc": "Manages accounts", "methods": [{"name": "create_account", "line": 430, "args": ["self", "name"]}]}],
            })
            script = (
                m_seg.group(0) + "\n" + m_md.group(0) + "\n"
                + m_cap.group(0) + "\n" + m_tbl.group(0) + "\n" + m_bytes.group(0) + "\n" + m_hval.group(0) + "\n" + m_mcp.group(0) + "\n"
                "const mkEl = (tag) => ({ tag, className: '', textContent: '', style: {}, children: [], appendChild(c){ this.children.push(c); } });\n"
                "global.document = { createElement: mkEl };\n"
                "const collectText = (n, skipPre=false) => (skipPre && n.tag === 'details') ? '' : ((n.textContent || '') + ' ' + (n.children || []).map(c => collectText(c, skipPre)).join(' '));\n"
                f"const out = humanizeMathMarkdown({json.dumps(sample)});\n"
                f"const dbTxt = collectText(tryRenderStructuredMcp({json.dumps(db_json)}), true);\n"
                f"const gitTxt = collectText(tryRenderStructuredMcp({json.dumps(git_sym_json)}), true);\n"
                "process.stdout.write(JSON.stringify({ out, dbTxt, gitTxt }));\n"
            )
            parsed = json.loads(subprocess.check_output([node, "-e", script], text=True))
            out = parsed["out"]
            for stray in ("\\]", "\\[", "\\)", "\\("):
                self.assertNotIn(stray, out)
            self.assertIn("(5 + 1) / 2", out)
            self.assertIn("x₁", out)
            self.assertIn("Available SQLite Databases (2)", parsed["dbTxt"])
            self.assertIn("8.0 KB", parsed["dbTxt"])
            self.assertIn("No tables found in workspace.db", parsed["dbTxt"])
            self.assertNotIn('"size_bytes"', parsed["dbTxt"])
            self.assertIn("Git Summary • Branch: master", parsed["gitTxt"])
            self.assertIn("Recent Commits (1)", parsed["gitTxt"])
            self.assertIn("AccountManager.create_account(self, name)", parsed["gitTxt"])


if __name__ == "__main__":
    unittest.main()
