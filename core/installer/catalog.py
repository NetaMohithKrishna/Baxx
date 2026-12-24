"""Curated directory of pre-vetted open-source Git tools for one-click inspection in Baxx."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from core.config import BASE_DIR

CURATED_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "art",
        "name": "art",
        "title": "ASCII Art Studio",
        "category": "creative",
        "repo_url": "https://github.com/sepandhaghighi/art",
        "description": "Generate stylized ASCII banners, decorations, and text art completely offline.",
        "trust_tier": "offline_ro",
        "tags": ["ascii", "text", "banners", "creative", "offline"],
        "recommended_functions": ["text2art", "decor", "randart"],
    },
    {
        "id": "tabulate",
        "name": "tabulate",
        "title": "Pretty Table Formatter",
        "category": "data",
        "repo_url": "https://github.com/astanin/python-tabulate",
        "description": "Format lists and structured data into clean Markdown, grid, or plain tables.",
        "trust_tier": "offline_ro",
        "tags": ["tables", "csv", "markdown", "formatting", "data"],
        "recommended_functions": ["tabulate"],
    },
    {
        "id": "humanize",
        "name": "humanize",
        "title": "Human-Readable Numbers & Dates",
        "category": "data",
        "repo_url": "https://github.com/python-humanize/humanize",
        "description": "Convert raw file sizes, timestamps, durations, and numbers into readable English.",
        "trust_tier": "offline_ro",
        "tags": ["numbers", "dates", "sizes", "time", "formatting"],
        "recommended_functions": ["naturalsize", "naturaltime", "intword"],
    },
    {
        "id": "markdown",
        "name": "markdown",
        "title": "Markdown to HTML Converter",
        "category": "documents",
        "repo_url": "https://github.com/Python-Markdown/markdown",
        "description": "Convert Markdown documents cleanly into sanitized HTML snippets offline.",
        "trust_tier": "offline_ro",
        "tags": ["markdown", "html", "documents", "writing"],
        "recommended_functions": ["markdown"],
    },
    {
        "id": "qrcode",
        "name": "qrcode",
        "title": "QR Code Generator",
        "category": "creative",
        "repo_url": "https://github.com/lincolnloop/python-qrcode",
        "description": "Create ASCII or image QR codes from links and text without external APIs.",
        "trust_tier": "offline_ro",
        "tags": ["qr", "barcode", "links", "offline"],
        "recommended_functions": ["make"],
    },
    {
        "id": "pypdf",
        "name": "pypdf",
        "title": "PDF Reader & Splitter",
        "category": "documents",
        "repo_url": "https://github.com/py-pdf/pypdf",
        "description": "Read text, page counts, and metadata from PDF files safely in the sandbox.",
        "trust_tier": "workspace_rw",
        "tags": ["pdf", "documents", "study", "tutor", "reading"],
        "recommended_functions": ["PdfReader.extract_text"],
    },
    {
        "id": "markitdown",
        "name": "markitdown",
        "title": "Document to Markdown Converter",
        "category": "documents",
        "repo_url": "https://github.com/microsoft/markitdown",
        "description": "Convert Office files, PDFs, HTML, and text files into clean Markdown for notes or RAG.",
        "trust_tier": "workspace_rw",
        "tags": ["pdf", "docx", "xlsx", "markdown", "rag", "documents"],
        "recommended_functions": ["MarkItDown.convert"],
    },
    {
        "id": "rich",
        "name": "rich",
        "title": "Rich Text & Syntax Formatter",
        "category": "dev",
        "repo_url": "https://github.com/Textualize/rich",
        "description": "Format terminal trees, syntax blocks, and structured reports offline.",
        "trust_tier": "offline_ro",
        "tags": ["formatting", "syntax", "dev", "reports"],
        "recommended_functions": [],
    },
    {
        "id": "yt-dlp",
        "name": "yt-dlp",
        "title": "Media Metadata & Link Inspector",
        "category": "web",
        "repo_url": "https://github.com/yt-dlp/yt-dlp",
        "description": "Fetch video/audio metadata, titles, and captions from public media URLs.",
        "trust_tier": "network",
        "tags": ["video", "audio", "media", "web", "network"],
        "recommended_functions": [],
    },
    {
        "id": "sympy",
        "name": "sympy",
        "title": "Symbolic Math & CAS Engine",
        "category": "data",
        "repo_url": "https://github.com/sympy/sympy",
        "description": "Computer algebra system for equations, calculus, matrices, and simplification.",
        "trust_tier": "offline_ro",
        "trust_label": "Offline & Read-Only",
        "tags": ["math", "sympy", "calculus", "algebra", "equations", "matrix", "data"],
        "recommended_functions": [],
    },
)

MCP_SERVER_PACKS: tuple[dict[str, Any], ...] = (
    {
        "id": "math_solver",
        "name": "math_solver",
        "title": "Symbolic Math & Calculus (SymPy MCP)",
        "category": "math",
        "kind": "local_python",
        "script": "tools/mcp_servers/math_solver_mcp.py",
        "repo_url": "https://github.com/sympy/sympy",
        "description": "Exact symbolic equation solving, derivatives, integrals, series, and matrix linear algebra.",
        "trust_tier": "offline_ro",
        "trust_label": "Offline & Read-Only",
        "allow_network": False,
        "tags": ["math", "sympy", "calculus", "algebra", "equations", "matrix", "mcp"],
        "tools_preview": ["solve_equation", "differentiate", "integrate_expr", "simplify_expr", "matrix_calc"],
    },
    {
        "id": "sqlite_db",
        "name": "sqlite_db",
        "title": "SQLite Database & Insertion MCP",
        "category": "database",
        "kind": "local_python",
        "script": "tools/mcp_servers/sqlite_db_mcp.py",
        "rw_subpath": "data/databases",
        "repo_url": "https://github.com/sqlite/sqlite",
        "description": "Create tables, insert rows safely, inspect schemas, and run parameterized SQL inside data/databases/.",
        "trust_tier": "workspace",
        "trust_label": "Scoped Database Dir (data/databases)",
        "allow_network": False,
        "tags": ["sql", "sqlite", "database", "insert", "query", "tables", "data", "mcp"],
        "tools_preview": ["list_databases", "create_table", "list_tables", "describe_table", "insert_rows", "query_sql"],
    },
    {
        "id": "code_intel",
        "name": "code_intel",
        "title": "Code Knowledge & Git Inspector MCP",
        "category": "code",
        "kind": "local_python",
        "script": "tools/mcp_servers/code_intel_mcp.py",
        "ro_subpath": ".",
        "repo_url": "https://github.com/modelcontextprotocol/servers",
        "description": "Inspect AST symbols, search repository code, map project files, pack repo context, and read git status/history safely.",
        "trust_tier": "offline_ro",
        "trust_label": "Offline & Read-Only",
        "allow_network": False,
        "tags": ["code", "ast", "symbols", "git", "search", "repo", "pack", "dev", "mcp"],
        "tools_preview": ["repo_map", "search_code", "inspect_symbols", "git_summary", "pack_repo"],
    },
    {
        "id": "github",
        "name": "github",
        "title": "GitHub Repos, Issues & PRs MCP",
        "category": "code",
        "kind": "local_python",
        "script": "tools/mcp_servers/github_mcp.py",
        "repo_url": "https://github.com/github/github-mcp-server",
        "description": "Search GitHub repos, browse files, inspect issues/PR diffs, and create issues using optional SecretVault 'github' credentials.",
        "trust_tier": "network",
        "trust_label": "Needs Internet Access",
        "allow_network": True,
        "vault_env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "vault://github"},
        "tags": ["github", "git", "repos", "issues", "pull-requests", "code", "mcp"],
        "tools_preview": [
            "search_repos", "get_repo", "list_repo_files", "get_file_content",
            "list_issues_prs", "get_pr_or_issue", "create_issue",
        ],
    },
    {
        "id": "mcp_filesystem_npx",
        "name": "mcp_filesystem_npx",
        "title": "Official MCP Filesystem Server (npx, pinned offline)",
        "category": "code",
        "kind": "npx",
        "package": "@modelcontextprotocol/server-filesystem@2.5.0",
        "ro_subpath": "docs",
        "repo_url": "https://github.com/modelcontextprotocol/servers",
        "description": "Upstream Node MCP server for pinned offline read-only docs inspection via npx (prefer built-in code_intel).",
        "trust_tier": "offline",
        "trust_label": "Offline Only (pinned npx --offline)",
        "allow_network": False,
        "tags": ["mcp", "npx", "filesystem", "files", "docs", "official"],
        "tools_preview": ["read_file", "list_directory", "search_files"],
    },
    {
        "id": "mcp_sqlite_npx",
        "name": "mcp_sqlite_npx",
        "title": "Community MCP SQLite Server (npx)",
        "category": "database",
        "kind": "npx",
        "package": "mcp-sqlite",
        "bin_name": "mcp-sqlite-server",
        "rw_subpath": "data/databases",
        "db_file": "data/databases/workspace.db",
        "repo_url": "https://github.com/modelcontextprotocol/servers-archived",
        "description": "Community Node SQLite MCP preset scoped to data/databases/workspace.db via npx.",
        "trust_tier": "network",
        "trust_label": "Needs Internet Access (npx)",
        "allow_network": True,
        "tags": ["mcp", "npx", "sqlite", "sql", "database"],
        "tools_preview": ["read_query", "write_query", "create_table", "list_tables"],
    },
    {
        "id": "mcp_memory_npx",
        "name": "mcp_memory_npx",
        "title": "Knowledge Graph Memory MCP (Official npx)",
        "category": "data",
        "kind": "npx",
        "package": "@modelcontextprotocol/server-memory",
        "omit_path_arg": True,
        "repo_url": "https://github.com/modelcontextprotocol/servers",
        "description": "Official local entity-relation knowledge graph MCP server (runs lazily on demand).",
        "trust_tier": "network",
        "trust_label": "Needs Internet Access (npx)",
        "allow_network": True,
        "tags": ["mcp", "npx", "memory", "graph", "knowledge", "official"],
        "tools_preview": ["create_entities", "create_relations", "search_nodes", "read_graph"],
    },
    {
        "id": "mcp_sequential_npx",
        "name": "mcp_sequential_npx",
        "title": "Sequential Thinking MCP (Official npx)",
        "category": "dev",
        "kind": "npx",
        "package": "@modelcontextprotocol/server-sequential-thinking",
        "omit_path_arg": True,
        "repo_url": "https://github.com/modelcontextprotocol/servers",
        "description": "Structured step-by-step problem decomposition and revision MCP server.",
        "trust_tier": "network",
        "trust_label": "Needs Internet Access (npx)",
        "allow_network": True,
        "tags": ["mcp", "npx", "reasoning", "thinking", "planner", "official"],
        "tools_preview": ["sequentialthinking"],
    },
    {
        "id": "mcp_slack_npx",
        "name": "mcp_slack_npx",
        "title": "Slack Workspace MCP (npx + Vault Token)",
        "category": "dev",
        "kind": "npx",
        "package": "@modelcontextprotocol/server-slack",
        "omit_path_arg": True,
        "repo_url": "https://github.com/modelcontextprotocol/servers-archived",
        "description": "Read/post Slack channels & threads via encrypted SecretVault 'slack' bot token (ToolGate ask-gated).",
        "trust_tier": "network",
        "trust_label": "Needs Internet + Vault Token",
        "allow_network": True,
        "vault_env": {"SLACK_BOT_TOKEN": "vault://slack"},
        "tags": ["mcp", "npx", "slack", "communication", "chat", "messaging"],
        "tools_preview": ["slack_list_channels", "slack_post_message", "slack_get_channel_history"],
    },
)


def _filter_items(items: Sequence[dict[str, Any]], query: str = "", category: str = "") -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    cat = (category or "").strip().lower()
    out: list[dict[str, Any]] = []
    for item in items:
        if cat and cat != "all" and item["category"].lower() != cat:
            continue
        if q:
            hay = " ".join([
                item["name"],
                item["title"],
                item["description"],
                item["category"],
                " ".join(item.get("tags") or ()),
                " ".join(item.get("tools_preview") or ()),
            ]).lower()
            if q not in hay:
                continue
        out.append(dict(item))
    return out


def search_catalog(query: str = "", category: str = "") -> list[dict[str, Any]]:
    """Filter curated open-source tools by keyword and optional category."""
    return _filter_items(CURATED_CATALOG, query=query, category=category)


def search_mcp_packs(query: str = "", category: str = "") -> list[dict[str, Any]]:
    """Filter ready-to-connect MCP server presets by keyword and category."""
    return _filter_items(MCP_SERVER_PACKS, query=query, category=category)


def get_catalog_entry(entry_id: str) -> dict[str, Any] | None:
    target = (entry_id or "").strip().lower()
    for item in CURATED_CATALOG:
        if item["id"].lower() == target or item["name"].lower() == target:
            return dict(item)
    return None


def get_mcp_pack(pack_id: str) -> dict[str, Any] | None:
    target = (pack_id or "").strip().lower()
    for item in MCP_SERVER_PACKS:
        if item["id"].lower() == target or item["name"].lower() == target:
            return dict(item)
    return None


def _build_pack_config(
    pack: dict[str, Any],
    root: Path,
    *,
    enabled: bool,
    cache_dir: Path | None = None,
    data_root: Path | None = None,
) -> Any:
    from core.mcp.models import MCPServerConfig

    ro_paths: list[str] = []
    rw_paths: list[str] = []
    rw_root = Path(data_root).resolve() if data_root is not None else root
    if pack.get("ro_subpath"):
        ro_dir = (root / str(pack["ro_subpath"])).resolve()
        ro_paths.append(str(ro_dir))
    rw_dir: Path | None = None
    if pack.get("rw_subpath"):
        sub = str(pack["rw_subpath"])
        if data_root is not None and sub.startswith("data/"):
            sub = sub[len("data/"):]
        rw_dir = (rw_root / sub).resolve()
        rw_dir.mkdir(parents=True, exist_ok=True)
        try:
            rw_dir.chmod(0o700)
        except OSError:
            pass
        rw_paths.append(str(rw_dir))

    kind = pack.get("kind", "local_python")
    child_env: dict[str, str] = {}
    timeout = 30.0
    if kind == "local_python":
        script_path = (root / str(pack["script"])).resolve()
        if not script_path.is_file():
            raise FileNotFoundError(f"MCP server script not found: {script_path}")
        command = [sys.executable, str(script_path)]
        if pack.get("name") == "sqlite_db" and rw_dir is not None and data_root is not None:
            child_env["BAXX_DB_DIR"] = str(rw_dir)
    elif kind == "npx":
        npx_bin = shutil.which("npx")
        if not npx_bin:
            raise ValueError("npx is not installed on this machine; Node.js/npm is required for npx MCP packs.")
        db_rel = str(pack.get("db_file") or "").strip()
        if db_rel:
            if data_root is not None and db_rel.startswith("data/"):
                db_rel = db_rel[len("data/"):]
            db_path = (rw_root / db_rel).resolve()
            db_path.parent.mkdir(parents=True, exist_ok=True)
            if not db_path.exists():
                db_path.touch()
            try:
                db_path.chmod(0o600)
            except OSError:
                pass
            target_arg = str(db_path)
        else:
            target_arg = str((root / str(pack.get("ro_subpath") or ".")).resolve())
        pkg = str(pack["package"])
        bin_name = str(pack.get("bin_name") or "").strip()
        npx_flag = "--offline" if not pack.get("allow_network", False) else "-y"
        if pack.get("omit_path_arg"):
            command = [npx_bin, npx_flag, "--package", pkg, bin_name] if bin_name else [npx_bin, npx_flag, pkg]
        elif bin_name:
            command = [npx_bin, npx_flag, "--package", pkg, bin_name, target_arg]
        else:
            command = [npx_bin, npx_flag, pkg, target_arg]
        npm_cache = (cache_dir or Path(os.environ.get("BAXX_NPM_CACHE") or (Path(tempfile.gettempdir()) / "baxx_npm_cache"))).resolve()
        npm_cache.mkdir(parents=True, exist_ok=True)
        try:
            npm_cache.chmod(0o700)
        except OSError:
            pass
        rw_paths.append(str(npm_cache))
        child_env = {"HOME": "/home/baxx", "npm_config_cache": str(npm_cache)}
        timeout = 90.0
    else:
        raise ValueError(f"Unsupported MCP pack kind: {kind!r}")

    return MCPServerConfig(
        name=str(pack["name"]),
        transport="stdio",
        command=command,
        env=child_env,
        vault_env={str(k): str(v) for k, v in (pack.get("vault_env") or {}).items()},
        enabled=enabled,
        timeout=timeout,
        description=str(pack["description"]),
        allow_network=bool(pack.get("allow_network", False)),
        ro_paths=ro_paths,
        rw_paths=rw_paths,
    )


def check_npx_offline_cache(package: str, cache_dir: Path | None = None) -> tuple[bool, str]:
    """Check whether a pinned npx package exists in the local npm cache.

    Returns `(present, message_or_hint)` so offline `--offline` MCP packs fail
    loudly with an explicit setup command instead of looking like a silent hang.
    """
    pkg_raw = str(package or "").strip()
    # Strip trailing @version (handling scoped @scope/name@version)
    if pkg_raw.startswith("@"):
        parts = pkg_raw.split("@")
        pkg_name = f"@{parts[1]}" if len(parts) >= 2 else pkg_raw
    else:
        pkg_name = pkg_raw.split("@", 1)[0]

    candidates: list[Path] = []
    if cache_dir is not None:
        candidates.append(Path(cache_dir))
    env_cache = os.environ.get("BAXX_NPM_CACHE")
    if env_cache:
        candidates.append(Path(env_cache))
    candidates.append(Path(tempfile.gettempdir()) / "baxx_npm_cache")
    candidates.append(Path.home() / ".npm")

    for base in candidates:
        npx_dir = base / "_npx"
        if not npx_dir.is_dir():
            continue
        try:
            for entry in npx_dir.iterdir():
                pkg_json = entry / "node_modules" / pkg_name / "package.json"
                if pkg_json.is_file():
                    return True, str(pkg_json)
        except OSError:
            continue

    target_cache = str(candidates[0].resolve())
    hint = (
        f"Offline npx package {pkg_raw!r} is not cached in {target_cache}. "
        f"Pre-populate it once with: npm --cache {target_cache} exec -- {pkg_raw} --help "
        "(or use the built-in offline `code_intel` MCP server instead)."
    )
    return False, hint


def install_mcp_pack(
    pack_id: str,
    *,
    mcp_manager: Any,
    integration_manager: Any = None,
    capability_registry: Any = None,
    activation_manager: Any = None,
    permission_policy: Any = None,
    repo_installer: Any = None,
    base_dir: Path | None = None,
    data_root: Path | None = None,
    auto_approve: bool = False,
    discover: bool = True,
    human_confirmed: bool = True,
) -> dict[str, Any]:
    """Register a ready-to-connect MCP server pack cleanly (locked by default)."""
    from .guard import assert_human_install_allowed

    assert_human_install_allowed("mcp_pack_install", human_confirmed=human_confirmed)
    pack = get_mcp_pack(pack_id)
    if not pack:
        raise KeyError(f"Unknown MCP pack: {pack_id!r}")
    if mcp_manager is None:
        raise RuntimeError("MCPManager is required to install MCP packs.")

    if pack.get("kind") == "npx" and not pack.get("allow_network", False):
        from core.category_loader import validate_pack_with_category

        validate_pack_with_category(pack)

    root = Path(base_dir).resolve() if base_dir is not None else BASE_DIR
    baxx_tool = f"mcp:{pack['name']}"
    local_sync = pack.get("kind") == "local_python" and discover

    cfg = _build_pack_config(
        pack,
        root,
        enabled=bool(auto_approve or local_sync),
        cache_dir=(root / "npm_cache") if base_dir is not None else None,
        data_root=data_root,
    )
    mcp_manager.add_server(cfg)

    discovered_names: list[str] = []
    caps: list[str] = [f"mcp:{pack['name']}:{t}" for t in pack.get("tools_preview") or ()]

    if local_sync:
        specs = mcp_manager.sync_server(
            pack["name"],
            integration_manager=integration_manager,
            capability_registry=capability_registry,
            activation_manager=activation_manager,
            auto_approve=auto_approve,
        )
        discovered_names = [s.name for s in specs]
        caps = [s.capability for s in specs] or caps
        if not auto_approve:
            cfg.enabled = False
            mcp_manager.add_server(cfg)
    elif integration_manager is not None:
        if not integration_manager.is_integrated(baxx_tool):
            rec = integration_manager.registry.get(baxx_tool)
            if rec is None:
                integration_manager.discover(baxx_tool, description=pack["description"])
            integration_manager.proposal(baxx_tool)
            if auto_approve:
                integration_manager.approve(baxx_tool, capabilities=caps)
                integration_manager.registry.mark_integrated(baxx_tool)

    if auto_approve and permission_policy is not None:
        mcp_manager.approve_server(
            pack["name"],
            policy="allow",
            integration_manager=integration_manager,
            capability_registry=capability_registry,
            activation_manager=activation_manager,
            permission_policy=permission_policy,
        )
    elif permission_policy is not None:
        permission_policy.set_tool_policy(baxx_tool, "deny", persist=True)

    if repo_installer is not None:
        manifest = repo_installer.load_manifest()
        manifest[baxx_tool] = {
            "tool_name": pack["name"],
            "baxx_tool": baxx_tool,
            "description": pack["description"],
            "repo_url": pack.get("repo_url", ""),
            "detected_kind": "mcp_server",
            "trust_tier": pack.get("trust_tier", "offline_ro"),
            "trust_label": pack.get("trust_label", "Offline & Read-Only"),
            "proposed_capabilities": caps,
            "smoke_test_ok": bool(discovered_names) if local_sync else None,
        }
        repo_installer.save_manifest(manifest)

    offline_cache_ready: bool | None = None
    offline_cache_hint = ""
    if pack.get("kind") == "npx" and not pack.get("allow_network", False):
        cache_dir = (root / "npm_cache") if base_dir is not None else None
        offline_cache_ready, info = check_npx_offline_cache(str(pack.get("package") or ""), cache_dir=cache_dir)
        if not offline_cache_ready:
            offline_cache_hint = info

    return {
        "pack_id": pack["id"],
        "tool": baxx_tool,
        "state": "integrated" if auto_approve else "proposed",
        "policy": "allow" if auto_approve else "deny",
        "discovered_tools": discovered_names or list(pack.get("tools_preview") or ()),
        "capabilities": caps,
        "trust_tier": pack.get("trust_tier", "offline_ro"),
        "trust_label": pack.get("trust_label", "Offline & Read-Only"),
        "offline_cache_ready": offline_cache_ready,
        "offline_cache_hint": offline_cache_hint,
    }
