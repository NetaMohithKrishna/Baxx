"""Safe Git repo archive (.zip / .tar.gz) analyzer, verifier, and Baxx tool installer.

Lifecycle enforced:
  1. Upload & Inspect  -> safe extraction into staging (Zip/Tar-slip & size guarded),
                          static AST/metadata inspection (NO code executed).
  2. User Verifies     -> user confirms or edits extracted details & repo URL.
  3. Install (Locked)  -> moves into data/installed_tools/<name>/, registers as
                          PROPOSED in IntegrationManager, disabled in MCPManager,
                          NOT registered in CapabilityRegistry, policy='deny'.
  4. Grant Permission  -> user approves ('ask' recommended, or 'allow') -> marks
                          INTEGRATED, registers capabilities in CapabilityRegistry,
                          activates in ActivationManager, enables in MCPManager.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import ast
import json
import re
import secrets
import shutil
import stat
import sys
import tarfile
import tempfile
import time
import tomllib
import warnings
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.config import BASE_DIR
from core.integration.models import IntegrationState
from core.integration.security import SecurityAuditLogger, safe_stream_download, validate_public_url
from core.mcp.models import MCPServerConfig, MCPToolSpec

MAX_ARCHIVE_BYTES = 100 * 1024 * 1024  # 100 MB uncompressed cap
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_FILES = 2000
GITHUB_ARCHIVE_HOSTS = ("github.com", "codeload.github.com", "api.github.com")

PERMISSION_LABELS = {
    "deny": "Blocked (off)",
    "ask": "Ask before running",
    "allow": "Always allowed",
}

_PLAIN_WARNING_MAP = (
    ("socket", "May open network connections"),
    ("outbound network", "Makes outbound internet requests"),
    ("subprocess", "May launch external system programs"),
    ("child_process", "May launch external system programs"),
    ("os.system", "May run shell commands inside its sandbox"),
    ("os.popen", "May run shell commands inside its sandbox"),
    ("shutil.rmtree", "May delete files inside its sandbox workspace"),
    ("filesystem mutation", "May write or modify files in its workspace"),
    ("eval()", "Uses dynamic Python/JS evaluation (eval)"),
    ("exec()", "Uses dynamic code execution (exec)"),
    ("new Function", "Uses dynamic JS code execution"),
    ("ctypes", "Calls native OS libraries"),
    ("process.env", "Attempts to read environment variables (stripped by Baxx sandbox)"),
)


def translate_warning(raw_warning: str) -> str:
    """Convert a technical AST/static-scan warning into plain English."""
    low = (raw_warning or "").lower()
    for needle, human in _PLAIN_WARNING_MAP:
        if needle.lower() in low:
            return human
    return "Contains advanced system operations; kept confined inside Baxx sandbox."


def classify_trust_tier(
    warnings: list[str],
    allow_network: bool = False,
    detected_kind: str = "python_library",
) -> dict[str, Any]:
    """Classify a repo into one of 3 plain-English trust tiers."""
    joined = " ".join(warnings or ()).lower()
    needs_net = allow_network or any(k in joined for k in ("socket", "outbound network", "fetch", "axios", "http.request"))
    needs_ws = any(k in joined for k in ("subprocess", "child_process", "os.system", "os.popen", "rmtree", "filesystem mutation"))

    if needs_net:
        tier = "network"
        label = "Needs Internet Access"
        summary = "May connect to external websites/APIs. Personal folders ($HOME, ~/.ssh) remain hidden."
    elif needs_ws or detected_kind == "python_cli":
        tier = "workspace_rw"
        label = "Needs Workspace Access"
        summary = "May run local commands or read/write files inside Baxx's isolated workspace only."
    else:
        tier = "offline_ro"
        label = "Offline & Read-Only"
        summary = "Runs completely offline with zero network access and cannot modify host files."

    plain = list(dict.fromkeys(translate_warning(w) for w in (warnings or ())))
    return {
        "trust_tier": tier,
        "trust_label": label,
        "trust_summary": summary,
        "plain_warnings": plain,
    }


def normalize_github_archive_urls(repo_url: str) -> tuple[str, list[str]]:
    """Validate and resolve a GitHub repository URL into downloadable archive URLs."""
    clean = validate_public_url(repo_url)
    parsed = urlparse(clean)
    host = (parsed.hostname or "").lower()
    if not any(host == ah or host.endswith("." + ah) for ah in GITHUB_ARCHIVE_HOSTS):
        raise ValueError("Direct URL fetch supports public GitHub repository links (https://github.com/owner/repo).")

    path = parsed.path.rstrip("/")
    if path.lower().endswith((".zip", ".tar.gz", ".tgz")):
        return clean, [clean]

    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        raise ValueError("Please enter a full GitHub link such as https://github.com/owner/repo.")
    owner = parts[0]
    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    base_repo = f"https://github.com/{owner}/{repo}"

    branch = None
    if len(parts) >= 4 and parts[2] in ("tree", "releases"):
        if parts[2] == "tree":
            branch = parts[3]

    if branch:
        cands = [f"{base_repo}/archive/refs/heads/{branch}.zip"]
    else:
        cands = [
            f"{base_repo}/archive/refs/heads/main.zip",
            f"{base_repo}/archive/refs/heads/master.zip",
            f"https://api.github.com/repos/{owner}/{repo}/zipball",
        ]
    return base_repo, cands

DEFAULT_STAGING_DIR = BASE_DIR / "data" / "staging"
DEFAULT_INSTALL_DIR = BASE_DIR / "data" / "installed_tools"


def _sanitize_tool_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", (raw or "").strip().lower()).strip("_-")
    if not cleaned:
        cleaned = "custom_tool"
    return cleaned[:40]


def _safe_rel_path(member_name: str) -> Path:
    raw = (member_name or "").replace("\\", "/")
    if not raw or "\x00" in raw:
        raise PermissionError(f"Unsafe archive entry: {member_name!r}")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PermissionError(f"Absolute path blocked in archive: {member_name!r}")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise PermissionError(f"Path traversal blocked in archive: {member_name!r}")
    if not parts:
        return Path(".")
    return Path(*parts)


def safe_extract_archive(archive_path: str | Path, dest_dir: str | Path) -> Path:
    """Safely extract .zip or .tar.gz/.tgz into dest_dir with Zip/Tar-Slip & bomb guards."""
    arc = Path(archive_path)
    import core.installer.repo_installer as _ri_pkg
    max_bytes = _ri_pkg.MAX_ARCHIVE_BYTES
    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    name_lower = arc.name.lower()

    total_bytes = 0
    file_count = 0

    if name_lower.endswith(".zip"):
        with zipfile.ZipFile(arc, "r") as zf:
            for info in zf.infolist():
                # Reject symlinks (unix mode S_IFLNK = 0o120000)
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise PermissionError(f"Symlink blocked in zip archive: {info.filename!r}")
                rel = _safe_rel_path(info.filename)
                if rel == Path(".") or info.is_dir():
                    continue
                file_count += 1
                if file_count > MAX_ARCHIVE_FILES:
                    raise PermissionError("Archive exceeds maximum allowed file count.")

                target = (dest / rel).resolve()
                target.relative_to(dest)
                target.parent.mkdir(parents=True, exist_ok=True)

                with zf.open(info, "r") as src, target.open("wb") as out:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > max_bytes:
                            raise PermissionError("Archive exceeds maximum uncompressed size limit.")
                        out.write(chunk)
    elif name_lower.endswith((".tar.gz", ".tgz")):
        with tarfile.open(arc, "r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk() or member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                    raise PermissionError(f"Unsafe link/device entry blocked in tar archive: {member.name!r}")
                rel = _safe_rel_path(member.name)
                if rel == Path(".") or member.isdir():
                    continue
                if not member.isreg():
                    continue
                file_count += 1
                if file_count > MAX_ARCHIVE_FILES:
                    raise PermissionError("Archive exceeds maximum allowed file count.")

                target = (dest / rel).resolve()
                target.relative_to(dest)
                target.parent.mkdir(parents=True, exist_ok=True)

                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, target.open("wb") as out:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > max_bytes:
                            raise PermissionError("Archive exceeds maximum uncompressed size limit.")
                        out.write(chunk)
    else:
        raise ValueError("Unsupported archive format. Please upload a .zip or .tar.gz (.tgz) file.")

    # Flatten single GitHub wrapper directory (e.g. repo-main/)
    entries = list(dest.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        inner = entries[0]
        for child in list(inner.iterdir()):
            shutil.move(str(child), str(dest / child.name))
        inner.rmdir()

    return dest


@dataclass
class RepoProposal:
    staging_id: str
    tool_name: str
    baxx_tool: str
    version: str
    description: str
    repo_url: str
    detected_kind: str  # "mcp_python" | "mcp_node" | "python_library" | "python_cli"
    entrypoint: str
    command: list[str]
    proposed_capabilities: list[str] = field(default_factory=list)
    exported_functions: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    security_warnings: list[str] = field(default_factory=list)
    plain_warnings: list[str] = field(default_factory=list)
    trust_tier: str = "offline_ro"
    trust_label: str = "Offline & Read-Only"
    trust_summary: str = ""
    files_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _zero_arg_init_ok(cls_node: ast.ClassDef) -> bool:
    """Return True if a class can be instantiated with zero required arguments."""
    for item in cls_node.body:
        if isinstance(item, ast.FunctionDef) and item.name == "__init__":
            pos = [a for a in item.args.args if a.arg != "self"]
            defaults = len(item.args.defaults)
            return (len(pos) - defaults) <= 0
    return True


def _scan_python_ast(py_file: Path, root: Path) -> dict[str, Any]:
    """Statically inspect a Python file (zero code execution)."""
    rel = py_file.relative_to(root).as_posix()
    info: dict[str, Any] = {
        "rel": rel,
        "is_mcp": False,
        "functions": [],
        "warnings": [],
    }
    try:
        src = py_file.read_text(encoding="utf-8", errors="replace")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(src, filename=rel)
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return info

    if any(k in src for k in ("FastMCP", "mcp.server", '"tools/list"', "'tools/list'")):
        info["is_mcp"] = True

    risky_calls = {
        "eval": "uses eval()",
        "exec": "uses exec()",
        "system": "calls os.system()",
        "popen": "calls os.popen()",
        "rmtree": "calls shutil.rmtree()",
    }
    risky_imports = {"subprocess", "ctypes", "socket"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in risky_imports:
                    info["warnings"].append(f"{rel}: imports {top}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in risky_imports:
                info["warnings"].append(f"{rel}: imports from {top}")
        elif isinstance(node, ast.Call):
            fn = node.func
            cname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if cname in risky_calls:
                info["warnings"].append(f"{rel}: {risky_calls[cname]}")

    # Top-level public functions & zero-arg public class methods (skip test files & entry scripts)
    rel_dirs = Path(rel).parts[:-1]
    if (
        not py_file.name.startswith("test_")
        and py_file.name not in ("setup.py", "__main__.py")
        and not any(d in ("tests", "test") for d in rel_dirs)
    ):
        mod_rel = rel[4:] if rel.startswith("src/") else rel
        mod_name = mod_rel[:-3].replace("/", ".")
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                args = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
                doc = ast.get_docstring(node) or ""
                info["functions"].append({
                    "kind": "function",
                    "module": mod_name,
                    "name": node.name,
                    "args": args,
                    "doc": doc.splitlines()[0][:120] if doc else f"Call {node.name}({', '.join(args)})",
                })
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                can_instantiate = _zero_arg_init_ok(node)
                for item in node.body:
                    if not isinstance(item, ast.FunctionDef) or item.name.startswith("_"):
                        continue
                    decs = [
                        d.id if isinstance(d, ast.Name) else (d.attr if isinstance(d, ast.Attribute) else "")
                        for d in item.decorator_list
                    ]
                    is_static_or_cls = any(d in ("staticmethod", "classmethod") for d in decs)
                    if not can_instantiate and not is_static_or_cls:
                        continue
                    args = [a.arg for a in item.args.args if a.arg not in ("self", "cls")]
                    doc = ast.get_docstring(item) or ""
                    qual = f"{node.name}.{item.name}"
                    info["functions"].append({
                        "kind": "method",
                        "module": mod_name,
                        "class_name": node.name,
                        "method_name": item.name,
                        "name": qual,
                        "args": args,
                        "doc": doc.splitlines()[0][:120] if doc else f"Call {qual}({', '.join(args)})",
                    })

    return info


def _scan_js_text(js_file: Path, root: Path) -> list[str]:
    """Lightweight static risk scan for JS/TS repo files (zero execution)."""
    rel = js_file.relative_to(root).as_posix()
    warnings: list[str] = []
    try:
        src = js_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return warnings
    checks = (
        (r"\bchild_process\b", "references child_process"),
        (r"\beval\s*\(", "uses eval()"),
        (r"\bnew\s+Function\s*\(", "uses new Function()"),
        (r"\bprocess\.env\b", "reads process.env"),
        (r"\bfs\.(?:write|rm|unlink|chmod)", "performs filesystem mutation via fs"),
        (r"\b(?:fetch|axios|http\.request|https\.request)\b", "makes outbound network calls"),
    )
    for pat, msg in checks:
        if re.search(pat, src):
            warnings.append(f"{rel}: {msg}")
    return warnings


def _extract_setup_py_metadata(setup_py: Path) -> dict[str, Any]:
    """Statically extract string metadata from setup(...) without executing code."""
    meta: dict[str, Any] = {"dependencies": [], "console_scripts": []}
    if not setup_py.is_file():
        return meta
    try:
        src = setup_py.read_text(encoding="utf-8", errors="replace")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(src, filename="setup.py")
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return meta

    constants: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                constants[stmt.targets[0].id] = stmt.value.value.strip()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        cname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        if cname != "setup":
            continue
        for kw in node.keywords:
            if not kw.arg:
                continue
            if kw.arg in ("name", "version", "description"):
                val: str | None = None
                if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    val = kw.value.value.strip()
                elif isinstance(kw.value, ast.Name) and kw.value.id in constants:
                    val = constants[kw.value.id]
                if val:
                    meta[kw.arg] = val
            elif kw.arg == "install_requires" and isinstance(kw.value, (ast.List, ast.Tuple)):
                for elt in kw.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.strip():
                        meta["dependencies"].append(elt.value.strip())
            elif kw.arg == "entry_points" and isinstance(kw.value, ast.Dict):
                for dk, dv in zip(kw.value.keys, kw.value.values):
                    if isinstance(dk, ast.Constant) and dk.value == "console_scripts" and isinstance(dv, (ast.List, ast.Tuple)):
                        for elt in dv.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and "=" in elt.value:
                                meta["console_scripts"].append(elt.value.strip())
    return meta
