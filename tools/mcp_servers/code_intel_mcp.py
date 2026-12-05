"""Read-only code knowledge & Git inspection MCP server confined to project root."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from ._rpc import StdioMCPServer
except ImportError:  # pragma: no cover - direct script launch inside sandbox
    from _rpc import StdioMCPServer

_SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    "data",
    "installed_tools",
}
_SECRET_NAME_PREFIXES = (".env",)
_SECRET_EXACT_NAMES = {"permissions.json", "id_rsa", "id_ed25519"}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".db", ".sqlite", ".sqlite3")
_MAX_FILE_BYTES = 512 * 1024
_JS_FUNC_RE = re.compile(r"^\s*(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(([^)]*)\)")


def get_code_root() -> Path:
    env_dir = os.environ.get("BAXX_CODE_ROOT", "").strip()
    root = Path(env_dir) if env_dir else Path(__file__).resolve().parents[2]
    return root.resolve()


def _is_skipped_dir(name: str) -> bool:
    return name in _SKIP_DIRS or name.startswith(".venv") or name.startswith("venv")


def _is_secret_file(path: Path) -> bool:
    low = path.name.lower()
    if low in _SECRET_EXACT_NAMES:
        return True
    if any(low.startswith(p) for p in _SECRET_NAME_PREFIXES):
        return True
    if any(low.endswith(s) for s in _SECRET_SUFFIXES):
        return True
    return False


def _resolve_rel(rel: str = "", *, must_exist: bool = True) -> Path:
    root = get_code_root()
    clean = (rel or ".").strip()
    if clean.startswith("/") or clean == "..":
        raise ValueError("Path must be relative to project root.")
    candidate = (root / clean).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("Path escapes confined project root.")
    if _is_secret_file(candidate):
        raise ValueError(f"Access to sensitive file '{candidate.name}' is blocked.")
    for part in candidate.relative_to(root).parts[:-1]:
        if _is_skipped_dir(part):
            raise ValueError(f"Access to excluded directory '{part}' is blocked.")
    if candidate.is_dir() and candidate != root and _is_skipped_dir(candidate.name):
        raise ValueError(f"Access to excluded directory '{candidate.name}' is blocked.")
    if must_exist and not candidate.exists():
        raise ValueError(f"Path not found: {clean!r}")
    return candidate


def _iter_source_files(base: Path, *, max_depth: int = 5) -> list[Path]:
    root = get_code_root()
    out: list[Path] = []
    for cur_dir, dirs, files in os.walk(base):
        cur = Path(cur_dir)
        rel_parts = cur.relative_to(root).parts
        if len(rel_parts) >= max_depth:
            dirs[:] = []
        else:
            dirs[:] = sorted(d for d in dirs if not _is_skipped_dir(d))
        for fname in sorted(files):
            fp = cur / fname
            if fp.is_symlink() or _is_secret_file(fp):
                continue
            out.append(fp)
    return out


def tool_repo_map(args: dict[str, Any]) -> dict[str, Any]:
    root = get_code_root()
    subdir = str(args.get("subdir") or ".")
    base = _resolve_rel(subdir)
    max_depth = min(max(int(args.get("max_depth", 4)), 1), 8)
    max_files = min(max(int(args.get("max_files", 150)), 1), 300)

    if base.is_file():
        files = [str(base.relative_to(root))]
    else:
        all_files = _iter_source_files(base, max_depth=max_depth)
        files = [str(f.relative_to(root)) for f in all_files[:max_files]]
        truncated = len(all_files) > max_files
        return {"root": root.name, "subdir": subdir, "files": files, "count": len(files), "truncated": truncated}
    return {"root": root.name, "subdir": subdir, "files": files, "count": len(files), "truncated": False}


def tool_search_code(args: dict[str, Any]) -> dict[str, Any]:
    pattern = str(args.get("pattern") or "").strip()
    if not pattern:
        raise ValueError("'pattern' cannot be empty.")
    regex_mode = bool(args.get("regex", False))
    compiled = re.compile(pattern, re.IGNORECASE) if regex_mode else None
    subdir = str(args.get("subdir") or ".")
    base = _resolve_rel(subdir)
    max_matches = min(max(int(args.get("max_matches", 40)), 1), 100)
    root = get_code_root()

    matches: list[dict[str, Any]] = []
    candidates = [base] if base.is_file() else _iter_source_files(base, max_depth=6)
    for fp in candidates:
        if len(matches) >= max_matches:
            break
        try:
            if fp.stat().st_size > _MAX_FILE_BYTES:
                continue
            text = fp.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel_path = str(fp.relative_to(root))
        for lineno, line in enumerate(text.splitlines(), 1):
            hit = bool(compiled.search(line)) if compiled else (pattern.lower() in line.lower())
            if hit:
                matches.append({"file": rel_path, "line": lineno, "preview": line.strip()[:180]})
                if len(matches) >= max_matches:
                    break
    return {"pattern": pattern, "matches": matches, "count": len(matches)}


def _first_doc_line(node: ast.AST) -> str:
    doc = ast.get_docstring(node) or ""
    lines = doc.splitlines()
    return lines[0][:140] if lines else ""


def _extract_python_symbols(source: str) -> list[dict[str, Any]]:
    tree = ast.parse(source)
    symbols: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append({
                "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                "name": node.name,
                "line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno),
                "args": [a.arg for a in node.args.args],
                "doc": _first_doc_line(node),
            })
        elif isinstance(node, ast.ClassDef):
            methods = [
                {
                    "name": item.name,
                    "line": item.lineno,
                    "args": [a.arg for a in item.args.args],
                }
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            symbols.append({
                "kind": "class",
                "name": node.name,
                "line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno),
                "methods": methods[:30],
                "doc": _first_doc_line(node),
            })
    return symbols


def tool_inspect_symbols(args: dict[str, Any]) -> dict[str, Any]:
    fp = _resolve_rel(str(args.get("path") or ""))
    if not fp.is_file():
        raise ValueError("Target path must be a file.")
    if fp.stat().st_size > _MAX_FILE_BYTES:
        raise ValueError("File exceeds 512KB limit.")
    source = fp.read_text(encoding="utf-8", errors="replace")
    lines = source.splitlines()

    if fp.suffix == ".py":
        symbols = _extract_python_symbols(source)
    else:
        symbols = [
            {"kind": "function", "name": m.group(1), "line": idx, "args": [m.group(2).strip()]}
            for idx, ln in enumerate(lines, 1)
            if (m := _JS_FUNC_RE.match(ln))
        ]

    payload: dict[str, Any] = {
        "path": str(fp.relative_to(get_code_root())),
        "total_lines": len(lines),
        "symbols": symbols[:120],
    }

    start = args.get("start_line")
    end = args.get("end_line")
    if start is not None:
        s_idx = max(1, int(start))
        e_idx = min(len(lines), int(end) if end is not None else s_idx + 79)
        if e_idx - s_idx > 120:
            e_idx = s_idx + 120
        payload["slice"] = {
            "start_line": s_idx,
            "end_line": e_idx,
            "content": "\n".join(f"{i}: {lines[i - 1]}" for i in range(s_idx, e_idx + 1)),
        }
    return payload


def _run_git(root: Path, git_args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *git_args],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if proc.returncode != 0:
        return (proc.stderr or proc.stdout or "").strip()
    return (proc.stdout or "").strip()


def tool_git_summary(args: dict[str, Any]) -> dict[str, Any]:
    root = get_code_root()
    if not (root / ".git").exists():
        return {"is_git_repo": False, "note": "No .git directory found under project root."}
    limit = min(max(int(args.get("limit", 10)), 1), 20)
    branch = _run_git(root, ["branch", "--show-current"])
    status = _run_git(root, ["status", "--short"])
    commits = _run_git(root, ["log", f"-n{limit}", "--oneline"])
    return {
        "is_git_repo": True,
        "branch": branch,
        "status_lines": [ln for ln in status.splitlines() if ln.strip()][:50],
        "recent_commits": [ln for ln in commits.splitlines() if ln.strip()],
    }


def build_server() -> StdioMCPServer:
    server = StdioMCPServer("baxx-code-intel", "1.0.0")
    server.register(
        name="repo_map",
        description="List non-secret source files in the project repository.",
        input_schema={
            "type": "object",
            "properties": {
                "subdir": {"type": "string", "default": "."},
                "max_depth": {"type": "integer", "default": 4, "maximum": 8},
                "max_files": {"type": "integer", "default": 150, "maximum": 300},
            },
        },
        handler=tool_repo_map,
    )
    server.register(
        name="search_code",
        description="Search source files in the repository by text or regex (skips secrets/venvs).",
        input_schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "subdir": {"type": "string", "default": "."},
                "regex": {"type": "boolean", "default": False},
                "max_matches": {"type": "integer", "default": 40, "maximum": 100},
            },
            "required": ["pattern"],
        },
        handler=tool_search_code,
    )
    server.register(
        name="inspect_symbols",
        description="Extract classes, functions, line ranges, and optional bounded line slice from a file.",
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            },
            "required": ["path"],
        },
        handler=tool_inspect_symbols,
    )
    server.register(
        name="git_summary",
        description="Inspect current branch, short git status, and recent commit log (read-only).",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10, "maximum": 20},
            },
        },
        handler=tool_git_summary,
    )
    return server


if __name__ == "__main__":
    sys.exit(build_server().serve_forever())
