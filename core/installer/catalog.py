"""Curated catalog lookup, filtering, offline npx cache check, and MCP pack installer."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from core.config import BASE_DIR
from core.installer.catalog_data import CURATED_CATALOG, MCP_SERVER_PACKS

logger = logging.getLogger(__name__)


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
