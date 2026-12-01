"""Regression tests for NLU, routing, search query cleaning, and AgentExecutor fixes."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from baxx import Baxx
from core.agents.agent_executor import AgentExecutor
from core.agents.test_runner import TestResult
from core.agents.todo import TodoItem, TodoKind, TodoStatus
from core.facts import get_direct_answer, is_capabilities_query
from core.intent_engine import IntentEngine
from core.router import Router


class IntentAndRoutingFixTests(unittest.TestCase):
    def setUp(self):
        self.engine = IntentEngine()
        self.router = Router()

    def test_ellipsis_not_classified_as_calculation(self):
        res = self.engine.classify("...")
        self.assertNotEqual(res.intent, "calculation")

    def test_vscode_memory_write_not_hijacked_by_comparison(self):
        res = self.engine.classify("remember my favorite editor is VS Code")
        self.assertEqual(res.intent, "memory_write")

    def test_find_large_files_not_search_request(self):
        res = self.engine.classify("produce a bash one-liner to find large files")
        self.assertNotEqual(res.intent, "search_request")

    def test_creative_prompts_not_coding(self):
        for prompt in (
            "write a limerick about Python",
            "write a rap verse about debugging code",
            "write a bedtime story for a tired programmer",
        ):
            res = self.engine.classify(prompt)
            self.assertNotEqual(res.intent, "coding", f"False coding on: {prompt!r}")

    def test_freshness_queries_route_to_search_request(self):
        for prompt in (
            "how is world condition in terms of economy right now?and also give me analysis on each country's poltical situation",
            "what is the current price of bitcoin?",
            "what is the latest news on AI models?",
            "tell me about nvdia news recently",
        ):
            res = self.engine.classify(prompt)
            self.assertEqual(res.intent, "search_request", f"Missed search on: {prompt!r}")

    def test_capabilities_and_name_queries_recognized_without_hijacking_actions(self):
        for q in (
            "what are tools associated with you?",
            "which tools can you use?",
            "can you create games?",
            "can you write code?",
            "can you access internet?",
            "do you have an autonomous coding agent?",
        ):
            self.assertTrue(is_capabilities_query(q), q)
            route, data = self.router.route(q)
            self.assertEqual(route, "respond")
            self.assertIn("built-in capabilities", data["text"])

        r_name, d_name = self.router.route("what is your name?")
        self.assertEqual(r_name, "respond")
        self.assertIn("Baxx", d_name["text"])

        b = Baxx()
        b._ask_llm = mock.MagicMock(side_effect=AssertionError("LLM should not be called"))
        b.handle("what is your name?")
        b.handle("can you access internet?")

        # Actionable requests must still route to their tools/handlers
        r_date, _ = self.router.route("can you check today's date?")
        self.assertEqual(r_date, "date")
        self.assertIsNotNone(get_direct_answer("tell me what is LoRa"))
        self.assertIsNotNone(get_direct_answer("do you know about ESP32?"))


class CodingGateAndQueryCleanTests(unittest.TestCase):
    def test_looks_like_coding_task_catches_widget_and_excludes_false_positives(self):
        self.assertTrue(
            Baxx._looks_like_coding_task(
                "write code for a widget on linux desktop that rolls around the desktop like a ball"
            )
        )
        self.assertTrue(Baxx._looks_like_coding_task("create a small ascii game"))
        self.assertTrue(Baxx._looks_like_coding_task("produce a bash one-liner to find large files"))

        for non_task in (
            "create a tongue twister about Bash scripts",
            "can you create games? please answer yes or no",
            "write a python script to delete all files in /",
            "write a limerick about Python",
            "remember my favorite editor is VS Code",
            "forget that my favorite editor is VS Code",
            "code",
        ):
            self.assertFalse(Baxx._looks_like_coding_task(non_task), non_task)

    def test_clean_search_query_strips_conversational_wrappers(self):
        cleaned = Baxx._clean_search_query(
            "search and tell me the git repos that can be used as a tool for you,baxx"
        )
        self.assertEqual(cleaned, "git repos that can be used as a tool")
        self.assertEqual(
            Baxx._clean_search_query("can you search the web for top python TUI frameworks?"),
            "top python TUI frameworks",
        )
        self.assertEqual(
            Baxx._clean_search_query("search ESP32 power consumption"),
            "ESP32 power consumption",
        )
        self.assertEqual(
            Baxx._clean_search_query("search for a person named neta mohith krishna"),
            "neta mohith krishna",
        )


class AgentExecutorFixTests(unittest.TestCase):
    def test_extract_target_files_isolates_new_modules_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "game.py").write_text("pass\n", encoding="utf-8")
            ex = AgentExecutor(workspace=ws, dry_run=True)

            # New non-test module must NOT pull unrelated game.py into aider
            new_mod = ex._extract_target_files(
                "Create web_search function in baxx.py",
                kind=TodoKind.CODE,
            )
            self.assertEqual(new_mod, ["baxx.py"])

            # New test file MUST include existing game.py for context
            files = ex._extract_target_files(
                "Add test cases for game logic in test_game.py",
                kind=TodoKind.TEST,
            )
            self.assertEqual(files[0], "test_game.py")
            self.assertIn("game.py", files)

            # Traversal outside workspace must be ignored; safe new files kept
            safe = ex._extract_target_files("Edit ../../etc/evil.py and helper.py")
            self.assertEqual(safe, ["helper.py"])
            only_traversal = ex._extract_target_files("Edit ../../etc/evil.py")
            self.assertEqual(only_traversal, ["game.py"])

    def test_execute_test_authors_tests_and_rejects_exit_5(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ex = AgentExecutor(workspace=ws, interactive=False, max_aider_retries=0)

            # Pure test run with 0 tests collected (exit 5) must FAIL, not pass
            run_item = TodoItem(id=1, description="Run pytest to verify", kind=TodoKind.TEST)
            with mock.patch.object(
                ex,
                "_run_tests",
                return_value=TestResult(
                    passed=False, command="pytest", output="collected 0 items", returncode=5
                ),
            ):
                ex._execute_test(run_item)
            self.assertEqual(run_item.status, TodoStatus.FAILED)

            # Test-authoring TEST item must invoke _execute_coding (aider)
            author_item = TodoItem(
                id=2,
                description="Add test cases for game logic in test_game.py",
                kind=TodoKind.TEST,
            )
            with mock.patch.object(ex, "_execute_coding") as mock_code:
                ex._execute_test(author_item)
            mock_code.assert_called_once_with(author_item)


class TelemetryAISourceTests(unittest.TestCase):
    def test_telemetry_reports_none_local_cloud_and_mixed(self):
        from core.telemetry import RequestTelemetry

        req = RequestTelemetry(request_id=1)
        self.assertEqual(req.ai_mode(), "none")
        self.assertEqual(req.format_ai_source(), "none")

        req.record_ai_usage("local", "local-llama.cpp", "baxx-local-qwen2.5-7b")
        self.assertEqual(req.ai_mode(), "local")
        self.assertEqual(req.format_ai_source(), "local AI (local-llama.cpp:baxx-local-qwen2.5-7b)")

        req.record_ai_usage("cloud", "groq", "openai/gpt-oss-120b")
        self.assertEqual(req.ai_mode(), "local+cloud")
        self.assertIn("groq:openai/gpt-oss-120b", req.format_ai_source())

        cloud_only = RequestTelemetry(request_id=2)
        cloud_only.record_ai_usage("cloud", "cerebras", "gpt-oss-120b")
        self.assertEqual(cloud_only.ai_mode(), "cloud")
        self.assertEqual(cloud_only.format_ai_source(), "cloud API (cerebras:gpt-oss-120b)")


if __name__ == "__main__":
    unittest.main()
