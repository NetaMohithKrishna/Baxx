"""MCP server, repo pack, Web API, and isolated browser slash commands."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.output import emit

logger = logging.getLogger(__name__)
from .gates import _check_gate
from .vault import _get_vault_stack

def _cmd_mcp(baxx, rest: str):
    import shlex
    from core.mcp import MCPManager, MCPServerConfig

    mgr: MCPManager | None = getattr(baxx, "mcp_manager", None)
    if mgr is None:
        mgr = MCPManager(secret_vault=_get_vault_stack(baxx))
        baxx.mcp_manager = mgr
    elif getattr(mgr, "secret_vault", None) is None:
        mgr.secret_vault = getattr(baxx, "secret_vault", None)

    text = (rest or "").strip()
    parts = text.split(maxsplit=1) if text else ["list"]
    action = parts[0].lower()
    arg_str = parts[1].strip() if len(parts) > 1 else ""

    emit()
    emit("=== MCP SERVERS & TOOLS ===")
    if action in ("list", "ls", "status"):
        servers = mgr.list_servers()
        if not servers:
            emit("  No MCP servers configured.")
            emit("  Add one with: /mcp add <name> <command...>")
            emit("            or: /mcp add-http <name> <url>")
            emit("            or: /mcp import <mcp_config.json>")
        for s in servers:
            conn = "connected" if mgr.is_connected(s.name) else "disconnected"
            tcount = len(mgr.all_tools(s.name))
            target = " ".join(s.command) if s.transport == "stdio" else s.url
            emit(
                f"  • {s.name:<16s} transport={s.transport:<5s} "
                f"state={conn:<12s} tools={tcount:<3d} target={target}"
            )
    elif action == "add":
        tokens = shlex.split(arg_str) if arg_str else []
        if len(tokens) < 2:
            emit("Usage: /mcp add <name> <command...>")
            emit()
            return
        name, cmd = tokens[0], tokens[1:]
        mgr.add_server(MCPServerConfig(name=name, transport="stdio", command=cmd))
        emit(f"  Added MCP stdio server {name!r}: {' '.join(cmd)}")
        try:
            tools = mgr.sync_server(
                name,
                integration_manager=getattr(baxx, "integration_manager", None),
                capability_registry=getattr(baxx, "capability_registry", None),
                activation_manager=getattr(baxx, "activation_manager", None),
                auto_approve=False,
            )
            emit(f"  Discovered {len(tools)} tool(s) (state=PROPOSED).")
            emit(f"  Run '/mcp approve {name} [allow|ask]' to authorize execution.")
        except Exception as exc:
            emit(f"  Saved config (connect later with '/mcp connect {name}'): {exc}")
    elif action == "add-http":
        tokens = shlex.split(arg_str) if arg_str else []
        if len(tokens) != 2:
            emit("Usage: /mcp add-http <name> <url>")
            emit()
            return
        name, url = tokens
        mgr.add_server(MCPServerConfig(name=name, transport="http", url=url))
        emit(f"  Added MCP HTTP server {name!r}: {url}")
        try:
            tools = mgr.sync_server(
                name,
                integration_manager=getattr(baxx, "integration_manager", None),
                capability_registry=getattr(baxx, "capability_registry", None),
                activation_manager=getattr(baxx, "activation_manager", None),
                auto_approve=False,
            )
            emit(f"  Discovered {len(tools)} tool(s) (state=PROPOSED).")
            emit(f"  Run '/mcp approve {name} [allow|ask]' to authorize execution.")
        except Exception as exc:
            emit(f"  Saved config (connect later with '/mcp connect {name}'): {exc}")
    elif action == "import":
        if not arg_str:
            emit("Usage: /mcp import <path_to_mcpServers.json>")
            emit()
            return
        added = mgr.import_mcp_json(arg_str)
        emit(f"  Imported {len(added)} MCP server(s): {', '.join(s.name for s in added)}")
    elif action in ("connect", "sync"):
        if not arg_str:
            emit("Usage: /mcp connect <name>")
            emit()
            return
        tools = mgr.sync_server(
            arg_str,
            integration_manager=getattr(baxx, "integration_manager", None),
            capability_registry=getattr(baxx, "capability_registry", None),
            activation_manager=getattr(baxx, "activation_manager", None),
            auto_approve=False,
        )
        emit(f"  Discovered {len(tools)} tool(s) from {arg_str!r} (state=PROPOSED):")
        for t in tools:
            emit(f"    - {t.name}: {t.description[:80]}")
        emit(f"  Run '/mcp approve {arg_str} [allow|ask]' to permit execution.")
    elif action == "approve":
        sub = arg_str.split() if arg_str else []
        if not sub:
            emit("Usage: /mcp approve <name> [ask|allow]")
            emit()
            return
        name = sub[0]
        pol = sub[1].lower() if len(sub) > 1 else "ask"
        gate = getattr(baxx, "tool_gate", None)
        tools = mgr.approve_server(
            name,
            policy=pol,
            integration_manager=getattr(baxx, "integration_manager", None),
            capability_registry=getattr(baxx, "capability_registry", None),
            activation_manager=getattr(baxx, "activation_manager", None),
            permission_policy=getattr(gate, "policy", None),
        )
        emit(f"  Approved & activated {name!r} with policy={pol!r} ({len(tools)} tools).")
    elif action == "deny":
        if not arg_str:
            emit("Usage: /mcp deny <name>")
            emit()
            return
        gate = getattr(baxx, "tool_gate", None)
        if gate and getattr(gate, "policy", None):
            gate.policy.set_tool_policy(f"mcp:{arg_str}", "deny", persist=True)
        act = getattr(baxx, "activation_manager", None)
        if act:
            try:
                act.deactivate(f"mcp:{arg_str}")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
        emit(f"  Denied & deactivated MCP server {arg_str!r}.")
    elif action == "disconnect":
        if not arg_str:
            emit("Usage: /mcp disconnect <name>")
            emit()
            return
        mgr.disconnect(arg_str)
        emit(f"  Disconnected {arg_str!r}.")
    elif action == "remove":
        if not arg_str:
            emit("Usage: /mcp remove <name>")
            emit()
            return
        removed = mgr.remove_server(arg_str)
        emit(f"  Removed {arg_str!r}." if removed else f"  Server {arg_str!r} not found.")
    elif action == "tools":
        tools = mgr.all_tools(arg_str or None)
        if not tools:
            emit("  No MCP tools cached. Run '/mcp connect <server>' first.")
        for t in tools:
            props = list(((t.input_schema or {}).get("properties") or {}).keys())
            emit(f"  • {t.qualified_name} ({', '.join(props) or 'no args'}) — {t.description[:80]}")
    elif action == "packs":
        from core.installer import search_mcp_packs

        packs = search_mcp_packs(query=arg_str)
        for p in packs:
            tools_txt = ", ".join(p.get("tools_preview") or ())
            emit(f"  • {p['id']:<18s} [{p['trust_label']}] tools={tools_txt}")
        emit("  Install any pack (locked by default) with: /mcp install <pack_id>")
    elif action == "install":
        from core.installer import install_mcp_pack

        pack_id = arg_str.strip()
        if not pack_id:
            emit("Usage: /mcp install <pack_id>  (see '/mcp packs')")
            emit()
            return
        gate = getattr(baxx, "tool_gate", None)
        res = install_mcp_pack(
            pack_id,
            mcp_manager=mgr,
            integration_manager=getattr(baxx, "integration_manager", None),
            capability_registry=getattr(baxx, "capability_registry", None),
            activation_manager=getattr(baxx, "activation_manager", None),
            permission_policy=getattr(gate, "policy", None),
            auto_approve=False,
        )
        emit(
            f"  Installed {res['tool']} (state={res['state']}, policy={res['policy']}) "
            f"with tools: {', '.join(res['discovered_tools'])}"
        )
        emit(f"  Authorize it when ready with: /mcp approve {pack_id} [ask|allow]")
    elif action == "call":
        sub = arg_str.split(maxsplit=2) if arg_str else []
        if len(sub) < 2:
            emit("Usage: /mcp call <server> <tool> [json_args]")
            emit()
            return
        server_name, tool_name = sub[0], sub[1]
        args_dict = {}
        if len(sub) == 3:
            args_dict = json.loads(sub[2])
            if not isinstance(args_dict, dict):
                raise ValueError("MCP arguments must be a JSON object.")
        res = mgr.call_tool(
            server_name,
            tool_name,
            args_dict,
            tool_gate=getattr(baxx, "tool_gate", None),
            integration_manager=getattr(baxx, "integration_manager", None),
        )
        if res.ok:
            emit(res.text or "(empty result)")
        else:
            emit(f"  [ERROR] {res.error}")
    else:
        emit("Usage: /mcp [list|packs|install|add|add-http|import|connect|approve|deny|disconnect|remove|tools|call]")
    emit()


def _cmd_pack(baxx, rest: str):
    """Pack workspace repository context into compact Markdown (/pack [subdir] [--full] [--max-chars N] [--out file.md])."""
    import shlex
    from core.config import BASE_DIR
    from tools.mcp_servers.code_intel_mcp import get_code_root, tool_pack_repo

    try:
        tokens = shlex.split(rest or "")
    except ValueError as exc:
        emit(f"  Invalid /pack arguments: {exc}")
        return

    subdir = "."
    mode = "compressed"
    max_chars: int | None = None
    out_rel: str | None = None

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--full":
            mode = "full"
        elif tok == "--compressed":
            mode = "compressed"
        elif tok == "--max-chars" and i + 1 < len(tokens):
            i += 1
            max_chars = int(tokens[i])
        elif tok.startswith("--max-chars="):
            max_chars = int(tok.split("=", 1)[1])
        elif tok == "--out" and i + 1 < len(tokens):
            i += 1
            out_rel = tokens[i]
        elif tok.startswith("--out="):
            out_rel = tok.split("=", 1)[1]
        elif tok in ("-h", "--help"):
            emit("Usage: /pack [subdir] [--compressed|--full] [--max-chars N] [--out path.md]")
            return
        elif not tok.startswith("-"):
            subdir = tok
        else:
            emit(f"  Unknown option {tok!r}. Usage: /pack [subdir] [--compressed|--full] [--max-chars N] [--out path.md]")
            return
        i += 1

    args: dict[str, object] = {"subdir": subdir, "mode": mode}
    if max_chars is not None:
        args["max_chars"] = max_chars

    res = tool_pack_repo(args)
    emit()
    emit(
        f"  Packed {res['included_count']}/{res['file_count']} file(s) "
        f"[{res['mode']}] — {res['chars']} chars (~{res['est_tokens']} tokens)"
        + (" [truncated]" if res.get("truncated") else "")
    )
    if out_rel:
        from tools.mcp_servers.code_intel_mcp import _is_secret_file
        root = get_code_root()
        ws = Path(os.environ.get("BAXX_AGENT_WORKSPACE") or BASE_DIR).resolve()
        cand = (ws / out_rel).resolve() if not Path(out_rel).is_absolute() else Path(out_rel).resolve()
        if not cand.is_relative_to(root) and not cand.is_relative_to(ws):
            raise PermissionError(f"Output path escapes workspace: {out_rel!r}")
        if _is_secret_file(cand):
            raise PermissionError(f"Blocked overwriting sensitive file: {cand.name!r}")
        cand.parent.mkdir(parents=True, exist_ok=True)
        cand.write_text(res["packed"] + "\n", encoding="utf-8")
        try:
            cand.chmod(0o600)
        except OSError:
            pass
        emit(f"  Saved repo pack to: {cand}")
    else:
        emit()
        emit(res["packed"])
    emit()


def _cmd_api(baxx, rest: str):
    """Manage brokered Web/Data APIs (/api [list|add|enable|disable|test|call|directory|install|sync-catalog])."""
    import shlex

    mgr = getattr(baxx, "web_api_manager", None)
    if mgr is None:
        from core.apis import WebAPIManager
        mgr = WebAPIManager(secret_vault=_get_vault_stack(baxx))
        baxx.web_api_manager = mgr

    tokens = shlex.split(rest or "")
    action = tokens[0].lower() if tokens else "list"
    args = tokens[1:]

    emit()
    if action == "list":
        for a in mgr.list_apis():
            st = "ON " if a["enabled"] else "OFF"
            emit(f"  [{st}] {a['name']:<14} auth={a['auth_type']:<6} cred={a['credential_source']} quota={a['rpd_used']}/{a['rpd_limit']}")
    elif action == "enable":
        if not args:
            emit("Usage: /api enable <name>")
        else:
            out = mgr.set_enabled(args[0], True)
            emit(f"  Enabled Web API {out['name']!r} (credential: {out['credential_source']}).")
    elif action == "disable":
        if not args:
            emit("Usage: /api disable <name>")
        else:
            out = mgr.set_enabled(args[0], False)
            emit(f"  Disabled Web API {out['name']!r}.")
    elif action == "add":
        if len(args) < 2:
            emit("Usage: /api add <name> <base_url> [none|bearer|header|query] [vault:<handle>|env:<VAR>] [header_param] [search|research|finance|rest]")
        else:
            name, base_url = args[0], args[1]
            auth_type = args[2].lower() if len(args) >= 3 else "none"
            cred_ref = args[3] if len(args) >= 4 else ""
            param = args[4] if len(args) >= 5 else ""
            kind = args[5].lower() if len(args) >= 6 else ""
            if not kind:
                hint = f"{name} {base_url}".lower()
                kind = "search" if any(t in hint for t in ("search", "serper", "tavily", "brave", "exa", "searx", "serpapi", "kagi")) else "rest"
            vault_entry = cred_ref.split(":", 1)[1] if cred_ref.startswith("vault:") else ""
            env_var = cred_ref.split(":", 1)[1] if cred_ref.startswith("env:") else ""
            out = mgr.register_api(name, base_url, auth_type=auth_type, auth_param=param, vault_entry=vault_entry, api_key_env=env_var, kind=kind)
            emit(f"  Registered Web API {out['name']!r} [{out['kind']}] -> {out['base_url']} (hosts: {out['allowed_hosts']}).")
    elif action == "test":
        if not args:
            emit("Usage: /api test <name>")
        else:
            res = mgr.test_api(args[0])
            emit(" ", json.dumps(res, indent=2))
    elif action == "call":
        if not args:
            emit("Usage: /api call <name> [endpoint_or_query]")
        else:
            ep = args[1] if len(args) >= 2 else ""
            res = mgr.call(args[0], ep)
            emit(" ", json.dumps(res["data"], indent=2, ensure_ascii=False)[:2500])
    elif action == "directory":
        if args and args[0].lower() in ("search", "find") and len(args) >= 2:
            args = args[1:]
        q = " ".join(args).strip()
        items = mgr.search_directory(query=q)
        if not items:
            emit(f"  No directory APIs matched {q!r}." if q else "  Directory is empty.")
        else:
            for it in items[:25]:
                st = "INSTALLED" if it.get("installed") else "AVAILABLE"
                emit(f"  [{st}] {it['name']:<22} ({it['category']:<9}) {it['display_name']} — {it['base_url']}")
            if len(items) > 25:
                emit(f"  ... showing 25 of {len(items)} matches (narrow with `/api directory <keyword>`).")
    elif action == "install":
        if not args:
            emit("Usage: /api install <directory_preset_name>")
        else:
            out = mgr.install_from_directory(args[0])
            emit(f"  Installed & enabled {out['name']!r} -> {out['base_url']}")
    elif action == "sync-catalog":
        res = mgr.sync_public_apis()
        emit(f"  Synced {res.get('synced_count', 0)} public-apis entries into {res.get('cache_path')}.")
    else:
        emit("Usage: /api [list|add|enable|disable|test|call|directory|install|sync-catalog]")
    emit()


def _cmd_browser(baxx, rest: str):
    """Manage dedicated per-account Baxx Browser Profile (/browser [status|open|login|sync|fetch|surf|agent|watch|vault-login|clear])."""
    import shlex

    bm = getattr(baxx, "browser_manager", None)
    if bm is None:
        from core.browser import BrowserProfileManager
        bm = BrowserProfileManager(secret_vault=_get_vault_stack(baxx))
        baxx.browser_manager = bm

    tokens = shlex.split(rest or "")
    action = tokens[0].lower() if tokens else "status"
    args = tokens[1:]

    emit()
    if action == "status":
        if bm.secret_vault is not None and bm.secret_vault.is_unlocked():
            bm.sync_ui_cookies_to_vault()
        st = bm.status()
        for k, v in st.items():
            emit(f"  {k:<22}: {v}")
    elif action == "open":
        url = args[0] if args else "https://github.com"
        res = bm.open_url_in_ai_profile(url)
        emit(" ", res)
    elif action == "sync":
        up = bm.sync_ui_cookies_to_vault()
        dn = bm.restore_vault_cookies_to_ui()
        emit("  Sync Firefox -> Vault:", up)
        emit("  Restore Vault -> Firefox:", dn)
    elif action == "login":
        url = args[0] if args else "https://github.com"
        emit("  Opening isolated Baxx AI browser profile for sign-in (cookies auto-store when Vault is unlocked)...")
        res = bm.open_login_session(url)
        emit(" ", res)
    elif action in ("fetch", "surf"):
        if not args:
            emit(f"Usage: /browser {action} <url>" + (" [topic]" if action == "surf" else ""))
        else:
            url = args[0]
            topic = " ".join(args[1:]).strip()
            if action == "surf" and hasattr(bm, "surf_and_extract"):
                res = bm.surf_and_extract(url, query=topic, max_pages=3)
                pages = res.get("pages") or []
            else:
                res = bm.fetch_rendered(url)
                pages = [{"url": res.get("url") or url, "title": res.get("title") or "", "text": res.get("text") or ""}] if res.get("ok") else []

            if res.get("captcha_blocked"):
                from core.browser import CaptchaChallengeError
                err = CaptchaChallengeError(str(res.get("url") or url), str(res.get("title") or ""))
                if hasattr(baxx, "_handle_captcha_challenge"):
                    emit(baxx._handle_captcha_challenge(err))
                else:
                    emit(f"  CAPTCHA verification required at {err.url}. Please solve it in `/browser open {err.url}`.")
            elif not pages:
                emit(f"  Could not extract content from {url}.")
            else:
                if hasattr(baxx, "_synthesize_browser_pages"):
                    emit(baxx._synthesize_browser_pages(topic or url, pages))
                else:
                    emit(f"  Title: {pages[0].get('title')} | URL: {pages[0].get('url')}")
                    emit()
                    emit((pages[0].get("text") or "")[:2000])
    elif action == "agent":
        if len(args) < 2:
            emit("Usage: /browser agent <url> <goal>")
        else:
            from core.browser import CaptchaChallengeError
            from core.browser_agent import run_comet_lite_browse

            target_u = args[0]
            goal = " ".join(args[1:]).strip()
            try:
                ares = run_comet_lite_browse(baxx, target_u, goal, max_steps=5)
                emit(f"  [engine={ares.get('engine')} headless={ares.get('headless')} ({ares.get('visibility_reason')})]")
                emit()
                emit(ares.get("answer") or "(done)")
            except CaptchaChallengeError as exc:
                emit(baxx._handle_captcha_challenge(exc) if hasattr(baxx, "_handle_captcha_challenge") else str(exc))
    elif action in ("watch", "auto", "visible", "headless"):
        mode = action if action in ("auto", "visible", "headless") else (args[0].lower() if args else "status")
        if mode == "status":
            st = bm.status()
            emit(f"  watch_mode={st.get('watch_mode')} | effective_headless={st.get('effective_headless')} ({st.get('visibility_reason')})")
        else:
            try:
                res = bm.set_watch_mode(mode)
                emit(" ", res)
            except Exception as exc:
                emit(f"  Error: {exc}")
    elif action == "vault-login":
        if not args:
            emit("Usage: /browser vault-login <vault_entry_name> [url]")
        else:
            res = bm.login_with_vault(args[0], args[1] if len(args) >= 2 else None)
            emit(" ", res)
    elif action == "clear":
        ok = bm.clear_session()
        emit(f"  Cleared encrypted & local AI profile cookies/session: {ok}")
    else:
        emit("Usage: /browser [status|open|login|sync|fetch|surf|agent|watch|vault-login|clear]")
    emit()
