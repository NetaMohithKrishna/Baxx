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

        static_dir = Path(__file__).resolve().parent.parent / "core" / "ui" / "static"
        html_text = (static_dir / "index.html").read_text(encoding="utf-8") + "\n" + (static_dir / "app.js").read_text(encoding="utf-8")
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

    def test_remote_ui_mode_auth_same_origin_csrf_and_ui_remote_command(self):
        import http.client
        import io
        import json
        import re as _re
        from contextlib import redirect_stdout
        from baxx import Baxx
        from core.subsystem_commands import handle_subsystem_command
        from core.ui.server import start_ui_server

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
            }
            with patch.dict(os.environ, env, clear=False):
                b = Baxx()
                b.quiet_telemetry = True

                # 1. Default local mode MUST still reject tunnel Host headers
                srv_local, url_local = start_ui_server(baxx=b, port=0, background=True)
                app_local = srv_local._baxx_ui_app
                try:
                    p_loc = int(url_local.rsplit(":", 1)[1])
                    conn = http.client.HTTPConnection("127.0.0.1", p_loc, timeout=5)
                    conn.request("GET", "/", headers={"Host": "evil.trycloudflare.com"})
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 403)
                    conn.close()
                finally:
                    app_local._closed.set()
                    app_local.notify_change()
                    srv_local.shutdown()
                    srv_local.server_close()

                # 2. Remote mode MUST gate access behind remote_token + session cookie + Same-Origin + CSRF
                srv, url = start_ui_server(
                    baxx=b,
                    port=0,
                    background=True,
                    remote_mode=True,
                    remote_token="secret-college-pass-99",
                )
                app = srv._baxx_ui_app
                port = int(url.rsplit(":", 1)[1])
                tunnel_host = "demo-baxx.trycloudflare.com"
                tunnel_origin = f"https://{tunnel_host}"
                try:
                    # Unauthenticated GET / shows unlock page, NOT workbench HTML/CSRF
                    c1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c1.request("GET", "/", headers={"Host": tunnel_host, "X-Forwarded-Proto": "https"})
                    r1 = c1.getresponse()
                    body1 = r1.read().decode("utf-8")
                    self.assertEqual(r1.status, 200)
                    self.assertIn("Baxx Remote Access", body1)
                    self.assertNotIn(app.csrf_token, body1)
                    c1.close()

                    # Unauthenticated GET /api/tools returns 401
                    c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c2.request("GET", "/api/tools", headers={"Host": tunnel_host})
                    r2 = c2.getresponse()
                    r2.read()
                    self.assertEqual(r2.status, 401)
                    c2.close()

                    # Cross-origin login attempt from attacker origin is blocked 403
                    c3 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c3.request(
                        "POST",
                        "/api/remote/login",
                        body=json.dumps({"token": "secret-college-pass-99"}),
                        headers={"Host": tunnel_host, "Origin": "https://attacker.example", "Content-Type": "application/json"},
                    )
                    r3 = c3.getresponse()
                    r3.read()
                    self.assertEqual(r3.status, 403)
                    c3.close()

                    # Wrong token fails 403 with no cookie
                    c4 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c4.request(
                        "POST",
                        "/api/remote/login",
                        body=json.dumps({"token": "wrong-pass"}),
                        headers={"Host": tunnel_host, "Origin": tunnel_origin, "Content-Type": "application/json"},
                    )
                    r4 = c4.getresponse()
                    r4.read()
                    self.assertEqual(r4.status, 403)
                    self.assertIsNone(r4.getheader("Set-Cookie"))
                    c4.close()

                    # Magic query ?token=... mints HttpOnly Secure session cookie and redirects to /
                    c5 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c5.request(
                        "GET",
                        "/?token=secret-college-pass-99",
                        headers={"Host": tunnel_host, "X-Forwarded-Proto": "https"},
                    )
                    r5 = c5.getresponse()
                    r5.read()
                    self.assertEqual(r5.status, 302)
                    set_cookie = r5.getheader("Set-Cookie") or ""
                    self.assertIn("baxx_remote_session=", set_cookie)
                    self.assertIn("HttpOnly", set_cookie)
                    self.assertIn("Secure", set_cookie)
                    cookie_pair = set_cookie.split(";", 1)[0]
                    c5.close()

                    # Authenticated GET / with session cookie serves workbench + CSRF token
                    c6 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c6.request("GET", "/", headers={"Host": tunnel_host, "Cookie": cookie_pair})
                    r6 = c6.getresponse()
                    html = r6.read().decode("utf-8")
                    self.assertEqual(r6.status, 200)
                    csrf = _re.search(r'<meta name="baxx-csrf" content="([^"]+)">', html).group(1)
                    c6.close()

                    # Authenticated POST /api/setup/privacy succeeds ONLY with Cookie + Same-Origin + CSRF
                    c7 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c7.request(
                        "POST",
                        "/api/setup/privacy",
                        body=json.dumps({"privacy_level": "any_free"}),
                        headers={
                            "Host": tunnel_host,
                            "Origin": tunnel_origin,
                            "Cookie": cookie_pair,
                            "X-Baxx-CSRF": csrf,
                            "Content-Type": "application/json",
                        },
                    )
                    r7 = c7.getresponse()
                    d7 = json.loads(r7.read().decode("utf-8"))
                    self.assertEqual(r7.status, 200)
                    self.assertEqual(d7["privacy_level"], "any_free")
                    c7.close()
                finally:
                    app._closed.set()
                    app.notify_change()
                    srv.shutdown()
                    srv.server_close()

                # 3. `/ui remote` + `/ui stop` CLI integration with mocked tunnel process
                class _DummyProc:
                    def __init__(self):
                        self.terminated = False

                    def terminate(self):
                        self.terminated = True

                    def wait(self, timeout=None):
                        return 0

                dummy_proc = _DummyProc()
                buf = io.StringIO()
                with patch("core.ui.server.start_quick_tunnel", return_value=(dummy_proc, "https://xyz-demo.trycloudflare.com", None)), \
                     redirect_stdout(buf):
                    self.assertTrue(handle_subsystem_command(b, "/ui remote"))
                    self.assertIn("https://xyz-demo.trycloudflare.com/?token=", buf.getvalue())
                    self.assertTrue(handle_subsystem_command(b, "/ui stop"))
                self.assertTrue(dummy_proc.terminated)
                from core.ui.server import _TRYCLOUDFLARE_RE
                self.assertIsNone(_TRYCLOUDFLARE_RE.search("Post https://api.trycloudflare.com/tunnel"))
                self.assertIsNotNone(_TRYCLOUDFLARE_RE.search("https://xyz-demo-abc.trycloudflare.com"))
                b.shutdown()

    def test_remote_multi_session_standby_tool_reuse_and_ram_wait(self):
        import http.client
        import json
        import re as _re
        import threading
        import time as _time
        from baxx import Baxx
        from core.ui.server import start_ui_server

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
                "BAXX_MIN_FREE_RAM_MB": "128",
            }
            with patch.dict(os.environ, env, clear=False):
                ram_state = {"mb": 40}  # start with low free RAM
                b = Baxx()
                b.quiet_telemetry = True

                # Ensure a lazy (integrated, not yet active) tool exists without double-opening
                if not b.integration_manager.is_integrated("obsidian"):
                    b.integration_manager.discover("obsidian", description="Obsidian vault")
                    b.integration_manager.proposal("obsidian")
                    b.integration_manager.approve("obsidian", capabilities=["obsidian_read"])
                    b.integration_manager.registry.mark_integrated("obsidian")
                    b.capability_registry.register(capability="obsidian_read", tool_name="obsidian", resource_name="obsidian")
                if b.activation_manager.is_active("obsidian"):
                    b.activation_manager.deactivate_tool("obsidian")

                srv, url = start_ui_server(
                    baxx=b,
                    port=0,
                    background=True,
                    remote_mode=True,
                    remote_token="multi-pass-123",
                    ram_probe=lambda: ram_state["mb"],
                )
                app = srv._baxx_ui_app
                port = int(url.rsplit(":", 1)[1])
                host = "standby-test.trycloudflare.com"
                origin = f"https://{host}"
                try:
                    # 1. Remote mode has no idle timeout (`idle_timeout=0.0` default)
                    self.assertFalse(app._closed.is_set())

                    def _open_device_session(ua: str) -> tuple[str, str]:
                        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        c.request("GET", "/?token=multi-pass-123", headers={"Host": host, "User-Agent": ua, "X-Forwarded-Proto": "https"})
                        r = c.getresponse()
                        r.read()
                        self.assertEqual(r.status, 302)
                        ck = (r.getheader("Set-Cookie") or "").split(";", 1)[0]
                        c.close()

                        c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        c2.request("GET", "/", headers={"Host": host, "Cookie": ck})
                        r2 = c2.getresponse()
                        html = r2.read().decode("utf-8")
                        c2.close()
                        csrf = _re.search(r'<meta name="baxx-csrf" content="([^"]+)">', html).group(1)
                        return ck, csrf

                    # 2. Multiple devices get independent sessions sharing one Baxx instance
                    ck1, csrf = _open_device_session("MobileDeviceA")
                    ck2, _ = _open_device_session("MobileDeviceB")
                    self.assertNotEqual(ck1, ck2)
                    self.assertEqual(len(app.remote_sessions), 2)

                    # 3. Mobile disconnect puts ONLY that device into standby (other stays active; 0 active => standby)
                    d1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    d1.request("POST", "/api/remote/disconnect", body="{}", headers={"Host": host, "Origin": origin, "Cookie": ck1, "X-Baxx-CSRF": csrf, "Content-Type": "application/json"})
                    r_d1 = json.loads(d1.getresponse().read().decode("utf-8"))
                    d1.close()
                    self.assertTrue(r_d1["disconnected"])
                    self.assertFalse(r_d1["standby"])
                    self.assertEqual(len(app.remote_sessions), 1)

                    # Device 2 calling /api/ui/shutdown remotely enters standby instead of killing laptop server!
                    d2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    d2.request("POST", "/api/ui/shutdown", body="{}", headers={"Host": host, "Origin": origin, "Cookie": ck2, "X-Baxx-CSRF": csrf, "Content-Type": "application/json"})
                    r_d2 = json.loads(d2.getresponse().read().decode("utf-8"))
                    d2.close()
                    self.assertTrue(r_d2["standby"])
                    self.assertFalse(app._closed.is_set())
                    self.assertEqual(len(app.remote_sessions), 0)

                    # Mobile user clicks the link again from standby -> immediately works!
                    ck3, _ = _open_device_session("MobileDeviceA-Reconnect")
                    self.assertEqual(len(app.remote_sessions), 1)

                    # 4. RAM low => waits until free RAM is available, opens lazy tool ONCE, second caller reuses it!
                    orig_activate = b.activation_manager.activate_tool
                    activate_calls = []

                    def _counting_activate(*a, **kw):
                        activate_calls.append(a[0] if a else "")
                        return orig_activate(*a, **kw)

                    events_seen = []

                    def _free_ram_soon():
                        _time.sleep(0.35)
                        ram_state["mb"] = 1024

                    threading.Thread(target=_free_ram_soon, daemon=True).start()
                    with patch.object(b.activation_manager, "activate_tool", side_effect=_counting_activate):
                        out1 = app.ensure_tool_usable(
                            "obsidian",
                            ["obsidian_read"],
                            wait_timeout=5.0,
                            emit=lambda ev, obj: events_seen.append((ev, obj)),
                        )
                        out2 = app.ensure_tool_usable("obsidian", ["obsidian_read"], wait_timeout=5.0)
                    self.assertTrue(out1["ok"], out1)
                    self.assertFalse(out1["reused"])
                    self.assertTrue(any(obj.get("phase") == "waiting_ram" for _, obj in events_seen))
                    self.assertTrue(out2["ok"])
                    self.assertTrue(out2["reused"])
                    self.assertEqual(len(activate_calls), 1)

                    # 5. Concurrent chat/tool busy lock => second mobile device waits cleanly until free
                    chat_events = []
                    assert app._chat_lock.acquire(blocking=False)

                    def _release_lock_soon():
                        _time.sleep(0.35)
                        app._chat_lock.release()

                    threading.Thread(target=_release_lock_soon, daemon=True).start()
                    got_slot = app.acquire_chat_slot(emit=lambda ev, obj: chat_events.append((ev, obj)), wait_timeout=5.0)
                    self.assertTrue(got_slot)
                    self.assertTrue(any(obj.get("phase") == "waiting" for _, obj in chat_events))
                    app._chat_lock.release()

                    # 6. Laptop-side shutdown cuts off server & revokes all remote sessions
                    loc = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    loc.request("POST", "/api/ui/shutdown", body="{}", headers={"Host": f"127.0.0.1:{port}", "X-Baxx-CSRF": csrf, "Content-Type": "application/json"})
                    loc_res = json.loads(loc.getresponse().read().decode("utf-8"))
                    loc.close()
                    self.assertFalse(loc_res["standby"])
                    self.assertTrue(app._closed.wait(timeout=2.0))
                    self.assertEqual(len(app.remote_sessions), 0)
                finally:
                    app._closed.set()
                    app.notify_change()
                    try:
                        srv.shutdown()
                        srv.server_close()
                    except Exception:
                        pass
                    b.shutdown()

    def test_self_correction_loop_extracts_lessons_and_injects_before_planning_and_coding(self):
        import json
        import stat
        from types import SimpleNamespace
        from core.agents.agent_executor import AgentExecutor
        from core.agents.aider_backend import AgentResult
        from core.agents.lessons import CodingLessonsStore
        from core.agents.test_runner import TestResult
        from core.agents.todo import TodoItem, TodoKind, TodoList
        from core.reports import ReportManager

        class _CaptureBackend:
            def __init__(self, fail_first: bool = False) -> None:
                self.prompts: list[str] = []
                self.fail_first = fail_first

            def run(self, task: str, cwd: str, timeout: int = 120, files=None, read_files=None) -> AgentResult:
                self.prompts.append(task)
                if self.fail_first and "Cloud API Reference Code:" not in task:
                    return AgentResult(ok=False, agent="mock", task=task, output="", error="NameError: name 'score_val' is not defined")
                Path(cwd, "game.py").write_text("def score():\n    return 1\n", encoding="utf-8")
                return AgentResult(ok=True, agent="mock", task=task, output="wrote game.py")

        class _BrokenPygameTester:
            def run(self, command: str, cwd: str, timeout: int = 60) -> TestResult:
                return TestResult(
                    passed=False,
                    command=command,
                    output="FAILURES\nModuleNotFoundError: No module named 'pygame'\nTOKEN sk-secret1234567890abcd",
                    returncode=1,
                )

        class _OkTester:
            def run(self, command: str, cwd: str, timeout: int = 60) -> TestResult:
                return TestResult(passed=True, command=command, output="1 passed", returncode=0)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            rm = ReportManager(path=ws / "reports.jsonl")

            # Run 1: fails -> stashes report -> auto-extracts distilled lesson (with secret redaction & 0600 perms)
            ex_fail = AgentExecutor(
                workspace=ws,
                interactive=False,
                max_aider_retries=0,
                aider=_CaptureBackend(),
                tester=_BrokenPygameTester(),
                report_manager=rm,
            )
            todo1 = TodoList(
                source_prompt="build snake game in game.py",
                items=[TodoItem(id=1, description="Build snake game in game.py", kind=TodoKind.CODE, files=["game.py"])],
            )
            res1 = ex_fail.run(todo1)
            self.assertFalse(res1.success)
            self.assertIsNotNone(res1.report_id)

            lessons_path = ws / "coding_lessons.jsonl"
            self.assertTrue(lessons_path.is_file())
            mode = stat.S_IMODE(lessons_path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            raw_txt = lessons_path.read_text(encoding="utf-8")
            self.assertNotIn("sk-secret1234567890abcd", raw_txt)
            self.assertIn("pygame", raw_txt)

            # Run 2: BEFORE planning & BEFORE coding, TaskDecomposer & AgentExecutor see the past lesson!
            decomposer_prompts: list[str] = []
            dec = TaskDecomposer(report_manager=rm)
            fake_plan = json.dumps({"items": [{"description": "Write game.py without external packages", "kind": "code", "files": ["game.py"]}]})
            with patch.object(dec, "_get_llm", return_value=SimpleNamespace(generate=lambda p, **kw: decomposer_prompts.append(p) or fake_plan)):
                plan = dec.decompose("Create another arcade game in game.py")
            self.assertEqual(len(plan.items), 1)
            self.assertGreaterEqual(len(decomposer_prompts), 1)
            self.assertIn("Lessons from past coding failures", decomposer_prompts[0])
            self.assertIn("pygame", decomposer_prompts[0])

            backend2 = _CaptureBackend(fail_first=True)
            ex_next = AgentExecutor(
                workspace=ws,
                interactive=False,
                max_aider_retries=1,
                aider=backend2,
                tester=_OkTester(),
                report_manager=rm,
                cloud_code_fetcher=lambda **kw: ("### FILE: game.py\n```python\ndef score():\n    return 1\n```", "groq:test"),
            )
            res2 = ex_next.run(plan)
            self.assertTrue(res2.success, res2.summary)
            # Initial instruct prompt MUST include the distilled lesson before writing code!
            self.assertGreaterEqual(len(backend2.prompts), 1)
            self.assertIn("Lessons from past coding failures", backend2.prompts[0])
            self.assertIn("pygame", backend2.prompts[0])

            # Recovery from NameError also stored as a new lesson cleanly
            store = CodingLessonsStore(report_manager=rm)
            all_lessons = store.list_lessons(limit=10)
            self.assertTrue(any(l.get("error_type") == "NameError" and "score_val" in l.get("lesson", "") for l in all_lessons))

    def test_audit_fixes_zero_llm_routes_null_strip_and_stdio_close(self):
        import io
        from types import SimpleNamespace
        from core.intent_engine import IntentEngine
        from core.mcp.client import MCPServerConfig, MCPStdioClient
        from core.router import Router
        from tools.calculator import calculate

        router = Router()
        route_empty, _ = router.route("\x00")
        self.assertEqual(route_empty, "empty")

        route_sqrt, data_sqrt = router.route("what is the square root of 81")
        self.assertEqual(route_sqrt, "calculator")
        self.assertEqual(calculate(data_sqrt["expression"]), 9.0)

        route_day, _ = router.route("what is today's day and time")
        self.assertEqual(route_day, "date")

        ie = IntentEngine()
        self.assertEqual(ie.classify("I'm bored").intent, "general_chat")
        self.assertEqual(ie.classify("I'm just passing time").intent, "general_chat")

        # Verify MCPStdioClient.close() closes stdin, stdout, and stderr without leaking FDs
        in_s, out_s, err_s = io.StringIO(), io.StringIO(), io.StringIO()
        client = MCPStdioClient(MCPServerConfig(name="dummy", command=["true"]))
        client._proc = SimpleNamespace(
            stdin=in_s,
            stdout=out_s,
            stderr=err_s,
            poll=lambda: 0,
            terminate=lambda: None,
            wait=lambda timeout=None: 0,
            kill=lambda: None,
        )
        client.close()
        self.assertTrue(in_s.closed)
        self.assertTrue(out_s.closed)
        self.assertTrue(err_s.closed)

    def test_agy_style_cli_flags_print_json_subcommands_and_validation(self):
        import io
        import json
        import subprocess
        from contextlib import redirect_stdout
        from baxx import Baxx, main

        launcher = Path(__file__).resolve().parent.parent / "scripts" / "baxx-run"

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = {
                "BAXX_ACCOUNTS_FILE": str(ws / "accounts.json"),
                "BAXX_ACCOUNTS_ROOT": str(ws / "accounts"),
                "BAXX_ACCOUNTS_ISOLATE_PRIMARY": "1",
            }
            with patch.dict(os.environ, env, clear=False):
                # 1. -p / --print text mode (clean single reply, no noisy banners)
                out_text = io.StringIO()
                with redirect_stdout(out_text):
                    main(["-p", "25 * 4"])
                self.assertEqual(out_text.getvalue().strip(), "100")

                # 2. -p --output-format json mode
                out_json = io.StringIO()
                with redirect_stdout(out_json):
                    main(["-p", "10 + 5", "--output-format", "json"])
                parsed = json.loads(out_json.getvalue())
                self.assertTrue(parsed["ok"])
                self.assertEqual(parsed["route"], "calculation")
                self.assertEqual(parsed["reply"], "15")

                # 3. -p --output-format stream-json NDJSON mode
                out_stream = io.StringIO()
                with redirect_stdout(out_stream):
                    main(["-p", "what is the square root of 81", "--output-format", "stream-json"])
                nd_lines = [json.loads(ln) for ln in out_stream.getvalue().strip().splitlines()]
                self.assertEqual(nd_lines[0]["type"], "init")
                self.assertEqual(nd_lines[-1]["type"], "result")
                self.assertIn("9", str(nd_lines[-1]["reply"]))

                # 4. Subcommands: models, agents, conversations, usage, install (temp dir)
                sub_buf = io.StringIO()
                with redirect_stdout(sub_buf):
                    main(["models"])
                    main(["agents"])
                    main(["conversations", "list"])
                    main(["usage", "list"])
                    main(["install", str(ws / "bin")])
                sub_txt = sub_buf.getvalue()
                self.assertIn("BAXX MODELS & ENGINE", sub_txt)
                self.assertIn("BAXX CODING AGENTS", sub_txt)
                self.assertIn("Recent Chats", sub_txt)
                self.assertTrue((ws / "bin" / "baxx").is_symlink())

                # 5. -c / -i / --remote-control forwarded cleanly to Baxx.start
                with patch.object(Baxx, "start") as mock_start:
                    main(["-c", "-i", "2 + 2", "--remote-control"])
                mock_start.assert_called_once()
                kw = mock_start.call_args.kwargs
                self.assertEqual(kw["startup_mode"], "continue")
                self.assertEqual(kw["initial_prompt"], "2 + 2")
                self.assertTrue(kw["remote_control"])

                # 6. Unknown flag or bare gibberish word exits 2
                with self.assertRaises(SystemExit) as ctx1:
                    main(["--unknown-flag-xyz"])
                self.assertEqual(ctx1.exception.code, 2)
                with self.assertRaises(SystemExit) as ctx2:
                    main(["fdsfas"])
                self.assertEqual(ctx2.exception.code, 2)

        # 7. bash launcher validates help and rejects unknown words cleanly
        res_bad = subprocess.run(["bash", str(launcher), "fdsfas"], capture_output=True, text=True)
        self.assertEqual(res_bad.returncode, 2)
        self.assertIn("unrecognized Baxx argument", res_bad.stderr)
        res_help = subprocess.run(["bash", str(launcher), "--help"], capture_output=True, text=True)
        self.assertEqual(res_help.returncode, 0)
        self.assertIn("--output-format", res_help.stdout)


if __name__ == "__main__":
    unittest.main()
