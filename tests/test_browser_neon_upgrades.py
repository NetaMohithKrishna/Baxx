"""Tests for Opera Neon-inspired Comet-Lite upgrades:
1. Composable Browser Skill Cards (`core/browser_cards.py`)
2. Per-chat Browser Task Context (`core/browser_task_context.py`)
3. Local stdio MCP server (`tools/mcp_servers/browser_mcp.py`)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.browser_agent import run_comet_lite_browse
from core.browser_cards import MAX_ACTIVE_CARDS, format_cards_for_prompt, list_browser_cards, resolve_browser_cards
from core.browser_task_context import BrowserTaskContextStore
from tools.mcp_servers.browser_mcp import _validate_target_url, build_browser_mcp_server


class TestBrowserNeonUpgrades(unittest.TestCase):
    def test_browser_skill_cards_cap_and_formatting(self) -> None:
        slugs = {c.slug for c in list_browser_cards()}
        self.assertTrue({"compare_table", "pull_specs", "fact_check", "extract_links"}.issubset(slugs))

        resolved = resolve_browser_cards(["compare-table", "compare_table", "unknown", "pull_specs", "fact_check"])
        self.assertEqual(len(resolved), MAX_ACTIVE_CARDS)
        self.assertEqual([c.slug for c in resolved], ["compare_table", "pull_specs"])

        block = format_cards_for_prompt(["compare_table"])
        self.assertIn("Comparison Table", block)
        self.assertIn("Markdown comparison table", block)
        self.assertEqual(format_cards_for_prompt([]), "")

    def test_per_chat_browser_task_context_isolation_and_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_file = Path(tmp) / "browser_ctx.json"
            store = BrowserTaskContextStore(store_file, max_pages=3, max_summary_chars=120)

            store.record_pages("chat_a", [
                {"url": "https://a.example/1", "title": "Page A1", "text": "alpha " * 50},
                {"url": "https://a.example/2", "title": "Page A2", "text": "beta summary"},
                {"url": "https://a.example/3", "title": "Page A3", "text": "gamma summary"},
                {"url": "https://a.example/4", "title": "Page A4", "text": "delta summary"},
            ])
            store.record_pages("chat_b", [
                {"url": "https://b.example/1", "title": "Page B1", "text": "other chat only"},
            ])

            # Bounded to 3 newest pages & isolated per chat
            pages_a = store.get_pages("chat_a")
            self.assertEqual([p.url for p in pages_a], [
                "https://a.example/2",
                "https://a.example/3",
                "https://a.example/4",
            ])
            prompt_a = store.format_for_prompt("chat_a")
            self.assertIn("Page A2", prompt_a)
            self.assertNotIn("Page B1", prompt_a)

            # Persistence round-trip
            reloaded = BrowserTaskContextStore(store_file, max_pages=3, max_summary_chars=120)
            self.assertEqual([p.url for p in reloaded.get_pages("chat_b")], ["https://b.example/1"])

            reloaded.clear_chat("chat_b")
            self.assertEqual(reloaded.get_pages("chat_b"), [])

    def test_browser_mcp_server_tools_ssrf_and_submit_block(self) -> None:
        class FakeBrowserManager:
            def __init__(self) -> None:
                self.closed = False

            def fetch_and_snapshot(self, url: str) -> dict:
                return {
                    "url": url,
                    "title": "Demo",
                    "refs": [
                        {"ref": "e1", "tag": "input", "label": "Search"},
                        {"ref": "e2", "tag": "button", "type": "submit", "label": "Buy Now"},
                        {"ref": "e3", "tag": "a", "label": "Docs"},
                    ],
                    "text": "Hello Comet-Lite",
                }

            def interactive_click(self, ref: str) -> dict:
                return {"url": "https://example.com/docs", "clicked": ref, "refs": []}

            def interactive_fill(self, ref: str, value: str) -> dict:
                return {"url": "https://example.com", "filled": (ref, value), "refs": []}

            def close(self) -> None:
                self.closed = True

        # SSRF & scheme guards
        with self.assertRaises(ValueError):
            _validate_target_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            _validate_target_url("http://169.254.169.254/latest/meta-data/")
        with self.assertRaises(ValueError):
            _validate_target_url("http://127.0.0.1:8765/", allow_localhost=False)
        self.assertEqual(
            _validate_target_url("http://127.0.0.1:8765/", allow_localhost=True),
            "http://127.0.0.1:8765/",
        )

        bm = FakeBrowserManager()
        srv = build_browser_mcp_server(browser_manager=bm)
        listed = srv.handle_message({"id": 1, "method": "tools/list"})
        tool_names = [t["name"] for t in listed["result"]["tools"]]
        self.assertEqual(tool_names, ["browser_open", "browser_snapshot", "browser_click", "browser_fill", "browser_close"])

        open_res = srv.handle_message({
            "id": 2,
            "method": "tools/call",
            "params": {"name": "browser_open", "arguments": {"url": "https://example.com"}},
        })
        self.assertFalse(open_res["result"]["isError"])

        # Submit/buy button must be blocked by default
        blocked_res = srv.handle_message({
            "id": 3,
            "method": "tools/call",
            "params": {"name": "browser_click", "arguments": {"ref": "e2"}},
        })
        self.assertTrue(blocked_res["result"]["isError"])
        self.assertIn("browser_submit", blocked_res["result"]["content"][0]["text"])

        # Non-submit link click succeeds
        ok_click = srv.handle_message({
            "id": 4,
            "method": "tools/call",
            "params": {"name": "browser_click", "arguments": {"ref": "e3"}},
        })
        self.assertFalse(ok_click["result"]["isError"])

        # Close clears state
        close_res = srv.handle_message({
            "id": 5,
            "method": "tools/call",
            "params": {"name": "browser_close", "arguments": {}},
        })
        self.assertFalse(close_res["result"]["isError"])
        self.assertTrue(bm.closed)

    def test_run_comet_lite_browse_injects_cards_and_records_chat_context(self) -> None:
        captured_goals: list[str] = []
        ctx_store = BrowserTaskContextStore()

        class FakeBM:
            def run_interactive_session(self, url, _planner, **_kw):
                return {
                    "ok": True,
                    "url": url,
                    "pages": [{"url": url, "title": "Spec Page", "text": "VRAM: 4GB. License: MIT."}],
                }

        fake_baxx = SimpleNamespace(
            browser_manager=FakeBM(),
            browser_task_context=ctx_store,
            _synthesize_browser_pages=lambda goal, _pages: (captured_goals.append(goal) or "ok"),
        )
        res = run_comet_lite_browse(
            fake_baxx,
            "https://example.com/specs",
            "Summarize specs",
            max_steps=1,
            cards=["pull_specs"],
            chat_id="chat_xyz",
        )
        self.assertTrue(res["ok"])
        self.assertIn("Pull Specs", captured_goals[0])
        self.assertEqual([p.url for p in ctx_store.get_pages("chat_xyz")], ["https://example.com/specs"])


if __name__ == "__main__":
    unittest.main()
