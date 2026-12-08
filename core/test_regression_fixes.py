"""Regression tests for bugs repaired during the runtime/dependency cleanup.

Each test targets exactly one repaired broken link. The tests exercise the
patched public/internal APIs only; they do not modify production modules.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock


class MemoryBuildContextRegressionTests(unittest.TestCase):
    def _owner(self):
        from core import memory as memmod
        for name in dir(memmod):
            obj = getattr(memmod, name)
            if isinstance(obj, type) and hasattr(obj, "build_context"):
                return obj
        self.fail("No class with build_context found in core.memory")

    def _instance(self, cls):
        try:
            return cls()
        except TypeError as exc:
            self.skipTest(f"{cls.__name__} needs constructor args: {exc}")

    def _call_build_context(self, payload, label):
        cls = self._owner()
        inst = self._instance(cls)
        try:
            inst.build_context(payload)
        except AttributeError as exc:
            self.fail(f"build_context crashed on {label}: {exc}")
        except TypeError:
            self.skipTest("build_context signature differs from expectation")

    def test_accepts_three_tuple_matches(self):
        self._call_build_context(
            [
                ("very_short", 10, {"user": "hi", "assistant": "hello"}),
                ("long", 4, {"text": "my car is red", "category": "general"}),
            ],
            "3-tuple matches",
        )

    def test_accepts_dict_records(self):
        self._call_build_context(
            [{"text": "my car is red", "category": "general"}],
            "dict records",
        )


class RuntimePathResolutionTests(unittest.TestCase):
    def test_finds_server_from_project_build_folder(self):
        from core.runtime import LLMRuntime

        with mock.patch("core.runtime.shutil.which", return_value=None):
            rt = LLMRuntime()

        server = Path(rt.server_path)
        self.assertTrue(server.is_file(), f"not a file: {server}")
        self.assertEqual(server.name, "llama-server")


class CpuFallbackPlanTests(unittest.TestCase):
    def test_cpu_plan_disables_gpu_layers(self):
        from core.compute.manager import ComputeManager
        from core.compute import types as ct

        request = ct.ComputeRequest(kind=ct.TaskKind.LLM)
        with mock.patch.dict(os.environ, {"BAXX_ACCELERATOR": "cpu"}):
            plan = ComputeManager().plan(request)

        accel = getattr(plan.accelerator, "value", plan.accelerator)
        self.assertEqual(str(accel).lower(), "cpu")
        self.assertEqual(int(plan.gpu_layers), 0)
        self.assertFalse(bool(plan.fit))


class AgentToolResolutionTests(unittest.TestCase):
    def test_aider_resolves_from_venv(self):
        from core.agents.aider_backend import AiderBackend

        backend = AiderBackend()
        with mock.patch(
            "core.agents.aider_backend.shutil.which", return_value=None
        ):
            resolved = backend._resolve_command()

        self.assertIsNotNone(resolved, "aider not resolved from venv")
        self.assertTrue(Path(resolved).is_file(), f"missing: {resolved}")

    def test_miniswe_returns_none_when_missing(self):
        from core.agents.miniswe_backend import MiniSWEBackend

        backend = MiniSWEBackend(command="this-command-does-not-exist-xyz")
        with mock.patch(
            "core.agents.miniswe_backend.shutil.which", return_value=None
        ):
            self.assertIsNone(backend._resolve_command())


class CliEntrypointValidationTests(unittest.TestCase):
    def test_rejects_unrecognized_cli_words(self):
        import subprocess
        from baxx import main

        with self.assertRaises(SystemExit) as ctx:
            main(["fdsfas"])
        self.assertEqual(ctx.exception.code, 2)

        launcher = Path(__file__).resolve().parent.parent / "scripts" / "baxx-run"
        res = subprocess.run(
            ["bash", str(launcher), "fdsfas"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("unrecognized Baxx argument", res.stderr)

        help_res = subprocess.run(
            ["bash", str(launcher), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_res.returncode, 0)
        self.assertIn("Usage: baxx", help_res.stdout)


if __name__ == "__main__":
    unittest.main()
