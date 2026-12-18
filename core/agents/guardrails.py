"""Safety, static-correctness, and rollback guardrails for autonomous code generation."""

from __future__ import annotations

import ast
import io
import re
from pathlib import Path

from core.integration.security import contains_secret_or_unsafe


_DANGEROUS_CALLS = {
    "eval": "dynamic eval() call",
    "exec": "dynamic exec() call",
    "__import__": "dynamic __import__() call",
}
_DANGEROUS_ATTR_CALLS = {
    ("os", "system"): "os.system() shell execution",
    ("os", "popen"): "os.popen() shell execution",
    ("pickle", "loads"): "unsafe pickle.loads() deserialization",
    ("pickle", "load"): "unsafe pickle.load() deserialization",
}
_SUBPROCESS_FUNCS = {"run", "Popen", "call", "check_call", "check_output"}


def _call_name(node: ast.Call) -> tuple[str | None, str | None]:
    func = node.func
    if isinstance(func, ast.Name):
        return None, func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return func.value.id, func.attr
    return None, None


def _is_true_const(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _pyflakes_undefined_names(code: str, filename: str) -> list[str]:
    """Run in-process pyflakes if installed and report undefined-name/syntax lines."""
    try:
        from pyflakes import api as pf_api
        from pyflakes import messages as pf_msg
        from pyflakes import reporter as pf_rep
    except ImportError:
        return []

    class _CollectingReporter(pf_rep.Reporter):
        def __init__(self) -> None:
            super().__init__(io.StringIO(), io.StringIO())
            self.fatal: list[str] = []

        def unexpectedError(self, fname: str, msg: str) -> None:
            self.fatal.append(f"{fname}: {msg}")

        def syntaxError(self, fname: str, msg: str, lineno: int, offset: int, text: str) -> None:
            self.fatal.append(f"{fname}:{lineno}: syntax error: {msg}")

        def flake(self, message) -> None:
            if isinstance(message, pf_msg.UndefinedName):
                self.fatal.append(str(message))

    rep = _CollectingReporter()
    pf_api.check(code, filename, reporter=rep)
    return rep.fatal


def validate_generated_python(
    code: str,
    *,
    task: str = "",
    filename: str = "<generated>",
    check_undefined: bool = True,
) -> tuple[bool, list[str]]:
    """Validate syntax, secrets, undefined names, and risky execution calls in Python code."""
    issues: list[str] = []
    if "\x00" in (code or ""):
        return False, [f"{filename}: null byte in generated code"]

    secret_bad, secret_reason = contains_secret_or_unsafe(code or "")
    if secret_bad:
        issues.append(f"{filename}: blocked secret/unsafe content ({secret_reason})")

    try:
        tree = ast.parse(code, filename=filename)
    except SyntaxError as exc:
        issues.append(f"{filename}:{exc.lineno or 1}: SyntaxError: {exc.msg}")
        return False, issues

    lower_task = (task or "").lower()
    allow_shell = bool(re.search(r"\b(shell|subprocess|command|bash|cli runner)\b", lower_task))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        mod, attr = _call_name(node)
        if mod is None and attr in _DANGEROUS_CALLS:
            issues.append(f"{filename}:{node.lineno}: blocked {_DANGEROUS_CALLS[attr]}")
        elif (mod, attr) in _DANGEROUS_ATTR_CALLS:
            if mod == "os" and allow_shell:
                continue
            issues.append(f"{filename}:{node.lineno}: blocked {_DANGEROUS_ATTR_CALLS[(mod, attr)]}")
        elif mod == "subprocess" and attr in _SUBPROCESS_FUNCS and not allow_shell:
            for kw in node.keywords:
                if kw.arg == "shell" and _is_true_const(kw.value):
                    issues.append(f"{filename}:{node.lineno}: blocked subprocess.{attr}(shell=True)")
        elif mod == "yaml" and attr == "load":
            has_safe_loader = any(
                kw.arg == "Loader"
                and isinstance(kw.value, ast.Attribute)
                and "Safe" in kw.value.attr
                for kw in node.keywords
            )
            if not has_safe_loader:
                issues.append(f"{filename}:{node.lineno}: unsafe yaml.load() (use yaml.safe_load)")
        elif mod == "shutil" and attr == "rmtree" and node.args:
            arg0 = node.args[0]
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                p = arg0.value.strip()
                if p in ("/", "/etc", "/usr", "/bin", "/root", "~") or p.startswith("/"):
                    issues.append(f"{filename}:{node.lineno}: blocked absolute shutil.rmtree({p!r})")

    for imp_node in ast.walk(tree):
        if isinstance(imp_node, ast.ImportFrom) and imp_node.module == "unittest.mock":
            for alias in imp_node.names:
                if alias.name == "StringIO":
                    issues.append(
                        f"{filename}:{imp_node.lineno}: invalid import 'StringIO' from unittest.mock (use 'from io import StringIO')"
                    )

    if check_undefined:
        issues.extend(_pyflakes_undefined_names(code, filename))

    return (len(issues) == 0), issues


class WorkspaceSnapshot:
    """Capture target file state before edits and support atomic rollback."""

    def __init__(self, workspace: Path, rel_paths: list[str]) -> None:
        self.workspace = Path(workspace).resolve()
        self._originals: dict[Path, bytes | None] = {}
        for rel in rel_paths:
            p = (self.workspace / rel).resolve()
            p.relative_to(self.workspace)
            self._originals[p] = p.read_bytes() if p.is_file() else None

    def rollback(self) -> None:
        for path, data in self._originals.items():
            if data is None:
                if path.exists():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
