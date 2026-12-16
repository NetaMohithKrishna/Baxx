"""Tests for <=20-row inline table cap, XLSX/DOCX attachment auto-export, download API, and account isolation."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from core.attachments import TABLE_ROW_INLINE_LIMIT, AttachmentManager, write_docx, write_xlsx
from core.ui.server import BaxxUIApp, make_handler


class AttachmentExportTests(unittest.TestCase):
    def _isolated_env(self, ws: Path) -> dict[str, str]:
        return {
            "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
            "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
            "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
        }

    def test_xlsx_and_docx_generators_produce_valid_ooxml(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            headers = ["ID", "Name", "Score"]
            rows = [[i, f"Item & <{i}>", i * 1.5] for i in range(1, 26)]

            xlsx_p = write_xlsx(tdir / "report.xlsx", "Scores / Export", headers, rows)
            self.assertTrue(xlsx_p.exists())
            self.assertEqual(stat.S_IMODE(xlsx_p.stat().st_mode), 0o600)
            with zipfile.ZipFile(xlsx_p, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("xl/workbook.xml", names)
                self.assertIn("xl/worksheets/sheet1.xml", names)
                sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                ET.fromstring(sheet_xml)  # must parse cleanly with escaped XML entities
                self.assertIn("Item &amp; &lt;25&gt;", sheet_xml)

            docx_p = write_docx(tdir / "report.docx", "Scores Document", headers, rows)
            self.assertTrue(docx_p.exists())
            self.assertEqual(stat.S_IMODE(docx_p.stat().st_mode), 0o600)
            with zipfile.ZipFile(docx_p, "r") as zf:
                self.assertIn("word/document.xml", zf.namelist())
                doc_xml = zf.read("word/document.xml").decode("utf-8")
                ET.fromstring(doc_xml)
                self.assertIn("Scores Document", doc_xml)
                self.assertIn("Item &amp; &lt;25&gt;", doc_xml)

    def test_threshold_20_rows_auto_export_download_and_isolation(self):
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

                    # 20 rows -> no auto attachment
                    am = app.attachments
                    small_json = json.dumps({"columns": ["n"], "rows": [[i] for i in range(TABLE_ROW_INLINE_LIMIT)]})
                    self.assertEqual(am.maybe_export_from_reply(small_json), [])

                    # 25 rows markdown -> auto xlsx attachment via mocked turn
                    md_table = "| Row | Val |\n| --- | --- |\n" + "\n".join(f"| {i} | v{i} |" for i in range(1, 26))
                    with patch.object(b, "handle", lambda prompt: print(f"\nBaxx:\n{md_table}")):
                        res_xlsx = _post("/api/chat", {"message": "show 25 rows"})
                    self.assertTrue(res_xlsx["ok"])
                    self.assertEqual(len(res_xlsx["attachments"]), 1)
                    att = res_xlsx["attachments"][0]
                    self.assertEqual(att["format"], "xlsx")
                    self.assertEqual(att["row_count"], 25)

                    # Downloadable from active account & persisted on chat message
                    with urllib.request.urlopen(base + att["url"], timeout=5) as resp:
                        blob = resp.read()
                        self.assertIn("spreadsheetml.sheet", resp.headers.get("Content-Type", ""))
                        self.assertGreater(len(blob), 200)
                    active_chat = app.chats.get_active_chat()
                    self.assertEqual(active_chat["messages"][-1]["attachments"][0]["filename"], att["filename"])

                    # Requesting as doc creates .docx
                    with patch.object(b, "handle", lambda prompt: print(f"\nBaxx:\n{md_table}")):
                        res_doc = _post("/api/chat", {"message": "show 25 rows as a word document"})
                    self.assertEqual(res_doc["attachments"][0]["format"], "docx")

                    # Account isolation: Account 2 cannot download Account 1's attachment
                    acct2 = _post("/api/accounts", {"name": "Second", "activate": True})
                    self.assertTrue(acct2["ok"])
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(base + att["url"], timeout=5)
                    self.assertEqual(ctx.exception.code, 404)

                    # Traversal attempt blocked
                    with self.assertRaises(urllib.error.HTTPError) as ctx2:
                        urllib.request.urlopen(base + "/api/attachments/..%2Faccounts.json", timeout=5)
                    self.assertEqual(ctx2.exception.code, 404)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    b.shutdown()

    def test_ui_build_html_table_caps_at_20_rows(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        html = (Path(__file__).resolve().parent.parent / "core" / "ui" / "static" / "index.html").read_text(encoding="utf-8")
        m_cap = re.search(r"const MAX_INLINE_TABLE_ROWS = \d+;", html)
        m_tbl = re.search(r"function buildHtmlTable\(headers, rows, opts = \{\}\) \{[\s\S]*?\n\}", html)
        self.assertIsNotNone(m_cap)
        self.assertIsNotNone(m_tbl)

        script = (
            m_cap.group(0) + "\n" + m_tbl.group(0) + "\n"
            "const mkEl = (tag) => ({ tag, className: '', textContent: '', style: {}, children: [], appendChild(c){ this.children.push(c); } });\n"
            "global.document = { createElement: mkEl };\n"
            "const r20 = Array.from({length: 20}, (_, i) => [i+1]);\n"
            "const r25 = Array.from({length: 25}, (_, i) => [i+1]);\n"
            "const t20 = buildHtmlTable(['N'], r20);\n"
            "const t25 = buildHtmlTable(['N'], r25);\n"
            "const countBodyRows = (wrap) => { const tbl = wrap.children.find(c => c.tag === 'table'); return tbl.children[1].children.length; };\n"
            "const hasCapNote = (wrap) => wrap.children.some(c => c.className === 'table-cap-note');\n"
            "process.stdout.write(JSON.stringify({ rows20: countBodyRows(t20), note20: hasCapNote(t20), rows25: countBodyRows(t25), note25: hasCapNote(t25) }));\n"
        )
        out = json.loads(subprocess.check_output([node, "-e", script], text=True))
        self.assertEqual(out["rows20"], 20)
        self.assertFalse(out["note20"])
        self.assertEqual(out["rows25"], 20)
        self.assertTrue(out["note25"])


if __name__ == "__main__":
    unittest.main()
