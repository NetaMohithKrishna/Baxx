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


if __name__ == "__main__":
    unittest.main()
