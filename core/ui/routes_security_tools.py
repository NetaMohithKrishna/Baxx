"""Extracted Vault, Web API, Tool Installer, Catalog, Audit, and Setup Wizard UI routes."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import os
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from core.installer import (
    get_catalog_entry,
    install_mcp_pack,
    search_catalog,
    search_mcp_packs,
)


def handle_security_tools_get(handler: Any, app: Any, path: str) -> bool:
    """Handle GET requests for tools, audit events, catalog, setup status, and SecretVault."""
    if path == "/api/tools":
        from core.mcp.client import is_bwrap_available

        tools = app.installer.list_tools_status(
            integration_manager=app.im,
            capability_registry=app.cr,
            activation_manager=app.am,
            permission_policy=app.pol,
        )
        handler._send_json({
            "gate_mode": getattr(app.gate, "mode", "enforce"),
            "default_policy": getattr(app.pol, "default_policy", "deny"),
            "sandbox_mode": os.environ.get("BAXX_MCP_SANDBOX", "auto"),
            "bwrap_active": is_bwrap_available(),
            "tools": tools,
        })
        return True

    if path == "/api/audit":
        handler._send_json({"events": app.read_audit_tail(50)})
        return True

    if path == "/api/catalog":
        qs = parse_qs(urlparse(handler.path).query)
        q = (qs.get("q") or [""])[0]
        category = (qs.get("category") or [""])[0]
        handler._send_json({
            "entries": search_catalog(query=q, category=category),
            "packs": search_mcp_packs(query=q, category=category),
        })
        return True

    if path == "/api/setup/status":
        from core.setup_wizard import setup_status

        rt = getattr(app.baxx, "runtime", None) if app.baxx else None
        handler._send_json(setup_status(runtime=rt))
        return True

    if path == "/api/vault":
        sv = app.secret_vault
        st = sv.status()
        entries = sv.list_entries() if st["unlocked"] else []
        handler._send_json({"ok": True, "status": st, "entries": entries})
        return True

    return False


def handle_security_tools_post(handler: Any, app: Any, path: str, data: dict[str, Any]) -> bool:
    """Handle POST requests for repo/catalog/tool permissions, setup wizard, vault, and Web APIs."""
    if path == "/api/repo/fetch-url":
        catalog_id = str(data.get("catalog_id") or "").strip()
        repo_url = str(data.get("url") or "").strip()
        entry = None
        if catalog_id and not repo_url:
            entry = get_catalog_entry(catalog_id)
            if entry is None:
                handler._send_json({"error": f"Unknown catalog item: {catalog_id!r}"}, HTTPStatus.BAD_REQUEST)
                return True
            repo_url = entry["repo_url"]
        if not repo_url:
            handler._send_json({"error": "Please provide a GitHub repository URL or catalog_id."}, HTTPStatus.BAD_REQUEST)
            return True
        proposal = app.installer.inspect_github_repo(repo_url)
        payload: dict[str, Any] = {"proposal": proposal.to_dict()}
        if entry:
            payload["catalog_entry"] = entry
        handler._send_json(payload)
        return True

    if path == "/api/repo/verify-install":
        staging_id = str(data.get("staging_id") or "")
        res = app.installer.verify_and_install(
            staging_id=staging_id,
            verified=data,
            integration_manager=app.im,
            mcp_manager=app.mcp,
            permission_policy=app.pol,
            human_confirmed=True,
        )
        handler._send_json(res)
        return True

    if path == "/api/repo/cancel":
        ok = app.installer.discard_staging(str(data.get("staging_id") or ""))
        handler._send_json({"cancelled": ok})
        return True

    if path == "/api/catalog/install-mcp":
        pack_id = str(data.get("pack_id") or "").strip()
        res = install_mcp_pack(
            pack_id,
            mcp_manager=app.mcp,
            integration_manager=app.im,
            capability_registry=app.cr,
            activation_manager=app.am,
            permission_policy=app.pol,
            repo_installer=app.installer,
            data_root=app.account_paths.root,
            auto_approve=False,
            human_confirmed=True,
        )
        handler._send_json(res)
        return True

    if path == "/api/tools/approve":
        tool = str(data.get("tool") or "").strip()
        policy = str(data.get("policy") or "ask").strip().lower()
        optional_caps = {
            "obsidian": ["obsidian_read", "obsidian_write", "obsidian_list"],
            "rag": ["rag_query", "rag_index"],
            "coding_agent": ["coding_agent"],
        }
        if tool in optional_caps and app.im is not None and not app.im.is_integrated(tool):
            caps = optional_caps[tool]
            if app.im.registry.get(tool) is None:
                app.im.discover(tool, description=f"Built-in {tool} tool")
            app.im.proposal(tool)
            app.im.approve(tool, capabilities=caps)
            app.im.registry.mark_integrated(tool)
            if app.cr is not None:
                for cap in caps:
                    try:
                        app.cr.register(capability=cap, tool_name=tool, resource_name=tool, priority=100)
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                        logger.debug("Fallback skipped in core/ui/routes_security_tools.py: %s", exc)
            if app.am is not None and not app.am.is_active(tool):
                app.am.activate_tool(tool, caps)
        res = app.installer.grant_permission(
            baxx_tool=tool,
            policy=policy,
            integration_manager=app.im,
            capability_registry=app.cr,
            activation_manager=app.am,
            mcp_manager=app.mcp,
            permission_policy=app.pol,
        )
        if tool in optional_caps and app.pol is not None:
            for cap in optional_caps[tool]:
                app.pol.capabilities[cap] = policy
            app.pol.save()
        app.notify_change()
        handler._send_json(res)
        return True

    if path in ("/api/tools/deny", "/api/tools/revoke"):
        tool = str(data.get("tool") or "").strip()
        res = app.installer.revoke_permission(
            baxx_tool=tool,
            activation_manager=app.am,
            mcp_manager=app.mcp,
            permission_policy=app.pol,
        )
        if app.pol is not None:
            for cap in ("rag_query", "rag_index", "obsidian_read", "obsidian_write", "obsidian_list", "coding_agent"):
                if cap.startswith(tool + "_") or (tool == "coding_agent" and cap == "coding_agent"):
                    app.pol.capabilities[cap] = "deny"
            app.pol.save()
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/tools/activate":
        tool = str(data.get("tool") or "").strip()
        want_active = bool(data.get("active", True))
        if want_active:
            if app.im and not app.im.is_integrated(tool):
                handler._send_json(
                    {"error": f"{tool} is waiting for permission / integration first."},
                    HTTPStatus.FORBIDDEN,
                )
                return True
            caps = [b.capability for b in app.cr.all() if b.tool_name == tool] if app.cr else None
            out = app.ensure_tool_usable(tool, caps)
            handler._send_json(out, HTTPStatus.OK if out.get("ok") else HTTPStatus.SERVICE_UNAVAILABLE)
        else:
            r = app.am.deactivate(tool)
            handler._send_json({"ok": r.success, "state": r.state.value, "message": r.message})
        return True

    if path == "/api/tools/test":
        tool = str(data.get("tool") or "").strip()
        res = app.installer.dry_run_discover(baxx_tool=tool, mcp_manager=app.mcp)
        handler._send_json(res)
        return True

    if path in ("/api/tools/provision-env", "/api/tools/provision"):
        tool = str(data.get("tool") or "").strip()
        res = app.installer.provision_isolated_env(baxx_tool=tool, mcp_manager=app.mcp)
        handler._send_json(res)
        return True

    if path == "/api/tools/smoke-test":
        tool = str(data.get("tool") or "").strip()
        res = app.installer.smoke_test_tool(baxx_tool=tool, mcp_manager=app.mcp)
        handler._send_json(res)
        return True

    if path == "/api/tools/uninstall":
        tool = str(data.get("tool") or "").strip()
        removed = app.installer.uninstall_tool(
            baxx_tool=tool,
            activation_manager=app.am,
            mcp_manager=app.mcp,
            permission_policy=app.pol,
            capability_registry=app.cr,
            integration_manager=app.im,
        )
        handler._send_json({"removed": removed, "tool": tool})
        return True

    if path == "/api/setup/download-model":
        from core.setup_wizard import download_recommended_model

        model_id = str(data.get("model_id") or "").strip() or None
        res = download_recommended_model(model_id=model_id)
        rt = getattr(app.baxx, "runtime", None)
        if rt is not None and res.get("path"):
            rt.model_path = Path(res["path"])
        handler._send_json(res)
        return True

    if path == "/api/setup/install-engine":
        from core.setup_wizard import download_llama_server

        res = download_llama_server()
        rt = getattr(app.baxx, "runtime", None)
        if rt is not None and res.get("path"):
            rt.server_path = str(res["path"])
        handler._send_json(res)
        return True

    if path == "/api/setup/privacy":
        from core.setup_wizard import set_privacy_level

        level = str(data.get("privacy_level") or "").strip()
        res = set_privacy_level(level)
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/vault/init":
        st = app.secret_vault.init_vault(str(data.get("passphrase") or ""))
        sync_res = app.browser_manager.sync_ui_cookies_to_vault()
        from core.trace_store import emit_trace_step

        emit_trace_step("vault", "core/vault.py:SecretVault.init_vault", "Initialized encrypted SecretVault")
        app.notify_change()
        handler._send_json({
            "ok": True,
            "status": st,
            "entries": app.secret_vault.list_entries(),
            "browser_sync": sync_res,
        })
        return True

    if path == "/api/vault/unlock":
        st = app.secret_vault.unlock(str(data.get("passphrase") or ""))
        sync_res = app.browser_manager.sync_ui_cookies_to_vault()
        restore_res = app.browser_manager.restore_vault_cookies_to_ui()
        from core.trace_store import emit_trace_step

        emit_trace_step("vault", "core/vault.py:SecretVault.unlock", "Unlocked SecretVault & synced browser cookies")
        app.notify_change()
        handler._send_json({
            "ok": True,
            "status": st,
            "entries": app.secret_vault.list_entries(),
            "browser_sync": sync_res,
            "browser_restore": restore_res,
        })
        return True

    if path == "/api/vault/lock":
        if app.secret_vault.is_unlocked():
            app.browser_manager.sync_ui_cookies_to_vault()
        app.secret_vault.lock()
        app.browser_manager._wipe_transient_state()
        if app.mcp is not None:
            app.mcp.disconnect_vault_servers()
        from core.trace_store import emit_trace_step

        emit_trace_step("vault", "core/vault.py:SecretVault.lock", "Locked SecretVault & wiped transient browser state")
        app.notify_change()
        handler._send_json({"ok": True, "status": app.secret_vault.status(), "entries": []})
        return True

    if path == "/api/vault/reset":
        if str(data.get("confirm") or "").strip() != "RESET_VAULT":
            raise ValueError("Reset requires explicit confirmation ('RESET_VAULT').")
        st = app.secret_vault.reset_vault()
        app.browser_manager._wipe_transient_state()
        if app.mcp is not None:
            app.mcp.disconnect_vault_servers()
        from core.trace_store import emit_trace_step

        emit_trace_step("vault", "core/vault.py:SecretVault.reset_vault", "Reset SecretVault")
        app.notify_change()
        handler._send_json({"ok": True, "status": st, "entries": []})
        return True

    if path == "/api/vault/entry":
        name = str(data.get("name") or "").strip()
        kind = str(data.get("kind") or "secret").strip().lower()
        url = str(data.get("url") or "").strip()
        username = str(data.get("username") or "").strip()
        notes = str(data.get("notes") or "").strip()
        pinned = data.get("pinned_hosts") if isinstance(data.get("pinned_hosts"), list) else None
        secret_fields: dict[str, Any] = {}
        if kind == "api_key":
            key_val = str(data.get("api_key") or data.get("value") or "").strip()
            if not key_val:
                raise ValueError("API key value cannot be empty.")
            secret_fields = {"api_key": key_val}
        elif kind == "login":
            pwd = str(data.get("password") or data.get("value") or "")
            if not pwd:
                raise ValueError("Password cannot be empty.")
            secret_fields = {"password": pwd}
        else:
            val = str(data.get("value") or "")
            if not val:
                raise ValueError("Secret value cannot be empty.")
            secret_fields = {"value": val}
        meta = app.secret_vault.set_entry(
            name,
            kind,
            secret_fields,
            url=url,
            pinned_hosts=pinned,
            username=username,
            notes=notes,
        )
        linked_api = app.web_api_manager.link_vault_api(name, url=url) if kind == "api_key" else None
        from core.trace_store import emit_trace_step

        emit_trace_step("vault", "core/vault.py:SecretVault.set_entry", f"Saved {kind} entry {meta.get('handle')}")
        handler._send_json({
            "ok": True,
            "entry": meta,
            "entries": app.secret_vault.list_entries(),
            "linked_api": linked_api,
        })
        return True

    if path == "/api/vault/delete":
        target_name = str(data.get("name") or "")
        deleted = app.secret_vault.delete_entry(target_name)
        from core.trace_store import emit_trace_step

        emit_trace_step("vault", "core/vault.py:SecretVault.delete_entry", f"Deleted entry {target_name!r} -> {deleted}")
        handler._send_json({"ok": True, "deleted": deleted, "entries": app.secret_vault.list_entries()})
        return True

    if path == "/api/vault/reveal":
        sec = app.secret_vault.get_secret_internal(str(data.get("name") or ""))
        kind = sec.get("kind") or "secret"
        fields = sec.get("secret_fields") or {}
        if kind == "browser_state":
            cookies = (fields.get("storage_state") or {}).get("cookies") or []
            domains: dict[str, int] = {}
            for c in cookies:
                if isinstance(c, dict):
                    d = str(c.get("domain") or "").lstrip(".").lower() or "(unknown)"
                    domains[d] = domains.get(d, 0) + 1
            handler._send_json({
                "ok": True,
                "name": sec["name"],
                "kind": kind,
                "cookie_count": len(cookies),
                "domains": dict(sorted(domains.items())),
            })
            return True
        secret_val = str(
            fields.get("password")
            or fields.get("api_key")
            or fields.get("token")
            or fields.get("value")
            or ""
        )
        handler._send_json({
            "ok": True,
            "name": sec["name"],
            "kind": kind,
            "username": sec.get("username", ""),
            "url": sec.get("url", ""),
            "secret": secret_val,
        })
        return True

    if path == "/api/vault/sync-obsidian":
        msg = app.secret_vault.sync_obsidian_index()
        handler._send_json({"ok": True, "message": msg})
        return True

    if path == "/api/web-apis/toggle":
        res = app.web_api_manager.set_enabled(str(data.get("name") or ""), bool(data.get("enabled", True)))
        from core.trace_store import emit_trace_step

        emit_trace_step("web_api", "core/apis.py:WebAPIManager.set_enabled", f"Toggled API {res.get('name')} -> enabled={res.get('enabled')}")
        app.notify_change()
        handler._send_json({"ok": True, "api": res})
        return True

    if path == "/api/web-apis/test":
        res = app.web_api_manager.test_api(str(data.get("name") or ""))
        from core.trace_store import emit_trace_step

        emit_trace_step(
            "web_api",
            "core/apis.py:WebAPIManager.test_api",
            f"Tested Web API {data.get('name')} -> ok={res.get('ok')}",
            details={"ok": res.get("ok"), "status": res.get("status")},
        )
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/web-apis/register":
        res = app.web_api_manager.register_api(
            str(data.get("name") or ""),
            str(data.get("base_url") or ""),
            auth_type=str(data.get("auth_type") or "none"),
            auth_param=str(data.get("auth_param") or ""),
            vault_entry=str(data.get("vault_entry") or ""),
            api_key_env=str(data.get("api_key_env") or ""),
            description=str(data.get("description") or ""),
        )
        app.notify_change()
        handler._send_json({"ok": True, "api": res})
        return True

    return False
