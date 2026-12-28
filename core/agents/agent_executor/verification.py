"""Test execution, static Python checks, failure summarization, and escalation."""

from __future__ import annotations
from core.output import emit

import logging
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any

from ..todo import TodoItem, TodoKind, TodoList, TodoStatus
from .models import DEFAULT_TEST_COMMAND, _MAX_USER_RETRIES

logger = logging.getLogger(__name__)


class _VerificationMixin:
    def _run_tests_for_targets(self, target_files: list[str], kind: TodoKind):
        """Scope default pytest to matching target tests so unrelated broken fixtures don't fail new tasks."""
        if self.test_command != DEFAULT_TEST_COMMAND or not target_files:
            return self._run_tests()

        def _is_test_name(rel: str) -> bool:
            name = Path(rel).name
            return name.startswith("test_") or name.endswith("_test.py")

        matched_tests: list[str] = []
        excluded = getattr(self, "_excluded_plan_files", set())
        for f in target_files:
            if _is_test_name(f) and (self.workspace / f).is_file() and f not in matched_tests:
                matched_tests.append(f)
            elif f.endswith(".py") and not _is_test_name(f):
                cand_test = f"test_{Path(f).name}"
                if (self.workspace / cand_test).is_file() and cand_test not in matched_tests and cand_test.lower() not in excluded:
                    matched_tests.append(cand_test)
                mod_stem = Path(f).stem
                if mod_stem:
                    for tf in sorted(self.workspace.glob("test_*.py")):
                        if tf.name in matched_tests or tf.name.lower() in excluded:
                            continue
                        try:
                            txt = tf.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        if re.search(rf"\b{re.escape(mod_stem)}\b", txt):
                            matched_tests.append(tf.name)

        if matched_tests:
            from core.turn_telemetry import record_coding_phase
            existing_src = [
                f for f in target_files
                if f.endswith(".py") and not _is_test_name(f) and (self.workspace / f).is_file()
            ]
            if existing_src:
                t_stat = time.perf_counter()
                static_res = self._check_python_static(existing_src)
                record_coding_phase("static_check", (time.perf_counter() - t_stat) * 1000.0)
                if not static_res.passed:
                    return static_res
            quoted = " ".join(shlex.quote(t) for t in matched_tests)
            t_py = time.perf_counter()
            py_res = self.tester.run(
                command=f"{sys.executable} -m pytest --tb=short -v {quoted}",
                cwd=str(self.workspace),
                timeout=60,
            )
            record_coding_phase("pytest", (time.perf_counter() - t_py) * 1000.0)
            return py_res

        if kind == TodoKind.CODE:
            existing_py = [
                f for f in target_files
                if f.endswith(".py") and not _is_test_name(f) and (self.workspace / f).is_file()
            ]
            if existing_py:
                quoted_py = " ".join(shlex.quote(f) for f in existing_py)
                compile_res = self.tester.run(
                    command=f"{sys.executable} -m py_compile {quoted_py}",
                    cwd=str(self.workspace),
                    timeout=30,
                )
                if not compile_res.passed:
                    return compile_res
                return self._check_python_static(existing_py)
            from ..test_runner import TestResult
            return TestResult(passed=True, command="noop", output="Non-Python artifact created.", returncode=0)

        if getattr(self, "_excluded_plan_files", None):
            from ..test_runner import TestResult
            return TestResult(passed=False, command="pytest (scoped)", output="collected 0 items", returncode=5)

        return self._run_tests()

    @staticmethod
    def _summarize_test_failure(raw_output: str, limit: int = 2200) -> str:
        """Extract concise failure lines and exact file:line errors for repair prompts."""
        txt = (raw_output or "").strip()
        if not txt:
            return ""
        idx = txt.find("FAILURES")
        if idx == -1:
            idx = txt.find("ERRORS")
        body = txt[idx:] if idx != -1 else txt
        kept = [
            ln for ln in body.splitlines()
            if ln.strip() and not set(ln.strip()) <= {"_", "="}
        ]
        return "\n".join(kept)[:limit]

    def _summarize_python_signatures(self, src_files: list[str]) -> str:
        """Return compact top-level function/class signatures for test authoring."""
        import ast

        lines: list[str] = []
        for rel in src_files[:3]:
            p = self.workspace / rel
            if not p.is_file():
                continue
            try:
                src = p.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(src)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                continue
            sigs: list[str] = []
            for node in tree.body:
                if isinstance(node, ast.FunctionDef):
                    args = [a.arg for a in node.args.args]
                    sigs.append(f"def {node.name}({', '.join(args)})")
                elif isinstance(node, ast.ClassDef):
                    methods = [
                        f"{m.name}({', '.join(a.arg for a in m.args.args)})"
                        for m in node.body if isinstance(m, ast.FunctionDef)
                    ]
                    sigs.append(f"class {node.name}: {', '.join(methods[:6])}")
            if sigs:
                lines.append(f"{rel}: " + "; ".join(sigs))
        return "\n".join(lines)

    def _check_python_static(self, py_files: list[str], task: str = ""):
        """Validate AST safety guardrails, undefined names, and optional ruff check."""
        import shutil
        import subprocess
        from ..guardrails import validate_generated_python
        from ..test_runner import TestResult

        all_issues: list[str] = []
        existing_paths: list[str] = []
        for rel in py_files:
            fp = self.workspace / rel
            if not fp.is_file():
                continue
            existing_paths.append(rel)
            code = fp.read_text(encoding="utf-8", errors="replace")
            ok_g, issues = validate_generated_python(
                code,
                task=task,
                filename=rel,
                check_undefined=True,
            )
            if not ok_g:
                all_issues.extend(issues)

        venv_ruff = Path(sys.executable).with_name("ruff")
        ruff_bin = str(venv_ruff) if venv_ruff.is_file() else shutil.which("ruff")
        if ruff_bin and existing_paths and not all_issues:
            try:
                proc = subprocess.run(
                    [ruff_bin, "check", "--select=E9,F63,F7,F82", "--output-format=concise", *existing_paths],
                    cwd=str(self.workspace),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if proc.returncode != 0:
                    out = (proc.stdout or proc.stderr or "").strip()
                    if out:
                        all_issues.extend(out.splitlines()[:20])
            except (OSError, subprocess.SubprocessError):
                pass

        label = "guardrails+pyflakes+ruff" if ruff_bin else "guardrails+pyflakes"
        if all_issues:
            return TestResult(
                passed=False,
                command=label,
                output="\n".join(all_issues),
                returncode=1,
            )
        return TestResult(passed=True, command=label, output="Static checks OK.", returncode=0)

    def _run_tests(self):
        return self.tester.run(
            command=self.test_command,
            cwd=str(self.workspace),
            timeout=60,
        )

    @staticmethod
    def _is_pass(test, kind: TodoKind) -> bool:
        if test.timed_out:
            return False
        if test.passed:
            return True
        # pytest exit 5 = no tests collected
        if test.returncode == 5:
            return kind != TodoKind.TEST  # TEST items must find tests
        lower = (test.output or "").lower()
        if "no tests ran" in lower or "collected 0 items" in lower:
            return kind != TodoKind.TEST
        return False

    def _escalate(self, item: TodoItem, user_retries: int) -> None:
        if not self.interactive:
            item.needs_user(item.error or "failed")
            return

        emit(f"\n[!] Task {item.id} failed: {item.description}")
        emit(f"    {item.error or '(no error message)'}")
        emit()
        emit("  [r] Retry")
        emit("  [s] Skip this item")
        emit("  [a] Abort plan")
        emit("  [q] Quit")

        try:
            choice = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            item.needs_user(item.error or "interrupted")
            return

        if choice == "r":
            self._execute_coding(item, user_retries + 1)
        elif choice == "s":
            item.status = TodoStatus.SKIPPED
        elif choice == "a":
            item.needs_user("aborted")
        elif choice == "q":
            item.needs_user("user quit")
        else:
            item.needs_user(item.error or "unhandled")

    def _confirm_continue(self, item: TodoItem) -> bool:
        if not self.interactive:
            return False
        try:
            choice = input(
                f"\nTask {item.id} needs input. "
                f"Continue? [c]ontinue / [s]top: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return choice in ("c", "continue", "y", "yes")

    def _skip_remaining(self, todo_list: TodoList) -> None:
        for item in todo_list.items:
            if item.status == TodoStatus.PENDING:
                item.status = TodoStatus.SKIPPED
