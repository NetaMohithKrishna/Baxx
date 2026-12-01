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

import ast
import json
import re
import secrets
import shutil
import stat
import sys
import tarfile
import time
import tomllib
import warnings
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from core.integration.models import IntegrationState
from core.integration.security import SecurityAuditLogger, validate_public_url
from core.mcp.models import MCPServerConfig, MCPToolSpec

MAX_ARCHIVE_BYTES = 100 * 1024 * 1024  # 100 MB uncompressed cap
MAX_ARCHIVE_FILES = 2000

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
                        if total_bytes > MAX_ARCHIVE_BYTES:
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
                        if total_bytes > MAX_ARCHIVE_BYTES:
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
    detected_kind: str  # "mcp_python" | "mcp_node" | "python_library"
    entrypoint: str
    command: list[str]
    proposed_capabilities: list[str] = field(default_factory=list)
    exported_functions: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    security_warnings: list[str] = field(default_factory=list)
    files_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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
    except Exception:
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

    # Top-level public functions (skip test files, test dirs & entry scripts)
    rel_dirs = Path(rel).parts[:-1]
    if (
        not py_file.name.startswith("test_")
        and py_file.name not in ("setup.py", "__main__.py")
        and not any(d in ("tests", "test") for d in rel_dirs)
    ):
        mod_rel = rel[4:] if rel.startswith("src/") else rel
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                args = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
                doc = ast.get_docstring(node) or ""
                info["functions"].append({
                    "module": mod_rel[:-3].replace("/", "."),
                    "name": node.name,
                    "args": args,
                    "doc": doc.splitlines()[0][:120] if doc else f"Call {node.name}({', '.join(args)})",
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
    meta: dict[str, Any] = {"dependencies": []}
    if not setup_py.is_file():
        return meta
    try:
        src = setup_py.read_text(encoding="utf-8", errors="replace")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(src, filename="setup.py")
    except Exception:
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
    return meta


class RepoInstaller:
    """Manages staged upload analysis, user verification, locked install, and permission approval."""

    def __init__(
        self,
        staging_dir: str | Path | None = None,
        install_dir: str | Path | None = None,
        audit_path: str | Path | None = None,
    ) -> None:
        self.staging_dir = Path(staging_dir) if staging_dir else DEFAULT_STAGING_DIR
        self.install_dir = Path(install_dir) if install_dir else DEFAULT_INSTALL_DIR
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.install_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.install_dir / "manifest.json"
        self.audit = SecurityAuditLogger(path=audit_path)

    # ------------------------------------------------------------------
    # Manifest persistence
    # ------------------------------------------------------------------

    def load_manifest(self) -> dict[str, dict[str, Any]]:
        if not self.manifest_path.exists():
            return {}
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_manifest(self, data: dict[str, dict[str, Any]]) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.manifest_path)

    # ------------------------------------------------------------------
    # Step 1: Extract & Inspect (returns proposal for user verification)
    # ------------------------------------------------------------------

    def inspect_archive(
        self,
        archive_path: str | Path,
        repo_url: str = "",
        archive_filename: str | None = None,
    ) -> RepoProposal:
        clean_url = (repo_url or "").strip()
        if clean_url:
            clean_url = validate_public_url(clean_url)

        staging_id = secrets.token_urlsafe(10)
        stage_path = self.staging_dir / staging_id
        safe_extract_archive(archive_path, stage_path)

        try:
            proposal = self._analyze_directory(
                stage_path,
                staging_id=staging_id,
                repo_url=clean_url,
                fallback_name=archive_filename or Path(archive_path).name,
            )
        except Exception:
            shutil.rmtree(stage_path, ignore_errors=True)
            raise

        # Store draft proposal metadata in staging
        prop_file = stage_path / ".baxx_proposal.json"
        prop_file.write_text(
            json.dumps(proposal.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        try:
            prop_file.chmod(0o600)
        except OSError:
            pass
        self.audit.log("repo_inspect", proposal.baxx_tool, "staged", proposal.repo_url)
        return proposal

    def _analyze_directory(
        self,
        root: Path,
        staging_id: str,
        repo_url: str,
        fallback_name: str,
    ) -> RepoProposal:
        # Derive initial name from repo_url or archive filename
        raw_name = ""
        if repo_url:
            tail = repo_url.rstrip("/").split("/")[-1]
            raw_name = tail[:-4] if tail.endswith(".git") else tail
        if not raw_name:
            raw_name = re.sub(r"\.(?:zip|tar\.gz|tgz)$", "", fallback_name, flags=re.I)

        version = "0.1.0"
        description = ""
        deps: list[str] = []
        detected_kind = "python_library"
        entrypoint = ""
        command: list[str] = []

        # 1. pyproject.toml
        pyproject = root / "pyproject.toml"
        if pyproject.is_file():
            try:
                pdata = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="replace"))
                proj = pdata.get("project") or {}
                if proj.get("name"):
                    raw_name = str(proj["name"])
                if proj.get("version"):
                    version = str(proj["version"])
                if proj.get("description"):
                    description = str(proj["description"])
                for d in proj.get("dependencies") or []:
                    deps.append(str(d))
            except Exception:
                pass

        # 1b. setup.py (static AST only, zero execution)
        setup_meta = _extract_setup_py_metadata(root / "setup.py")
        if setup_meta.get("name") and not pyproject.is_file():
            raw_name = str(setup_meta["name"])
        if setup_meta.get("version") and version == "0.1.0":
            version = str(setup_meta["version"])
        if setup_meta.get("description") and not description:
            description = str(setup_meta["description"])
        for d in setup_meta.get("dependencies") or []:
            if d not in deps:
                deps.append(d)

        # 2. package.json
        pkg_json = root / "package.json"
        if pkg_json.is_file():
            try:
                ndata = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
                if ndata.get("name"):
                    raw_name = str(ndata["name"]).split("/")[-1]
                if ndata.get("version"):
                    version = str(ndata["version"])
                if ndata.get("description") and not description:
                    description = str(ndata["description"])
                nd_deps = list((ndata.get("dependencies") or {}).keys())
                deps.extend(nd_deps)
                if "@modelcontextprotocol/sdk" in nd_deps or "mcp" in raw_name.lower():
                    detected_kind = "mcp_node"
                    main_js = ndata.get("main") or "index.js"
                    entrypoint = str(main_js)
            except Exception:
                pass

        # 3. requirements.txt
        req_txt = root / "requirements.txt"
        if req_txt.is_file():
            for line in req_txt.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and s not in deps:
                    deps.append(s)

        # 4. README fallback for description
        if not description:
            for rname in ("README.md", "README.rst", "README.txt", "readme.md"):
                rp = root / rname
                if rp.is_file():
                    for line in rp.read_text(encoding="utf-8", errors="replace").splitlines():
                        s = line.strip()
                        if (
                            s
                            and not s.startswith(("#", "!", "[", "<", "=", "-", "_", "*", "`", "~", "|", ">"))
                            and re.search(r"[A-Za-z0-9]{3,}", s)
                        ):
                            description = s[:200]
                            break
                    if description:
                        break

        # 5. Static AST / text scan (Python + JS/TS)
        all_files = [p for p in root.rglob("*") if p.is_file()]
        py_files = sorted([p for p in all_files if p.suffix == ".py"])[:80]
        js_files = sorted([p for p in all_files if p.suffix in (".js", ".mjs", ".cjs", ".ts") and "node_modules" not in p.parts])[:80]
        warnings: list[str] = []
        exported_funcs: list[dict[str, Any]] = []
        mcp_py_candidate = ""

        for pf in py_files:
            scan = _scan_python_ast(pf, root)
            warnings.extend(scan["warnings"])
            if scan["is_mcp"] and not mcp_py_candidate:
                mcp_py_candidate = scan["rel"]
            exported_funcs.extend(scan["functions"])
        for jf in js_files:
            warnings.extend(_scan_js_text(jf, root))

        tool_name = _sanitize_tool_name(raw_name)
        baxx_tool = f"mcp:{tool_name}"

        if mcp_py_candidate:
            detected_kind = "mcp_python"
            entrypoint = mcp_py_candidate
            command = [sys.executable, str(self.install_dir / tool_name / entrypoint)]
        elif detected_kind == "mcp_node":
            command = ["node", str(self.install_dir / tool_name / (entrypoint or "index.js"))]
        else:
            detected_kind = "python_library"
            entrypoint = "_baxx_mcp_server.py"
            command = [sys.executable, str(self.install_dir / tool_name / entrypoint)]

        if not description:
            description = f"Tool installed from {repo_url or fallback_name}"

        # Proposed capabilities
        caps: list[str] = []
        if detected_kind == "python_library" and exported_funcs:
            for fn in exported_funcs[:12]:
                caps.append(f"mcp:{tool_name}:{fn['name']}")
        elif detected_kind in ("mcp_python", "mcp_node"):
            caps.append(f"mcp:{tool_name}:discover_on_connect")

        return RepoProposal(
            staging_id=staging_id,
            tool_name=tool_name,
            baxx_tool=baxx_tool,
            version=version,
            description=description,
            repo_url=repo_url,
            detected_kind=detected_kind,
            entrypoint=entrypoint,
            command=command,
            proposed_capabilities=caps,
            exported_functions=exported_funcs[:12],
            dependencies=deps[:20],
            security_warnings=sorted(set(warnings))[:15],
            files_count=len(all_files),
        )

    def discard_staging(self, staging_id: str) -> bool:
        clean_id = re.sub(r"[^A-Za-z0-9_-]", "", staging_id or "")
        if not clean_id:
            return False
        stage_path = (self.staging_dir / clean_id).resolve()
        if stage_path.parent != self.staging_dir.resolve() or not stage_path.exists():
            return False
        shutil.rmtree(stage_path, ignore_errors=True)
        return True

    # ------------------------------------------------------------------
    # Step 2: Verify & Install (STILL locked / awaiting permission!)
    # ------------------------------------------------------------------

    @staticmethod
    def _generate_python_mcp_wrapper(
        tool_name: str,
        functions: list[dict[str, Any]],
    ) -> str:
        """Generate a stdio JSON-RPC 2.0 MCP server wrapping verified Python functions."""
        fn_map_entries = []
        tool_defs = []
        for fn in functions:
            mod = fn["module"]
            fname = fn["name"]
            args = fn.get("args") or []
            doc = fn.get("doc") or f"Call {fname}"
            fn_map_entries.append((fname, mod, args))
            tool_defs.append({
                "name": fname,
                "description": doc,
                "inputSchema": {
                    "type": "object",
                    "properties": {a: {"type": "string"} for a in args},
                },
            })

        return (
            "#!/usr/bin/env python3\n"
            '"""Auto-generated Baxx MCP stdio wrapper."""\n'
            "import importlib, inspect, json, sys\n"
            "from pathlib import Path\n\n"
            "_ROOT = Path(__file__).resolve().parent\n"
            "if (_ROOT / 'src').is_dir() and str(_ROOT / 'src') not in sys.path:\n"
            "    sys.path.insert(0, str(_ROOT / 'src'))\n"
            "if str(_ROOT) not in sys.path:\n"
            "    sys.path.insert(0, str(_ROOT))\n\n"
            f"TOOLS = {json.dumps(tool_defs, indent=2)}\n"
            f"DISPATCH = {json.dumps(fn_map_entries)}\n\n"
            "def _call(name, arguments):\n"
            "    for fname, mod_name, _ in DISPATCH:\n"
            "        if fname == name:\n"
            "            mod = importlib.import_module(mod_name)\n"
            "            fn = getattr(mod, fname)\n"
            "            raw_args = arguments or {}\n"
            "            sig = inspect.signature(fn)\n"
            "            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())\n"
            "            call_args = {}\n"
            "            for k, v in raw_args.items():\n"
            "                if not has_varkw and k not in sig.parameters:\n"
            "                    continue\n"
            "                param = sig.parameters.get(k)\n"
            "                if param is not None and param.default is not inspect.Parameter.empty:\n"
            "                    if v is None:\n"
            "                        continue\n"
            "                    if isinstance(param.default, str) and isinstance(v, str) and not v.strip():\n"
            "                        continue\n"
            "                    if isinstance(param.default, bool) and isinstance(v, str):\n"
            "                        v = v.strip().lower() in ('1', 'true', 'yes')\n"
            "                    elif isinstance(param.default, int) and not isinstance(param.default, bool) and isinstance(v, str):\n"
            "                        try: v = int(v)\n"
            "                        except ValueError: pass\n"
            "                    elif isinstance(param.default, float) and isinstance(v, str):\n"
            "                        try: v = float(v)\n"
            "                        except ValueError: pass\n"
            "                call_args[k] = v\n"
            "            res = fn(**call_args)\n"
            "            return str(res)\n"
            "    raise ValueError(f'Unknown tool: {name}')\n\n"
            "def main():\n"
            "    for line in sys.stdin:\n"
            "        line = line.strip()\n"
            "        if not line:\n"
            "            continue\n"
            "        msg = json.loads(line)\n"
            "        rid = msg.get('id')\n"
            "        if rid is None:\n"
            "            continue\n"
            "        method = msg.get('method')\n"
            "        if method == 'initialize':\n"
            f"            res = {{'protocolVersion': '2025-03-26', 'capabilities': {{'tools': {{}}}}, 'serverInfo': {{'name': {tool_name!r}, 'version': '0.1.0'}}}}\n"
            "        elif method == 'tools/list':\n"
            "            res = {'tools': TOOLS}\n"
            "        elif method == 'tools/call':\n"
            "            p = msg.get('params') or {}\n"
            "            try:\n"
            "                out = _call(p.get('name'), p.get('arguments') or {})\n"
            "                res = {'content': [{'type': 'text', 'text': out}], 'isError': False}\n"
            "            except Exception as exc:\n"
            "                res = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}\n"
            "        else:\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32601, 'message': 'Method not found'}}) + '\\n')\n"
            "            sys.stdout.flush()\n"
            "            continue\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': rid, 'result': res}) + '\\n')\n"
            "        sys.stdout.flush()\n\n\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        )

    def verify_and_install(
        self,
        staging_id: str,
        verified: dict[str, Any],
        integration_manager: Any,
        mcp_manager: Any = None,
        permission_policy: Any = None,
    ) -> dict[str, Any]:
        """Install verified staged repo into installed_tools/, keeping it LOCKED until permission is granted."""
        clean_id = re.sub(r"[^A-Za-z0-9_-]", "", staging_id or "")
        stage_path = (self.staging_dir / clean_id).resolve()
        if not stage_path.is_dir():
            raise FileNotFoundError(f"Staging session {staging_id!r} not found or expired.")

        proposal_file = stage_path / ".baxx_proposal.json"
        orig = json.loads(proposal_file.read_text(encoding="utf-8")) if proposal_file.exists() else {}

        tool_name = _sanitize_tool_name(verified.get("tool_name") or orig.get("tool_name") or "tool")
        baxx_tool = f"mcp:{tool_name}"
        version = str(verified.get("version") or orig.get("version") or "0.1.0").strip()
        description = str(verified.get("description") or orig.get("description") or "").strip()
        repo_url = str(verified.get("repo_url") if "repo_url" in verified else orig.get("repo_url") or "").strip()
        if repo_url:
            repo_url = validate_public_url(repo_url)

        detected_kind = str(verified.get("detected_kind") or orig.get("detected_kind") or "python_library")
        if detected_kind not in ("python_library", "mcp_python", "mcp_node"):
            raise ValueError(f"Unsupported detected_kind: {detected_kind!r}")
        entrypoint = str(verified.get("entrypoint") or orig.get("entrypoint") or "_baxx_mcp_server.py")
        rel_entry = _safe_rel_path(entrypoint)
        exported_funcs = orig.get("exported_functions") or []
        selected_funcs = verified.get("selected_functions")
        if isinstance(selected_funcs, list) and exported_funcs:
            wanted = {str(x) for x in selected_funcs}
            filtered = [fn for fn in exported_funcs if fn.get("name") in wanted]
            if not filtered:
                raise ValueError("Please keep at least one detected function selected.")
            exported_funcs = filtered

        dest = (self.install_dir / tool_name).resolve()
        dest.relative_to(self.install_dir.resolve())
        entry_target = (dest / rel_entry).resolve()
        entry_target.relative_to(dest)
        if dest.exists():
            shutil.rmtree(dest)

        if proposal_file.exists():
            proposal_file.unlink()
        shutil.move(str(stage_path), str(dest))

        if detected_kind == "python_library":
            wrapper_code = self._generate_python_mcp_wrapper(tool_name, exported_funcs)
            (dest / "_baxx_mcp_server.py").write_text(wrapper_code, encoding="utf-8")
            command = [sys.executable, str(dest / "_baxx_mcp_server.py")]
        elif detected_kind == "mcp_node":
            command = ["node", str(dest / rel_entry)]
        else:
            command = [sys.executable, str(dest / rel_entry)]

        # Register as disabled in MCPManager until explicit permission is granted
        cached_specs: list[MCPToolSpec] = []
        if detected_kind == "python_library":
            for fn in exported_funcs[:12]:
                cached_specs.append(
                    MCPToolSpec(
                        server_name=tool_name,
                        name=fn["name"],
                        description=fn.get("doc") or "",
                        input_schema={
                            "type": "object",
                            "properties": {a: {"type": "string"} for a in (fn.get("args") or [])},
                        },
                    )
                )

        if mcp_manager is not None:
            mcp_manager.add_server(
                MCPServerConfig(
                    name=tool_name,
                    transport="stdio",
                    command=command,
                    enabled=False,  # stays disabled until permission is granted!
                    description=description,
                )
            )
            if cached_specs:
                mcp_manager._tools_cache[tool_name] = cached_specs
                mcp_manager._save()

        # Register in IntegrationManager as PROPOSED / AWAITING_APPROVAL (NOT INTEGRATED, NOT in CapabilityRegistry)
        rec = integration_manager.registry.get(baxx_tool)
        if rec is None:
            integration_manager.discover(baxx_tool, version=version, description=description)
        proposal_info = integration_manager.proposal(baxx_tool)

        # Ensure permissions.json stays explicitly 'deny' until user grants permission
        if permission_policy is not None:
            permission_policy.set_tool_policy(baxx_tool, "deny", persist=True)

        manifest = self.load_manifest()
        manifest[baxx_tool] = {
            "tool_name": tool_name,
            "baxx_tool": baxx_tool,
            "version": version,
            "description": description,
            "repo_url": repo_url,
            "detected_kind": detected_kind,
            "install_path": str(dest),
            "command": command,
            "security_warnings": orig.get("security_warnings") or [],
            "verified_by_user": True,
            "verified_at": round(time.time(), 3),
            "proposed_capabilities": [t.capability for t in cached_specs] or orig.get("proposed_capabilities") or [],
        }
        self.save_manifest(manifest)
        self.audit.log("repo_verified_install", baxx_tool, "awaiting_permission", repo_url, str(dest))

        return {
            "tool": baxx_tool,
            "state": proposal_info.get("state", "proposed"),
            "permission": "deny",
            "capability_registry_registered": False,
            "manifest": manifest[baxx_tool],
        }

    # ------------------------------------------------------------------
    # Step 3: Permission Grant / Revoke / Lifecycle Cycle
    # ------------------------------------------------------------------

    def grant_permission(
        self,
        baxx_tool: str,
        policy: str = "ask",
        integration_manager: Any = None,
        capability_registry: Any = None,
        activation_manager: Any = None,
        mcp_manager: Any = None,
        permission_policy: Any = None,
    ) -> dict[str, Any]:
        """Grant permission ('ask' or 'allow') -> INTEGRATED -> CapabilityRegistry -> Active."""
        if policy not in ("ask", "allow"):
            raise ValueError("Granting permission requires policy 'ask' or 'allow'.")

        manifest = self.load_manifest()
        meta = manifest.get(baxx_tool) or {}
        tool_name = meta.get("tool_name") or (baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool)

        if mcp_manager is not None and mcp_manager.get_server(tool_name) is not None:
            cfg = mcp_manager.get_server(tool_name)
            cfg.enabled = True
            mcp_manager.add_server(cfg)
            tools = mcp_manager.approve_server(
                tool_name,
                policy=policy,
                integration_manager=integration_manager,
                capability_registry=capability_registry,
                activation_manager=activation_manager,
                permission_policy=permission_policy,
            )
            caps = [t.capability for t in tools]
        else:
            caps = list(meta.get("proposed_capabilities") or [baxx_tool])
            if integration_manager is not None:
                if not integration_manager.is_integrated(baxx_tool):
                    rec = integration_manager.registry.get(baxx_tool)
                    if rec is None:
                        integration_manager.discover(baxx_tool, description=meta.get("description", ""))
                    if integration_manager.registry.get(baxx_tool).state in (
                        IntegrationState.DISCOVERED,
                        IntegrationState.EVIDENCE_FOUND,
                        IntegrationState.PROPOSED,
                    ):
                        integration_manager.proposal(baxx_tool)
                    integration_manager.approve(baxx_tool, capabilities=caps)
                    integration_manager.registry.mark_integrated(baxx_tool)
            if capability_registry is not None:
                for cap in caps:
                    try:
                        capability_registry.register(cap, baxx_tool, baxx_tool, priority=50)
                    except Exception:
                        pass
            if activation_manager is not None and not activation_manager.is_active(baxx_tool):
                activation_manager.activate_tool(baxx_tool, caps)
            if permission_policy is not None:
                permission_policy.set_tool_policy(baxx_tool, policy, persist=True)

        self.audit.log("permission_grant", baxx_tool, policy, "user_approved_in_ui")
        return {"tool": baxx_tool, "policy": policy, "state": "integrated", "capabilities": caps}

    def revoke_permission(
        self,
        baxx_tool: str,
        activation_manager: Any = None,
        mcp_manager: Any = None,
        permission_policy: Any = None,
    ) -> dict[str, Any]:
        tool_name = baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool
        if permission_policy is not None:
            permission_policy.set_tool_policy(baxx_tool, "deny", persist=True)
        if activation_manager is not None:
            try:
                activation_manager.deactivate(baxx_tool)
            except Exception:
                pass
        if mcp_manager is not None and mcp_manager.get_server(tool_name) is not None:
            cfg = mcp_manager.get_server(tool_name)
            cfg.enabled = False
            mcp_manager.add_server(cfg)
        self.audit.log("permission_revoke", baxx_tool, "deny", "user_revoked_in_ui")
        return {"tool": baxx_tool, "policy": "deny", "active": False}

    def uninstall_tool(
        self,
        baxx_tool: str,
        activation_manager: Any = None,
        mcp_manager: Any = None,
        permission_policy: Any = None,
        capability_registry: Any = None,
        integration_manager: Any = None,
    ) -> bool:
        self.revoke_permission(
            baxx_tool,
            activation_manager=activation_manager,
            mcp_manager=mcp_manager,
            permission_policy=permission_policy,
        )
        tool_name = baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool
        if mcp_manager is not None:
            mcp_manager.remove_server(tool_name)
        if capability_registry is not None and hasattr(capability_registry, "remove_tool_bindings"):
            capability_registry.remove_tool_bindings(baxx_tool)
        if integration_manager is not None and hasattr(integration_manager, "registry"):
            reg = integration_manager.registry
            if hasattr(reg, "remove"):
                reg.remove(baxx_tool)
        if permission_policy is not None and hasattr(permission_policy, "remove_tool_policy"):
            permission_policy.remove_tool_policy(baxx_tool, persist=True)
        manifest = self.load_manifest()
        meta = manifest.pop(baxx_tool, None)
        self.save_manifest(manifest)
        target = (self.install_dir / tool_name).resolve()
        if target.parent == self.install_dir.resolve() and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        self.audit.log("repo_uninstall", baxx_tool, "removed")
        return meta is not None or not target.exists()

    def provision_isolated_env(
        self,
        baxx_tool: str,
        mcp_manager: Any = None,
    ) -> dict[str, Any]:
        """Create a per-tool isolated .venv (post-install opt-in) so third-party deps stay isolated."""
        import subprocess
        import venv

        manifest = self.load_manifest()
        meta = manifest.get(baxx_tool)
        if not meta:
            raise KeyError(f"Installed repo tool {baxx_tool!r} not found.")
        tool_dir = Path(meta["install_path"]).resolve()
        tool_dir.relative_to(self.install_dir.resolve())
        kind = meta.get("detected_kind", "python_library")

        if kind in ("python_library", "mcp_python"):
            venv_dir = tool_dir / ".venv"
            venv.create(venv_dir, with_pip=True)
            vpy = venv_dir / ("Scripts" if sys.platform.startswith("win") else "bin") / ("python.exe" if sys.platform.startswith("win") else "python")
            req_txt = tool_dir / "requirements.txt"
            if req_txt.is_file():
                subprocess.run([str(vpy), "-m", "pip", "install", "--no-input", "-r", str(req_txt)], check=True, cwd=str(tool_dir))
            elif (tool_dir / "pyproject.toml").is_file():
                subprocess.run([str(vpy), "-m", "pip", "install", "--no-input", "--no-build-isolation", "."], check=True, cwd=str(tool_dir))
            if mcp_manager is not None:
                tool_name = meta["tool_name"]
                cfg = mcp_manager.get_server(tool_name)
                if cfg and cfg.command:
                    cfg.command[0] = str(vpy)
                    mcp_manager.add_server(cfg)
                    meta["command"] = list(cfg.command)
                    self.save_manifest(manifest)
            self.audit.log("repo_provision_env", baxx_tool, "ok", "isolated_venv")
            return {"tool": baxx_tool, "env_path": str(venv_dir), "python": str(vpy)}

        if kind == "mcp_node" and (tool_dir / "package.json").is_file():
            subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"], check=True, cwd=str(tool_dir))
            self.audit.log("repo_provision_env", baxx_tool, "ok", "npm_ignore_scripts")
            return {"tool": baxx_tool, "env_path": str(tool_dir / "node_modules")}

        return {"tool": baxx_tool, "env_path": str(tool_dir), "note": "no dependency manifest found"}

    def dry_run_discover(self, baxx_tool: str, mcp_manager: Any) -> dict[str, Any]:
        """Connect temporarily (read-only tools/list) without enabling or granting permission."""
        if mcp_manager is None:
            raise RuntimeError("MCPManager not available.")
        from core.mcp.client import connect_mcp_client

        tool_name = baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool
        cfg = mcp_manager.get_server(tool_name)
        if cfg is None:
            raise KeyError(f"Unknown MCP server: {tool_name!r}")
        was_enabled = cfg.enabled
        client = connect_mcp_client(cfg)
        try:
            tools = client.list_tools()
            mcp_manager._tools_cache[tool_name] = tools
            mcp_manager._save()
            caps = [t.capability for t in tools]
            manifest = self.load_manifest()
            if baxx_tool in manifest and caps:
                manifest[baxx_tool]["proposed_capabilities"] = caps
                self.save_manifest(manifest)
            self.audit.log("repo_dry_run_discover", baxx_tool, "ok", f"{len(tools)} tools discovered")
            return {
                "tool": baxx_tool,
                "discovered_tools": [t.to_dict() for t in tools],
                "capabilities": caps,
                "still_locked": not was_enabled,
            }
        finally:
            client.close()

    def list_tools_status(
        self,
        integration_manager: Any,
        capability_registry: Any,
        activation_manager: Any,
        permission_policy: Any,
    ) -> list[dict[str, Any]]:
        manifest = self.load_manifest()
        records = integration_manager.registry.all() if integration_manager else []
        cap_by_tool: dict[str, list[str]] = {}
        if capability_registry:
            for b in capability_registry.all():
                cap_by_tool.setdefault(b.tool_name, []).append(b.capability)

        seen: set[str] = set()
        out: list[dict[str, Any]] = []

        for rec in sorted(records, key=lambda r: r.name):
            seen.add(rec.name)
            meta = manifest.get(rec.name) or {}
            pol = permission_policy.resolve(rec.name) if permission_policy else "deny"
            active = bool(activation_manager and activation_manager.is_active(rec.name))
            reg_caps = cap_by_tool.get(rec.name, [])
            ev = rec.evidence
            out.append({
                "name": rec.name,
                "version": rec.version or meta.get("version", ""),
                "description": rec.description or meta.get("description", ""),
                "state": rec.state.value,
                "permission": pol,
                "active": active,
                "in_capability_registry": bool(reg_caps),
                "capabilities": reg_caps or list(meta.get("proposed_capabilities") or rec.capabilities or []),
                "repo_url": meta.get("repo_url", ""),
                "installed_from_repo": rec.name in manifest,
                "security_warnings": meta.get("security_warnings", []),
                "uses": ev.total_uses if ev else 0,
                "successes": ev.successful_uses if ev else 0,
                "failures": ev.failed_uses if ev else 0,
            })

        for name, meta in manifest.items():
            if name in seen:
                continue
            pol = permission_policy.resolve(name) if permission_policy else "deny"
            out.append({
                "name": name,
                "version": meta.get("version", ""),
                "description": meta.get("description", ""),
                "state": "proposed",
                "permission": pol,
                "active": False,
                "in_capability_registry": False,
                "capabilities": meta.get("proposed_capabilities", []),
                "repo_url": meta.get("repo_url", ""),
                "installed_from_repo": True,
                "security_warnings": meta.get("security_warnings", []),
                "uses": 0,
                "successes": 0,
                "failures": 0,
            })

        return out
