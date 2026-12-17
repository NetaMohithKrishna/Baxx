"""Regression tests for chat/trace audit findings, curiosity popup dialog, memory updates, and APIs."""

from __future__ import annotations

import contextlib
from datetime import datetime
from http.server import ThreadingHTTPServer
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
import urllib.request


class TestAuditAndCuriosityFixes(unittest.TestCase):
    def test_memory_update_compound_forget_list_and_no_fuzzy_misroute(self):
        from baxx import Baxx

        b = Baxx()
        try:
            b.runtime.is_healthy = lambda: True
            b.runtime.start = lambda: None

            # Store compound preference
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                b.handle('Remember that my preferred programming language is TypeScript and my main project is called "PulseTrace".')
            self.assertIn("Remembered.", buf.getvalue())

            # Update language from TypeScript -> Rust cleanly in-place
            buf_upd = io.StringIO()
            with contextlib.redirect_stdout(buf_upd):
                b.handle(
                    "Update my persistent memory: change my preferred programming language from TypeScript to Rust, "
                    "and keep my main project name unchanged."
                )
            self.assertIn("Updated memory.", buf_upd.getvalue())
            long_texts = [x["text"] for x in b.memory.current()["long"]]
            joined = "\n".join(long_texts)
            self.assertIn("Rust", joined)
            self.assertNotIn("TypeScript", joined)
            self.assertIn("PulseTrace", joined)

            # Forget only the quoted project while preserving Rust
            buf_fgt = io.StringIO()
            with contextlib.redirect_stdout(buf_fgt):
                b.handle('Forget my main project name ("PulseTrace") from persistent memory, while keeping my preferred programming language.')
            self.assertIn("Forgotten.", buf_fgt.getvalue())

            # List everything in memory
            buf_list = io.StringIO()
            with contextlib.redirect_stdout(buf_list):
                b.handle("List everything you currently have stored in persistent memory. If you no longer have a project name stored, say so clearly.")
            list_out = buf_list.getvalue()
            self.assertIn("Rust", list_out)
            self.assertNotIn("PulseTrace", list_out)

            # Never misroute ambiguous chat phrases via reranker into memory_write / memory_delete
            for phrase in ("Show me that stored knowledge once", "This information is all wrong"):
                bir = b.canonicalizer.parse(phrase)
                self.assertNotIn(bir.route, ("memory_write", "memory_delete"), phrase)
        finally:
            b.shutdown()

    def test_curiosity_popup_endpoint_and_no_chat_pollution(self):
        from baxx import Baxx
        from core.ui.server import BaxxUIApp, make_handler

        b = Baxx()
        try:
            app = BaxxUIApp(baxx=b)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_port}"
            try:
                b.runtime.is_healthy = lambda: True
                b.runtime.start = lambda: None
                b.llm.generate = lambda prompt, **kw: "Hello! Pure reply without trailing curiosity."
                b.adaptive.curiosity.cooldown_turns = 1
                b.adaptive.curiosity.turns_since_last = 1
                b.adaptive.curiosity.enqueue("off_topic_interests", "Side curiosity—what hobbies do you enjoy?")

                req = urllib.request.Request(
                    base + "/api/chat",
                    data=json.dumps({"message": "Tell me about distributed tracing"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                res = json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
                self.assertTrue(res["ok"])
                self.assertEqual(res["reply"], "Hello! Pure reply without trailing curiosity.")
                self.assertIsNotNone(res.get("curiosity_prompt"))
                self.assertIn("hobbies", res["curiosity_prompt"]["question"])

                # Next regular chat prompt must NOT be captured as curiosity answer
                req2 = urllib.request.Request(
                    base + "/api/chat",
                    data=json.dumps({"message": "Explain how Raft consensus elects a leader in distributed systems"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                urllib.request.urlopen(req2, timeout=25).read()
                self.assertEqual(b.adaptive.curiosity.status()["answered_count"], 0)
                self.assertNotIn("Raft", json.dumps(b.memory.current()["long"]))

                # Explicit dialog submission saves cleanly
                ans_req = urllib.request.Request(
                    base + "/api/adaptive/curiosity",
                    data=json.dumps({
                        "action": "answer",
                        "topic": "off_topic_interests",
                        "answer": "Astrophotography and hiking.",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                ans_res = json.loads(urllib.request.urlopen(ans_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(ans_res["saved"])
                self.assertEqual(ans_res["curiosity"]["answered_count"], 1)
                self.assertIn("Astrophotography", json.dumps(b.memory.current()))

                # UI includes Curiosity Popup modal markup & clarification instruction in prompt
                html = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8")
                self.assertIn("curiosity-popup-modal", html)
                self.assertIn("showCuriosityDialog", html)
                prompt_built = b._build_llm_prompt("Show")
                self.assertIn("ask a concise clarifying question directly in your reply BEFORE guessing", prompt_built)
            finally:
                app._closed.set()
                with app._event_cond:
                    app._event_cond.notify_all()
                srv.shutdown()
                srv.server_close()
        finally:
            b.shutdown()

    def test_streaming_filters_emojis_when_disabled_and_trace_seq_contiguous(self):
        from baxx import Baxx
        from core.ui.server import BaxxUIApp, make_handler

        b = Baxx()
        try:
            b.persona.set_use_emojis(False)
            b.runtime.is_healthy = lambda: True
            b.runtime.start = lambda: None
            b.llm.generate_stream = lambda prompt, **kw: iter(["Sure, ", "here you go! ", "😊✨"])

            app = BaxxUIApp(baxx=b)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_port}"
            try:
                req = urllib.request.Request(
                    base + "/api/chat/stream",
                    data=json.dumps({"message": "Explain how UART works simply"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                body = urllib.request.urlopen(req, timeout=5).read().decode("utf-8")
                self.assertNotIn("😊", body)
                self.assertNotIn("✨", body)

                # Verify latest saved trace has contiguous step seqs [1, 2, ...] and runtime_config/context_breakdown
                tr = b._last_finished_trace
                self.assertIsNotNone(tr)
                seqs = [s["seq"] for s in tr["steps"]]
                self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
                self.assertIn("runtime_config", tr["telemetry"])
                self.assertIn("context_breakdown", tr)
            finally:
                app._closed.set()
                with app._event_cond:
                    app._event_cond.notify_all()
                srv.shutdown()
                srv.server_close()
        finally:
            b.shutdown()

    def test_ddgs_brave_empty_title_skip_builtin_apis_and_synthesizer_remap(self):
        from core.apis import WebAPIManager
        from core.research.hybrid_client import RetrievedEvidence
        from core.research.synthesizer import ResearchSynthesizer
        from core.research.web import DirectAPIError, WebSearchProvider
        from core.router import Router

        # 1. Router recognizes explicit research / ArXiv / OpenMeteo / GitHub prompts
        r = Router()
        for q in (
            "Conduct web research on the current open standards for AI agent tool calling.",
            "Find 3 recent ArXiv papers on tool-use in small language models.",
            "Use OpenMeteo to get the current temperature for Chennai, India.",
            'Use the GitHub tool to check the repository "nonexistent-org-999/fake-pulse-agent-2026".',
        ):
            _, info = r.route(q)
            self.assertEqual(info.get("intent"), "search_request", q)

        # 2. DDGS skips titleless Brave results instead of discarding Yahoo results
        provider = WebSearchProvider()
        def _fake_backend(backend, query, max_results):
            if backend == "brave":
                return [{"title": "", "href": "https://example.com/ad", "body": "x"}] * 10
            if backend == "yahoo":
                return [{"title": "Real MCP Doc", "href": "https://modelcontextprotocol.io", "body": "Spec"}]
            return []

        with mock.patch.object(provider, "_search_backend", side_effect=_fake_backend), mock.patch.object(
            provider, "_active_text_backends", return_value=("brave", "yahoo")
        ):
            hits = provider.search("Model Context Protocol", max_results=5)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].title, "Real MCP Doc")

        # 3. Direct built-in OpenMeteo error propagates cleanly without Wikipedia fallback
        with tempfile.TemporaryDirectory() as tmp:
            mgr = WebAPIManager(path=Path(tmp) / "web_apis.json")
            with mock.patch.object(mgr, "call", return_value={"ok": True, "data": {"results": []}}):
                p2 = WebSearchProvider(web_api_manager=mgr)
                with self.assertRaises(DirectAPIError) as ctx:
                    p2.search('Use OpenMeteo to get weather in "Atlantis, Ocean Floor"')
                self.assertIn("not found", str(ctx.exception))

            # ArXiv XML parsing
            xml_sample = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<feed xmlns="http://www.w3.org/2005/Atom">'
                "<entry>"
                "<title>Small Models Tool Calling</title>"
                "<id>https://arxiv.org/abs/2501.00001</id>"
                "<published>2025-01-05T00:00:00Z</published>"
                "<summary>A study of tool calling.</summary>"
                "<author><name>Jane Doe</name></author>"
                "</entry></feed>"
            )
            with mock.patch.object(mgr, "call", return_value={"ok": True, "data": xml_sample}):
                ax_hits = mgr.query_builtin_free_apis("Find 3 recent ArXiv papers on tool calling")
                self.assertEqual(len(ax_hits), 1)
                self.assertEqual(ax_hits[0]["source"], "arxiv_api")
                self.assertIn("Jane Doe", ax_hits[0]["body"])

        # 4. ResearchSynthesizer remaps [S1] when evidence uses source_rank=3
        syn = ResearchSynthesizer()
        ev = [
            RetrievedEvidence(
                rank=3,
                score=0.9,
                final_score=0.9,
                retrieval_score=0.9,
                authority_score=None,
                source_index=3,
                source_rank=3,
                title="NVDA Quote",
                url="https://finnhub.io/api/v1/quote?symbol=NVDA",
                domain="finnhub.io",
                evidence_level="official",
                header=None,
                parent_headers=[],
                content="NVIDIA price is 135.50 USD.",
            )
        ]
        repaired = syn._repair_citations("NVIDIA is trading at 135.50 USD [S1].", ev)
        self.assertIn("[S3]", repaired)
        self.assertNotIn("[S1]", repaired)
        syn._validate_answer(repaired, ev)

    def test_date_math_compound_explain_and_local_coding_bugfix(self):
        from baxx import Baxx
        from core.agents.intake import looks_like_coding_task
        from tools.date_time import compute_date_math

        fixed_now = datetime(2026, 12, 17, 9, 30, 0)
        dm = compute_date_math(
            "What is the current date and time, what day of the week will it be 47 days from today, and how many days are left until the end of the year?",
            now=fixed_now,
        )
        self.assertIsNotNone(dm)
        self.assertIn("Tuesday, 02 February 2027", dm)
        self.assertIn("14 days", dm)

        dm2 = compute_date_math(
            "Calculate 0.1 + 0.2 and explain any floating-point representation nuance, then tell me the exact date 100 days before December 17, 2026 and what day of the week it was.",
            now=fixed_now,
        )
        self.assertIn("Tuesday, 08 September 2026", dm2)

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GROQ_API_KEY", None)
            os.environ.pop("CEREBRAS_API_KEY", None)
            self.assertTrue(
                looks_like_coding_task(
                    'Inspect "stats_cli.py" and fix a bug where passing a column with missing values crashes.'
                )
            )

        b = Baxx()
        try:
            ok_comp, _ = b.dispatcher.dispatch_compound(
                "Calculate 0.1 + 0.2 and explain any floating-point representation nuance, then tell me the exact date 100 days before December 17, 2026."
            )
            self.assertFalse(ok_comp)
        finally:
            b.shutdown()

    def test_prompt_slim_contextual_ddgs_order_multifile_and_weather_fahrenheit(self):
        from baxx import Baxx
        from core.agents.decomposer import TaskDecomposer
        from core.agents.todo import TodoItem, TodoKind
        from core.apis import WebAPIManager
        from core.research.web import WebSearchProvider

        # 1. Yahoo precedes Brave in DDGS backends
        bks = WebSearchProvider.BACKENDS
        self.assertLess(bks.index("yahoo"), bks.index("brave"))

        # 2. Slimmed system prompt + contextual rules only when relevant
        b = Baxx()
        try:
            self.assertLess(len(b.system_prompt), 2000)
            p_chat = b._build_llm_prompt("Hello there, how is your day?")
            p_math = b._build_llm_prompt("Solve x^2 - 5*x + 6 = 0", intent="calculation")
            p_hw = b._build_llm_prompt("How do I choose an MCU board and pinout for my project?")
            self.assertNotIn("Math Formatting Rule", p_chat)
            self.assertIn("Math Formatting Rule", p_math)
            self.assertNotIn("Hardware Grounding Rule", p_chat)
            self.assertIn("Hardware Grounding Rule", p_hw)
        finally:
            b.shutdown()

        # 3. Multi-file coding plan ensures all mentioned files are covered
        dec = TaskDecomposer()
        partial = [TodoItem(id=1, description="Create formatter.py helper", kind=TodoKind.CODE, files=["formatter.py"])]
        ensured = dec._ensure_mentioned_files(
            'Create helper "formatter.py" and wire "stats_cli.py" to import and call format_summary.',
            partial,
        )
        self.assertEqual(len(ensured), 2)
        self.assertIn("stats_cli.py", ensured[1].files)

        # 4. OpenMeteo Fahrenheit calculation via deterministic calculator
        with tempfile.TemporaryDirectory() as tmp:
            mgr = WebAPIManager(path=Path(tmp) / "web_apis.json")
            with mock.patch.object(
                mgr,
                "call",
                side_effect=[
                    {"ok": True, "data": {"results": [{"name": "Tokyo", "admin1": "Tokyo", "country": "Japan", "latitude": 35.68, "longitude": 139.69}]}},
                    {"ok": True, "data": {"timezone": "Asia/Tokyo", "current": {"temperature_2m": 20, "wind_speed_10m": 5, "precipitation": 0, "relative_humidity_2m": 50, "time": "2026-12-17T21:00"}, "current_units": {"temperature_2m": "°C", "wind_speed_10m": "km/h", "precipitation": "mm"}}},
                ],
            ):
                hits = mgr.query_builtin_free_apis("Check weather in Tokyo using OpenMeteo and convert Celsius to Fahrenheit")
                self.assertEqual(len(hits), 1)
                self.assertIn("20°C (68°F)", hits[0]["body"])

    def test_trafilatura_markdown_firefox_engine_captcha_retry_ui_and_searxng(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
        from baxx import Baxx
        from core.apis import WebAPIManager
        from core.browser import CaptchaChallengeError, detect_playwright_browser
        from core.research.fetcher import html_to_markdown
        from core.ui.server import BaxxUIApp, make_handler

        # 1. Clean trafilatura boilerplate removal on full-sized article HTML
        noisy_html = (
            "<html><body>"
            "<div class='cookie-banner'>Accept all cookies spam banner</div>"
            "<div class='sidebar'>Sponsored ads click here</div>"
            "<article><h1>Baxx Browser Architecture</h1>"
            "<p>Read the <a href='https://example.com/spec'>spec</a> carefully. "
            + ("Structured evidence improves grounded 7B synthesis significantly. " * 22)
            + "</p></article></body></html>"
        )
        md = html_to_markdown(noisy_html)
        self.assertIn("# Baxx Browser Architecture", md)
        self.assertIn("[spec](https://example.com/spec)", md)
        self.assertNotIn("Sponsored ads click here", md)

        # 2. Playwright engine detection & warm Firefox render on localhost
        bw = detect_playwright_browser()
        self.assertIn("preferred_engine", bw)
        self.assertIn("playwright_engines", bw)
        if (bw.get("playwright_engines") or {}).get("firefox"):
            self.assertEqual(bw["preferred_engine"], "firefox")
            class _JsPage(BaseHTTPRequestHandler):
                def do_GET(self):
                    body = (
                        b"<html><head><title>Warm Firefox Check</title></head>"
                        b"<body><main><h1>JS Rendered</h1><p id='target'>Initial</p>"
                        b"<script>document.getElementById('target').textContent='Hydrated Firefox OK';</script>"
                        b"</main></body></html>"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                def log_message(self, *args):
                    return
            page_srv = HTTPServer(("127.0.0.1", 0), _JsPage)
            pth = threading.Thread(target=page_srv.serve_forever, daemon=True)
            pth.start()
            b_tmp = Baxx()
            try:
                res1 = b_tmp.browser_manager.fetch_rendered(
                    f"http://127.0.0.1:{page_srv.server_port}/",
                    allow_local_ports={page_srv.server_port},
                )
                self.assertTrue(res1["ok"])
                self.assertIn(res1["engine"], ("firefox", "chromium"))
                self.assertIn("Hydrated Firefox OK", res1["text"])
            finally:
                b_tmp.shutdown()
                page_srv.shutdown()
                page_srv.server_close()

        # 3. Local SearXNG JSON integration ahead of DDGS
        class _FakeSearx(BaseHTTPRequestHandler):
            def do_GET(self):
                payload = json.dumps({
                    "results": [
                        {"title": "SearXNG Live Hit", "url": "https://example.org/searx", "content": "Fast meta-search result"}
                    ]
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            def log_message(self, *args):
                return

        sx_srv = HTTPServer(("127.0.0.1", 0), _FakeSearx)
        sx_th = threading.Thread(target=sx_srv.serve_forever, daemon=True)
        sx_th.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch.dict(os.environ, {"BAXX_SEARXNG_URL": f"http://127.0.0.1:{sx_srv.server_port}"}):
                    mgr = WebAPIManager(path=Path(tmp) / "apis.json")
                    hits = mgr.search_via_keyed_apis("local ai search", max_results=3)
                    self.assertEqual(len(hits), 1)
                    self.assertEqual(hits[0]["source"], "searxng_api")
                    self.assertEqual(hits[0]["title"], "SearXNG Live Hit")
        finally:
            sx_srv.shutdown()
            sx_srv.server_close()

        # 4. Web UI CAPTCHA banner payload & captcha-open / captcha-complete routes
        b = Baxx()
        try:
            app = BaxxUIApp(baxx=b)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_port}"
            try:
                with mock.patch.object(
                    b._get_research_manager(),
                    "research",
                    side_effect=CaptchaChallengeError("https://verify.example/gate", "Turnstile Gate"),
                ):
                    req = urllib.request.Request(
                        base + "/api/chat",
                        data=json.dumps({"message": "search the web for example topic"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                        method="POST",
                    )
                    res = json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
                self.assertTrue(res["ok"])
                self.assertIsNotNone(res.get("captcha_challenge"))
                self.assertEqual(res["captcha_challenge"]["url"], "https://verify.example/gate")

                with mock.patch.object(
                    app.browser_manager,
                    "open_captcha_in_ai_profile",
                    return_value={"ok": True, "opened": True, "engine": "firefox", "url": "https://verify.example/gate"},
                ) as m_open:
                    op_req = urllib.request.Request(
                        base + "/api/browser/captcha-open",
                        data=json.dumps({"url": "https://verify.example/gate"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                        method="POST",
                    )
                    op_res = json.loads(urllib.request.urlopen(op_req, timeout=10).read().decode("utf-8"))
                    self.assertTrue(op_res["ok"])
                    self.assertTrue(m_open.called)

                comp_req = urllib.request.Request(
                    base + "/api/browser/captcha-complete",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                comp_res = json.loads(urllib.request.urlopen(comp_req, timeout=10).read().decode("utf-8"))
                self.assertTrue(comp_res["ok"])

                html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
                self.assertIn("chat-captcha-banner", html)
                self.assertIn("showCaptchaBanner", html)
                self.assertIn("Continue / Retry", html)
            finally:
                app._closed.set()
                with app._event_cond:
                    app._event_cond.notify_all()
                srv.shutdown()
                srv.server_close()
        finally:
            b.shutdown()


if __name__ == "__main__":
    unittest.main()
