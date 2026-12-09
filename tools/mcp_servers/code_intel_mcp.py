"""Read-only code knowledge & Git inspection MCP server confined to project root."""

from __future__ import annotations

import ast
import fnmatch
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
_BINARY_SUFFIXES = (
    ".gguf", ".bin", ".pt", ".pth", ".safetensors", ".onnx", ".png", ".jpg", ".jpeg",
    ".gif", ".webp", ".ico", ".pdf", ".zip", ".tar", ".gz", ".tgz", ".xz", ".bz2",
    ".woff", ".woff2", ".ttf", ".so", ".dll", ".dylib", ".exe", ".pyc", ".o", ".a",
)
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


def _load_gitignore_rules(root: Path) -> list[str]:
    gi = root / ".gitignore"
    if not gi.is_file():
        return []
    try:
        raw = gi.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rules: list[str] = []
    for ln in raw:
        pat = ln.strip()
        if not pat or pat.startswith("#") or pat.startswith("!"):
            continue
        rules.append(pat.lstrip("/"))
    return rules


def _matches_gitignore(rel_posix: str, is_dir: bool, rules: list[str]) -> bool:
    name = rel_posix.rsplit("/", 1)[-1]
    for pat in rules:
        if pat.endswith("/"):
            dir_pat = pat.rstrip("/")
            parts = rel_posix.split("/")
            if is_dir and (fnmatch.fnmatch(name, dir_pat) or fnmatch.fnmatch(rel_posix, dir_pat)):
                return True
            if any(fnmatch.fnmatch(p, dir_pat) for p in parts[:-1]):
                return True
            continue
        if "/" in pat:
            if fnmatch.fnmatch(rel_posix, pat):
                return True
        elif fnmatch.fnmatch(name, pat):
            return True
    return False


def _iter_source_files(base: Path, *, max_depth: int = 5, use_gitignore: bool = False) -> list[Path]:
    root = get_code_root()
    rules = _load_gitignore_rules(root) if use_gitignore else []
    out: list[Path] = []
    for cur_dir, dirs, files in os.walk(base):
        cur = Path(cur_dir)
        rel_parts = cur.relative_to(root).parts
        if len(rel_parts) >= max_depth:
            dirs[:] = []
        else:
            kept_dirs = []
            for d in sorted(dirs):
                if _is_skipped_dir(d):
                    continue
                if rules:
                    rel_d = (cur / d).relative_to(root).as_posix()
                    if _matches_gitignore(rel_d, True, rules):
                        continue
                kept_dirs.append(d)
            dirs[:] = kept_dirs
        for fname in sorted(files):
            fp = cur / fname
            if fp.is_symlink() or _is_secret_file(fp):
                continue
            if rules and _matches_gitignore(fp.relative_to(root).as_posix(), False, rules):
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


def _format_compressed_summary(rel_path: str, fp: Path, source: str) -> str:
    lines = source.splitlines()
    header = f"### {rel_path} ({len(lines)} lines)"
    if fp.suffix == ".py":
        try:
            tree = ast.parse(source)
        except SyntaxError:
            syms = []
            mod_doc = ""
        else:
            mod_doc = (ast.get_docstring(tree) or "").splitlines()[0][:140] if ast.get_docstring(tree) else ""
            syms = _extract_python_symbols(source)
        body: list[str] = [header]
        if mod_doc:
            body.append(f"  doc: {mod_doc}")
        for sym in syms[:40]:
            span = f"L{sym['line']}-L{sym.get('end_line', sym['line'])}"
            if sym["kind"] == "class":
                doc = f" # {sym['doc']}" if sym.get("doc") else ""
                body.append(f"  class {sym['name']} ({span}){doc}")
                for m in sym.get("methods", [])[:15]:
                    body.append(f"    def {m['name']}({', '.join(m['args'])}) (L{m['line']})")
            else:
                doc = f" # {sym['doc']}" if sym.get("doc") else ""
                prefix = "async def" if sym["kind"] == "async_function" else "def"
                body.append(f"  {prefix} {sym['name']}({', '.join(sym['args'])}) ({span}){doc}")
        if not syms and not mod_doc:
            preview = " | ".join(ln.strip() for ln in lines[:4] if ln.strip())[:180]
            if preview:
                body.append(f"  {preview}")
        return "\n".join(body)

    js_syms = [
        f"  function {m.group(1)}({m.group(2).strip()}) (L{idx})"
        for idx, ln in enumerate(lines, 1)
        if (m := _JS_FUNC_RE.match(ln))
    ]
    if js_syms:
        return "\n".join([header, *js_syms[:30]])
    head_lines = [ln.strip() for ln in lines[:5] if ln.strip()]
    return header + ("\n  " + " | ".join(head_lines)[:200] if head_lines else "")


def tool_pack_repo(args: dict[str, Any]) -> dict[str, Any]:
    """Pack repository context into a .gitignore-aware, budget-capped Markdown bundle."""
    root = get_code_root()
    subdir = str(args.get("subdir") or ".")
    base = _resolve_rel(subdir)
    mode = str(args.get("mode") or "compressed").strip().lower()
    if mode not in ("compressed", "full"):
        raise ValueError(f"Unsupported pack mode {mode!r}; expected 'compressed' or 'full'.")

    default_chars = 14000 if mode == "compressed" else 48000
    max_chars = min(max(int(args.get("max_chars", default_chars)), 1000), 200000)
    max_files = min(max(int(args.get("max_files", 80)), 1), 300)
    max_depth = min(max(int(args.get("max_depth", 5)), 1), 8)

    raw_includes = args.get("include_files") or []
    include_set: set[str] = set()
    for p_item in raw_includes:
        rp = _resolve_rel(str(p_item))
        if rp.is_file():
            include_set.add(rp.relative_to(root).as_posix())

    if base.is_file():
        candidates = [base]
    else:
        candidates = _iter_source_files(base, max_depth=max_depth, use_gitignore=True)

    text_files: list[tuple[str, Path, str]] = []
    for fp in candidates:
        if len(text_files) >= max_files:
            break
        if fp.suffix.lower() in _BINARY_SUFFIXES:
            continue
        try:
            if fp.stat().st_size > _MAX_FILE_BYTES:
                continue
            raw_bytes = fp.read_bytes()
            if b"\x00" in raw_bytes:
                continue
            text = raw_bytes.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        text_files.append((fp.relative_to(root).as_posix(), fp, text))

    # Ensure explicitly requested include_files come first so they fit budget
    if include_set:
        text_files.sort(key=lambda item: (0 if item[0] in include_set else 1, item[0]))

    sections: list[str] = [
        f"# Repo Pack: {root.name} ({mode} mode)",
        f"Subdir: `{subdir}` | Candidate files: {len(text_files)}",
        "",
        "## Directory Map",
        *[f"- {rel}" for rel, _, _ in text_files],
        "",
        "## Context",
    ]
    used_chars = sum(len(s) + 1 for s in sections)
    included: list[str] = []
    truncated = False

    for rel, fp, source in text_files:
        want_full = (mode == "full") or (rel in include_set)
        if want_full:
            lang = fp.suffix.lstrip(".") or "text"
            block = f"### {rel}\n```{lang}\n{source.rstrip()}\n```"
        else:
            block = _format_compressed_summary(rel, fp, source)

        needed = len(block) + 2
        if used_chars + needed > max_chars:
            if want_full and max_chars - used_chars >= 400:
                avail = max_chars - used_chars - 80
                lang = fp.suffix.lstrip(".") or "text"
                block = f"### {rel} (truncated)\n```{lang}\n{source[:avail].rstrip()}\n```"
                sections.append(block)
                included.append(rel)
                used_chars += len(block) + 2
            truncated = True
            break
        sections.append(block)
        included.append(rel)
        used_chars += needed

    packed = "\n".join(sections).strip()
    return {
        "root": root.name,
        "subdir": subdir,
        "mode": mode,
        "file_count": len(text_files),
        "files_included": included,
        "included_count": len(included),
        "truncated": truncated,
        "chars": len(packed),
        "est_tokens": max(1, len(packed) // 4),
        "packed": packed,
    }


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
    server.register(
        name="pack_repo",
        description=(
            "Pack .gitignore-filtered repository context into compact AST signatures/docstrings "
            "('compressed') or raw source ('full') within a character budget."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "subdir": {"type": "string", "default": "."},
                "mode": {"type": "string", "enum": ["compressed", "full"], "default": "compressed"},
                "max_chars": {"type": "integer", "default": 14000, "maximum": 200000},
                "max_files": {"type": "integer", "default": 80, "maximum": 300},
                "include_files": {"type": "array", "items": {"type": "string"}},
            },
        },
        handler=tool_pack_repo,
    )
    return server


if __name__ == "__main__":
    sys.exit(build_server().serve_forever())
