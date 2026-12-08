"""Tests for 7B primary vs 1.5B-Instruct parallel coding workers, wave scheduling, and 1-call chat."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.agents.agent_executor import AgentExecutor
from core.agents.base import AgentBackend, AgentResult
from core.agents.decomposer import TaskDecomposer
from core.agents.test_runner import TestResult
from core.agents.todo import TodoItem, TodoKind, TodoList
from core.compute.types import AcceleratorKind, ComputePlan
from core.runtime import LLMRuntime


class ParallelCodingWorkerTests(unittest.TestCase):
    def test_runtime_defaults_7b_q8_kv_and_worker_1_5b_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            p7 = mdir / "baxx-qwen2.5-7b.gguf"
            p15 = mdir / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"
            p7.write_bytes(b"7b")
            p15.write_bytes(b"15b")

            rt = LLMRuntime(model_path=p7, server_path="/bin/true")
            self.assertEqual(rt.slots, 1)
            self.assertFalse(rt.is_using_worker_model())
            self.assertEqual(LLMRuntime.find_worker_instruct_model(mdir), p15)

            # Verify switch_model captures -np 3 + q8_0 KV flags cleanly
            captured_cmds: list[list[str]] = []

            class _FakeProc:
                def poll(self):
                    return None
                def terminate(self):
                    pass
                def wait(self, timeout=None):
                    pass

            def _fake_popen(cmd, **kw):
                captured_cmds.append(list(cmd))
                return _FakeProc()

            fake_plan = ComputePlan(
                task_kind="llm",
                backend="llama_cpp",
                accelerator=AcceleratorKind.CUDA,
                device_ids=("0",),
                gpu_layers=-1,
                fit=True,
                reason="test",
            )
            with patch("core.runtime.subprocess.Popen", side_effect=_fake_popen), \
                 patch.object(rt.compute, "plan", return_value=fake_plan), \
                 patch.object(rt, "is_healthy", side_effect=[False, True, False, True, False, True]):
                rt.start()
                with patch.object(LLMRuntime, "find_worker_instruct_model", return_value=p15):
                    self.assertTrue(rt.switch_to_worker_instruct(slots=3))
                self.assertTrue(rt.is_using_worker_model())
                self.assertTrue(rt.restore_primary_model())
                self.assertFalse(rt.is_using_worker_model())

            worker_cmd = captured_cmds[1]
            self.assertIn("-np", worker_cmd)
            self.assertEqual(worker_cmd[worker_cmd.index("-np") + 1], "3")
            self.assertIn("--cache-type-k", worker_cmd)
            self.assertIn("q8_0", worker_cmd)
            self.assertEqual(captured_cmds[2][captured_cmds[2].index("-np") + 1], "1")

    def test_decomposer_parses_files_dependencies_and_contracts(self):
        parsed = [
            {
                "description": "Implement math helpers in calc.py",
                "kind": "code",
                "files": ["calc.py"],
                "depends_on": [],
                "contract": "def add(a: int, b: int) -> int",
            },
            {
                "description": "Implement formatting in fmt.py",
                "kind": "code",
                "files": ["fmt.py"],
                "depends_on": [99, 2],  # invalid / self deps stripped safely
            },
            {
                "description": "Write tests in test_app.py",
                "kind": "test",
                "files": ["test_app.py"],
                "depends_on": [1, 2],
            },
        ]
        items = TaskDecomposer._build_items(parsed)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].files, ["calc.py"])
        self.assertIn("def add", items[0].contract)
        self.assertEqual(items[1].depends_on, [])
        self.assertEqual(items[2].depends_on, [1, 2])

    def test_executor_runs_disjoint_coding_in_parallel_and_escalates_debug_to_7b(self):
        class _DummyRuntime:
            def __init__(self) -> None:
                self.events: list[str] = []
                self.worker_active = False

            def is_using_worker_model(self) -> bool:
                return self.worker_active

            def switch_to_worker_instruct(self, slots: int = 3) -> bool:
                self.worker_active = True
                self.events.append(f"worker:{slots}")
                return True

            def restore_primary_model(self, slots: int = 1) -> bool:
                self.worker_active = False
                self.events.append(f"primary7b:{slots}")
                return True

        class _BarrierBackend(AgentBackend):
            def __init__(self, rt: _DummyRuntime) -> None:
                self.rt = rt
                self.seen: list[tuple[str, bool]] = []
                self.barrier = threading.Barrier(2, timeout=3.0)
                self._lock = threading.Lock()

            def available(self) -> bool:
                return True

            def run(self, task: str, cwd: str, timeout: int = 120, files=None, **kw) -> AgentResult:
                f_label = (files or [""])[0]
                if f_label in ("mod_a.py", "mod_b.py"):
                    # Proves mod_a.py & mod_b.py are executing simultaneously in the same wave!
                    self.barrier.wait()
                    Path(cwd, f_label).write_text("x = 1\n", encoding="utf-8")
                elif f_label == "test_app.py":
                    Path(cwd, "test_app.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
                with self._lock:
                    self.seen.append((f_label, self.rt.worker_active))
                return AgentResult(ok=True, agent="mock", task=task, output=f"wrote {f_label}")

        class _FlakyThenPassTester:
            def __init__(self) -> None:
                self.test_calls = 0

            def run(self, command: str, cwd: str, timeout: int = 60) -> TestResult:
                if "test_app.py" in command:
                    self.test_calls += 1
                    if self.test_calls == 1:
                        return TestResult(passed=False, command=command, output="AssertionError", returncode=1)
                return TestResult(passed=True, command=command, output="1 passed", returncode=0)

        with tempfile.TemporaryDirectory() as tmp:
            rt = _DummyRuntime()
            backend = _BarrierBackend(rt)
            tester = _FlakyThenPassTester()
            ex = AgentExecutor(
                workspace=tmp,
                interactive=False,
                max_aider_retries=1,
                max_workers=3,
                runtime=rt,
                aider=backend,
                tester=tester,
            )
            todo = TodoList(
                source_prompt="build two modules and test",
                items=[
                    TodoItem(id=1, description="Write helper in mod_a.py", kind=TodoKind.CODE, files=["mod_a.py"]),
                    TodoItem(id=2, description="Write helper in mod_b.py", kind=TodoKind.CODE, files=["mod_b.py"]),
                    TodoItem(id=3, description="Add unit tests in test_app.py", kind=TodoKind.TEST, files=["test_app.py"], depends_on=[1, 2]),
                ],
            )
            res = ex.run(todo)
            self.assertTrue(res.success, res.summary)
            # Worker 1.5B ran parallel wave 1, escalated to 7B on test_app.py failure retry, ended on 7B!
            self.assertEqual(rt.events[0], "worker:3")
            self.assertIn("primary7b:1", rt.events)
            self.assertFalse(rt.worker_active)
            mod_flags = dict(backend.seen)
            self.assertTrue(mod_flags["mod_a.py"])
            self.assertTrue(mod_flags["mod_b.py"])

    def test_normal_conversation_skips_mcp_selector_when_no_tool_keywords(self):
        from baxx import Baxx
        from core.installer import install_mcp_pack

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
            }
            with patch.dict(os.environ, env):
                b = Baxx()
                b.quiet_telemetry = True
                try:
                    install_mcp_pack(
                        "math_solver",
                        mcp_manager=b.mcp_manager,
                        integration_manager=b.integration_manager,
                        capability_registry=b.capability_registry,
                        activation_manager=b.activation_manager,
                        permission_policy=b.tool_gate.policy,
                        auto_approve=True,
                    )
                    llm_calls = []

                    def _mock_gen(prompt, **kw):
                        llm_calls.append(prompt)
                        return "Hello back!"

                    with patch.object(b.runtime, "start"), patch.object(b.llm, "generate", side_effect=_mock_gen):
                        ok, _, _ = b._try_mcp_tool_call("Tell me a fun fact about oceans", None)
                    self.assertFalse(ok)
                    self.assertEqual(len(llm_calls), 0)
                finally:
                    b.shutdown()

    def test_instruct_failure_fetches_cloud_code_and_instruct_integrates_it(self):
        from core.agents.agent_executor import AgentExecutor
        from core.agents.aider_backend import AgentResult
        from core.agents.test_runner import TestResult
        from core.agents.todo import TodoItem, TodoKind, TodoList
        from core.reports import ReportManager

        class _DummyRuntime:
            def __init__(self) -> None:
                self.worker_active = False
                self.events: list[str] = []

            def is_using_worker_model(self) -> bool:
                return self.worker_active

            def switch_to_worker_instruct(self, slots: int = 3) -> bool:
                self.worker_active = True
                self.events.append(f"worker:{slots}")
                return True

            def restore_primary_model(self) -> bool:
                self.worker_active = False
                self.events.append("primary7b")
                return True

        class _InstructFirstFailThenIntegrateBackend:
            def __init__(self, rt: _DummyRuntime) -> None:
                self.rt = rt
                self.calls: list[dict] = []

            def run(self, task: str, cwd: str, timeout: int = 120, files=None, read_files=None) -> AgentResult:
                self.calls.append({"task": task, "worker_active": self.rt.worker_active, "files": list(files or [])})
                if "Cloud API Reference Code:" in task:
                    assert self.rt.worker_active, "Instruct worker must integrate the cloud API code"
                    Path(cwd, "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
                    return AgentResult(ok=True, agent="mock-instruct", task=task, output="integrated cloud code")
                return AgentResult(ok=False, agent="mock-instruct", task=task, output="", error="instruct parse failure")

        class _PassingTester:
            def run(self, command: str, cwd: str, timeout: int = 60) -> TestResult:
                src = (Path(cwd) / "calc.py").read_text(encoding="utf-8") if (Path(cwd) / "calc.py").exists() else ""
                if "return a + b" in src:
                    return TestResult(passed=True, command=command, output="OK", returncode=0)
                return TestResult(passed=False, command=command, output="AssertionError", returncode=1)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            rm = ReportManager(path=ws / "reports.jsonl")
            rt = _DummyRuntime()
            cloud_requests: list[dict] = []

            def _cloud_fetcher(item, files, failure, read_files):
                cloud_requests.append({"id": item.id, "files": files, "failure": failure})
                return ("### FILE: calc.py\n```python\ndef add(a, b):\n    return a + b\n```", "groq:gpt-oss")

            ex = AgentExecutor(
                workspace=ws,
                interactive=False,
                max_aider_retries=1,
                runtime=rt,
                aider=_InstructFirstFailThenIntegrateBackend(rt),
                tester=_PassingTester(),
                report_manager=rm,
                cloud_code_fetcher=_cloud_fetcher,
            )
            todo = TodoList(
                source_prompt="implement add in calc.py",
                items=[TodoItem(id=1, description="Write add(a, b) in calc.py", kind=TodoKind.CODE, files=["calc.py"])],
            )
            res = ex.run(todo)
            self.assertTrue(res.success, res.summary)
            self.assertIsNone(res.report_id)
            self.assertEqual(len(cloud_requests), 1)
            self.assertEqual(rm.list_reports(), [])
            stages = [a["stage"] for a in res.items[0].attempts]
            self.assertIn("cloud_api_code", stages)
            self.assertIn("instruct_integrate_cloud", stages)
            self.assertIn("test_after_instruct_integrate", stages)
            self.assertFalse(rt.worker_active)

    def test_persistent_failure_after_cloud_and_debug_stashes_report(self):
        from core.agents.agent_executor import AgentExecutor
        from core.agents.aider_backend import AgentResult
        from core.agents.test_runner import TestResult
        from core.agents.todo import TodoItem, TodoKind, TodoList
        from core.reports import ReportManager

        class _DummyRuntime:
            def __init__(self) -> None:
                self.worker_active = False

            def is_using_worker_model(self) -> bool:
                return self.worker_active

            def switch_to_worker_instruct(self, slots: int = 3) -> bool:
                self.worker_active = True
                return True

            def restore_primary_model(self) -> bool:
                self.worker_active = False
                return True

        class _AlwaysBrokenTester:
            def run(self, command: str, cwd: str, timeout: int = 60) -> TestResult:
                return TestResult(passed=False, command=command, output="FAILURES\nAssertionError: broken logic", returncode=1)

        class _AlwaysWriteBackend:
            def run(self, task: str, cwd: str, timeout: int = 120, files=None, read_files=None) -> AgentResult:
                Path(cwd, "buggy.py").write_text("def broken():\n    return 0\n", encoding="utf-8")
                return AgentResult(ok=True, agent="mock", task=task, output="wrote buggy.py")

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            rm = ReportManager(path=ws / "reports.jsonl")
            rt = _DummyRuntime()
            ex = AgentExecutor(
                workspace=ws,
                interactive=False,
                max_aider_retries=1,
                runtime=rt,
                aider=_AlwaysWriteBackend(),
                tester=_AlwaysBrokenTester(),
                report_manager=rm,
                cloud_code_fetcher=lambda **kw: ("### FILE: buggy.py\n```python\ndef broken():\n    return 0\n```", "groq:test"),
            )
            todo = TodoList(
                source_prompt="build buggy feature in buggy.py",
                items=[TodoItem(id=1, description="Write broken() in buggy.py", kind=TodoKind.CODE, files=["buggy.py"])],
            )
            res = ex.run(todo)
            self.assertFalse(res.success)
            self.assertIsNotNone(res.report_id)
            self.assertFalse(rt.worker_active)

            reports = rm.list_reports()
            self.assertEqual(len(reports), 1)
            rep = rm.get_report(res.report_id)
            self.assertIsNotNone(rep)
            self.assertTrue(rep["auto_captured"])
            self.assertEqual(rep["reason"], "error")
            self.assertIn("coding_execution", rep)
            failed = rep["coding_execution"]["failed_items"]
            self.assertEqual(len(failed), 1)
            stages = [a["stage"] for a in failed[0]["attempts"]]
            self.assertIn("cloud_api_code", stages)
            self.assertIn("instruct_integrate_cloud", stages)
            self.assertIn("instruct_debug_cloud", stages)

    def test_cloud_code_fetcher_uses_real_chain_resolver_and_chat_completion(self):
        from types import SimpleNamespace
        from core.agents.agent_executor import AgentExecutor
        from core.agents.direct_backend import DirectCodeBackend
        from core.agents.todo import TodoItem, TodoKind
        from core.providers import HealthChecker

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "mod.py").write_text("def greet():\n    return ''\n", encoding="utf-8")
            ex = AgentExecutor(workspace=ws, interactive=False)
            item = TodoItem(id=1, description="Fix greet() in mod.py", kind=TodoKind.CODE, files=["mod.py"])
            captured: list[dict] = []

            def _fake_chat(*, base_url, api_key, model_id, messages, timeout, max_tokens=None, temperature=0.1):
                captured.append({"base_url": base_url, "api_key": api_key, "model_id": model_id, "messages": messages})
                return "### FILE: mod.py\n```python\ndef greet():\n    return 'hi'\n```"

            with patch.dict(
                os.environ,
                {"GROQ_API_KEY": "test-groq-key", "BAXX_PRIVACY_LEVEL": "any_free"},
                clear=False,
            ), patch.object(
                HealthChecker, "check", return_value=SimpleNamespace(ok=True, error=None)
            ), patch.object(
                DirectCodeBackend, "_chat_completion", side_effect=_fake_chat
            ):
                code = ex._fetch_cloud_code_for_item(item, ["mod.py"], "AssertionError in mod.py")

            self.assertIsNotNone(code)
            self.assertIn("return 'hi'", code)
            self.assertGreaterEqual(len(captured), 1)
            self.assertEqual(captured[0]["api_key"], "test-groq-key")
            self.assertEqual(item.attempts[0]["stage"], "cloud_api_code")

    def test_complex_todo_unifies_onto_cloud_then_instruct_integration(self):
        from core.agents.agent_executor import AgentExecutor
        from core.agents.aider_backend import AgentResult
        from core.agents.test_runner import TestResult
        from core.agents.todo import TodoItem, TodoKind, TodoList

        class _DummyRuntime:
            def __init__(self) -> None:
                self.worker_active = False

            def is_using_worker_model(self) -> bool:
                return self.worker_active

            def switch_to_worker_instruct(self, slots: int = 3) -> bool:
                self.worker_active = True
                return True

            def restore_primary_model(self) -> bool:
                self.worker_active = False
                return True

        class _ScaffoldThenIntegrateBackend:
            def __init__(self, rt: _DummyRuntime) -> None:
                self.rt = rt

            def run(self, task: str, cwd: str, timeout: int = 120, files=None, read_files=None) -> AgentResult:
                if "PRODUCE STRUCTURAL DRAFT ONLY:" in task:
                    Path(cwd, "engine.py").write_text("def compute(x):\n    # TODO\n    return None\n", encoding="utf-8")
                    return AgentResult(ok=True, agent="mock-instruct", task=task, output="scaffold")
                if "Cloud API Reference Code:" in task:
                    assert self.rt.worker_active
                    Path(cwd, "engine.py").write_text("def compute(x):\n    return x * 2\n", encoding="utf-8")
                    return AgentResult(ok=True, agent="mock-instruct", task=task, output="integrated")
                return AgentResult(ok=False, agent="mock", task=task, error="unexpected")

        class _VerifyTester:
            def run(self, command: str, cwd: str, timeout: int = 60) -> TestResult:
                src = (Path(cwd) / "engine.py").read_text(encoding="utf-8")
                passed = "x * 2" in src
                return TestResult(passed=passed, command=command, output="OK" if passed else "FAIL", returncode=0 if passed else 1)

        with tempfile.TemporaryDirectory() as tmp:
            rt = _DummyRuntime()
            ex = AgentExecutor(
                workspace=tmp,
                interactive=False,
                runtime=rt,
                aider=_ScaffoldThenIntegrateBackend(rt),
                tester=_VerifyTester(),
                cloud_code_fetcher=lambda **kw: ("### FILE: engine.py\n```python\ndef compute(x):\n    return x * 2\n```", "groq:test"),
            )
            todo = TodoList(
                source_prompt="build compute engine",
                items=[TodoItem(id=1, description="Implement compute(x) in engine.py", kind=TodoKind.COMPLEX, files=["engine.py"])],
            )
            res = ex.run(todo)
            self.assertTrue(res.success, res.summary)
            self.assertFalse(rt.worker_active)
            stages = [a["stage"] for a in res.items[0].attempts]
            self.assertIn("local_scaffold", stages)
            self.assertIn("cloud_api_code", stages)
            self.assertIn("instruct_integrate_cloud", stages)
            self.assertIn("test_after_instruct_integrate", stages)

    def test_privacy_level_setup_api_cli_and_ui_coding_report_rendering(self):
        import io
        import json
        import urllib.request
        from contextlib import redirect_stdout
        from baxx import Baxx
        from core.setup_wizard import cloud_fallback_status, set_privacy_level
        from core.subsystem_commands import handle_subsystem_command
        from core.ui.server import start_ui_server

        html_text = (Path(__file__).resolve().parent / "ui" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("privacy-level-select", html_text)
        self.assertIn("coding_execution", html_text)
        self.assertIn("Coding Execution Failures", html_text)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_PRIVACY_LEVEL": "local_only",
                "GROQ_API_KEY": "test-groq-key",
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
            }
            with patch.dict(os.environ, env, clear=False):
                st0 = cloud_fallback_status()
                self.assertEqual(st0["privacy_level"], "local_only")
                self.assertFalse(st0["cloud_fallback_enabled"])
                self.assertIn("groq", st0["cloud_providers_configured"])

                with self.assertRaises(ValueError):
                    set_privacy_level("invalid_mode")

                b = Baxx()
                b.quiet_telemetry = True
                httpd, url = start_ui_server(baxx=b, port=0, background=True)
                app = httpd._baxx_ui_app
                try:
                    with urllib.request.urlopen(f"{url}/") as r:
                        import re as _re
                        csrf = _re.search(r'<meta name="baxx-csrf" content="([^"]+)">', r.read().decode("utf-8")).group(1)

                    req = urllib.request.Request(
                        f"{url}/api/setup/privacy",
                        data=json.dumps({"privacy_level": "any_free"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Baxx-CSRF": csrf},
                        method="POST",
                    )
                    with urllib.request.urlopen(req) as r:
                        res = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["privacy_level"], "any_free")
                    self.assertTrue(res["cloud_fallback_enabled"])

                    with urllib.request.urlopen(f"{url}/api/setup/status") as r:
                        st1 = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(st1["privacy_level"], "any_free")
                    self.assertTrue(st1["cloud_fallback_enabled"])

                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        handled = handle_subsystem_command(b, "/privacy no_training")
                    self.assertTrue(handled)
                    self.assertIn("no_training", buf.getvalue())
                    self.assertIn("ACTIVE", buf.getvalue())
                finally:
                    app._closed.set()
                    app.notify_change()
                    httpd.shutdown()
                    httpd.server_close()
                    b.shutdown()


if __name__ == "__main__":
    unittest.main()
