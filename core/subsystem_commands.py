"""CLI dispatcher for subsystems not wired into baxx.py's main handler.
Single-line hook in baxx.handle() → this. Nothing else changes."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import json
import os
from pathlib import Path


def _check_gate(baxx, tool: str, capability: str | None = None, detail: str = "") -> bool:
    gate = getattr(baxx, "tool_gate", None)
    if gate is None:
        return True
    allowed, reason = gate.check(tool, capability=capability, detail=detail)
    if not allowed and getattr(gate, "mode", "enforce") == "enforce":
        print(f"  Execution blocked: {capability or tool} ({reason})")
        print()
        return False
    return True


def handle_subsystem_command(baxx, user_input: str) -> bool:
    text = user_input.strip()
    if not text.startswith("/"):
        return False
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""

    handlers = {
        "/subsystems": _cmd_subsystems,
        "/resources":  _cmd_resources,
        "/activation": _cmd_activation,
        "/activate":   _cmd_activate,
        "/deactivate": _cmd_deactivate,
        "/plan":       _cmd_plan,
        "/pack":       _cmd_pack,
        "/agents":     _cmd_agents,
        "/research":   _cmd_research,
        "/nlu":        _cmd_nlu,
        "/tools":      _cmd_tools,
        "/obsidian":   _cmd_obsidian,
        "/rag":        _cmd_rag,
        "/vault":      _cmd_vault,
        "/api":        _cmd_api,
        "/browser":    _cmd_browser,
        "/mcp":        _cmd_mcp,
        "/ui":            _cmd_ui,
        "/remote":        _cmd_remote,
        "/models":        _cmd_models,
        "/account":       _cmd_account,
        "/accounts":      _cmd_account,
        "/chat":          _cmd_chats,
        "/chats":         _cmd_chats,
        "/conversations": _cmd_chats,
        "/persona":       _cmd_persona,
        "/curiosity":     _cmd_curiosity,
        "/skill":         _cmd_skill,
        "/skills":        _cmd_skill,
        "/adaptive":      _cmd_adaptive,
        "/eval":          _cmd_eval,
        "/train":         _cmd_train,
        "/privacy":       _cmd_privacy,
        "/priority":      _cmd_priority,
        "/resource":      _cmd_priority,
        "/report":        _cmd_report,
        "/reports":       _cmd_report,
        "/usage":         _cmd_report,
        "/traces":        _cmd_traces,
        "/trace":         _cmd_traces,
        "/inspector":     _cmd_traces,
        "/feedback":      _cmd_feedback,
    }

    # Lazy import so a broken providers package doesn't break all
    # slash commands. If import fails, providers/chain commands are
    # simply absent rather than crashing the dispatcher.
    try:
        from core.providers import (
            _cmd_providers, _cmd_chains,
        )
        handlers["/providers"] = _cmd_providers
        handlers["/chains"] = _cmd_chains
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    fn = handlers.get(cmd)
    if fn is None:
        return False

    tool_mappings = {
        "/obsidian": "obsidian",
        "/rag": "rag",
    }
    tool_name = tool_mappings.get(cmd)
    if tool_name and getattr(baxx, "tool_gate", None):
        from core.integration.tool_gate import authorize_tool_access

        allowed, reason = authorize_tool_access(baxx.tool_gate, tool_name)
        if not allowed:
            print(f"Baxx: Execution blocked: {tool_name} ({reason})")
            return True

    try:
        fn(baxx, rest)
    except Exception as exc:
        print(f"[{cmd}] error: {type(exc).__name__}: {exc}")
    return True


def _cmd_subsystems(baxx, rest):
    print()
    print("=== SUBSYSTEMS ===")

    def _check_integration():
        from core.integration.manager import IntegrationManager
        print(f"{len(IntegrationManager().registry.all())} records")

    def _check_resources():
        from core.resources.builtins import build_default_resource_manager
        m = build_default_resource_manager()
        print([r.spec.name for r in m.registry.all()])

    def _check_activation():
        mgr = getattr(baxx, "activation_manager", None)
        if mgr:
            records = mgr.all_records()
            active = sum(1 for r in records if r.state.value == "active")
            print(f"{len(records)} records ({active} active)")
        else:
            from core.activation.manager import ActivationManager  # noqa: F401
            print("importable")

    def _check_planner():
        from core.planner.validator import PlannerValidator
        PlannerValidator()
        print("schema OK")

    def _check_agents():
        from core.agents.orchestrator import CodingFeedbackLoop  # noqa: F401
        print("importable")

    def _check_research():
        from core.research.manager import ResearchManager  # noqa: F401
        print("importable")

    def _check_management():
        from core.management import (  # noqa: F401
            lifecycle, manager, manifest, packages,
        )
        print("all 4 OK")

    def _check_compute():
        from core.compute import ComputeManager, ComputeRequest, TaskKind
        p = ComputeManager().plan(
            ComputeRequest(kind=TaskKind.LLM, preferred_accelerator="auto")
        )
        print(p.accelerator)

    checks = [
        ("integration", _check_integration),
        ("resources",   _check_resources),
        ("activation",  _check_activation),
        ("planner",     _check_planner),
        ("agents",      _check_agents),
        ("research",    _check_research),
        ("management",  _check_management),
        ("compute",     _check_compute),
    ]
    for name, fn in checks:
        try:
            fn()
        except Exception as e:
            print(f"  [FAIL] {name}: {type(e).__name__}: {e}")
    print()


def _cmd_resources(baxx, rest):
    from core.resources.builtins import build_default_resource_manager
    mgr = build_default_resource_manager()
    print()
    print("=== RESOURCES ===")
    for r in mgr.registry.all():
        print(f"  {r.spec.name}: state={r.state.name} deps={r.spec.dependencies}")
    print()


def _cmd_activation(baxx, rest):
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        print("ActivationManager not attached to Baxx.")
        return
    records = mgr.all_records()
    print()
    print("=== ACTIVATION RECORDS ===")
    if not records:
        print("  No activation records.")
    for r in records:
        caps = ", ".join(r.activated_capabilities) if r.activated_capabilities else "none"
        res = ", ".join(r.resources_started) if r.resources_started else "none"
        print(f"  {r.package_id}: state={r.state.value} capabilities=[{caps}] resources=[{res}]")
    print()


def _cmd_activate(baxx, rest):
    tool = rest.strip()
    if not tool:
        print("Usage: /activate <tool_or_package>")
        return
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        print("ActivationManager not attached to Baxx.")
        return
    try:
        res = mgr.activate_tool(tool)
        print(f"[{tool}] {res.message} (state={res.state.value})")
    except Exception as exc:
        print(f"[{tool}] activation error: {exc}")


def _cmd_deactivate(baxx, rest):
    tool = rest.strip()
    if not tool:
        print("Usage: /deactivate <tool_or_package>")
        return
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        print("ActivationManager not attached to Baxx.")
        return
    try:
        res = mgr.deactivate(tool)
        print(f"[{tool}] {res.message} (state={res.state.value})")
    except Exception as exc:
        print(f"[{tool}] deactivation error: {exc}")


def _cmd_plan(baxx, rest):
    if not rest:
        print("Usage: /plan [-x] <task description>")
        return

    execute = False
    tokens = rest.split(None, 1)
    if tokens[0] in ("-x", "--execute"):
        execute = True
        rest = tokens[1] if len(tokens) > 1 else ""
        if not rest:
            print("Usage: /plan [-x] <task description>")
            return

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.planner.planner import Planner
    plan = Planner().plan(rest)
    print()
    print("=== PLAN ===")
    print(json.dumps(plan, indent=2))
    print()

    if execute and hasattr(baxx, "dispatcher") and baxx.dispatcher:
        dispatched, result = baxx.dispatcher.dispatch_plan(plan, rest)
        if dispatched and result:
            print("=== EXECUTION ===")
            print(result)
            print()


def _cmd_agents(baxx, rest):
    if not rest or "|" not in rest:
        print("Usage: /agents <task> | <test command>")
        return
    task, test_cmd = [p.strip() for p in rest.split("|", 1)]
    if not _check_gate(baxx, "coding_agent", detail=task[:80]):
        return

    ws_env = os.environ.get("BAXX_AGENT_WORKSPACE")
    workspace = Path(ws_env) if ws_env else (Path.cwd() / "agent-sandbox")
    ws_resolved = workspace.expanduser().resolve()
    home_resolved = Path.home().resolve()
    if ws_resolved in (Path("/"), home_resolved) or str(ws_resolved).startswith(("/etc", "/root", "/usr", "/bin")):
        print(f"  Execution blocked: unsafe agent workspace {ws_resolved}")
        return
    workspace.mkdir(parents=True, exist_ok=True)

    from core.agents.agent_executor import AgentExecutor
    from core.agents.decomposer import TaskDecomposer

    if callable(getattr(baxx.runtime, "is_using_worker_model", None)) and baxx.runtime.is_using_worker_model():
        baxx.runtime.restore_primary_model()
    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    use_low_res = os.environ.get("BAXX_LOW_RESOURCE", "").strip().lower() in ("1", "true", "yes")
    todo = TaskDecomposer(report_manager=getattr(baxx, "report_manager", None)).decompose(task)
    _ap = getattr(baxx, "account_paths", None)
    _ckpt_dir = (Path(_ap.data_dir) / "coding_checkpoints") if (_ap is not None and getattr(_ap, "data_dir", None)) else None
    ex = AgentExecutor(
        workspace=workspace,
        test_command=test_cmd,
        interactive=False,
        max_aider_retries=2,
        max_workers=1,
        runtime=getattr(baxx, "runtime", None),
        use_worker_instruct=use_low_res,
        baxx=baxx,
        report_manager=getattr(baxx, "report_manager", None),
        checkpoint_dir=_ckpt_dir,
    )
    r = ex.run(todo)
    print()
    print("=== AGENT ===")
    print(f"  ok         : {r.success}")
    print(f"  summary    : {r.summary}")
    print(f"  elapsed    : {r.elapsed_seconds:.1f}s")
    if r.report_id:
        print(f"  report     : {r.report_id}")
    print()
    print(r.format_human())
    print()


def _cmd_research(baxx, rest):
    if not rest:
        print("Usage: /research <query>")
        return
    if not _check_gate(baxx, "research", detail=rest[:80]):
        return

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.research.manager import ResearchManager
    r = ResearchManager().research(rest)
    print()
    print("=== RESEARCH ===")
    print(r.answer)
    print()


def _cmd_tools(baxx, rest):
    cap_reg = getattr(baxx, "capability_registry", None)
    act_mgr = getattr(baxx, "activation_manager", None)
    gate    = getattr(baxx, "tool_gate", None)

    print()
    print("=== REGISTERED CAPABILITIES ===")
    if cap_reg is None:
        print("  CapabilityRegistry not attached.")
        print()
        return

    bindings = cap_reg.all()
    if not bindings:
        print("  No capabilities registered.")
        print()
        return

    # Build activation index (tool_name → state)
    act_index: dict[str, str] = {}
    if act_mgr:
        for rec in act_mgr.all_records():
            for cap in (rec.activated_capabilities or []):
                act_index[cap] = rec.state.value
            # Also index by package_id directly
            act_index[rec.package_id] = rec.state.value

    gate_mode = gate.mode if gate else "unknown"

    for b in sorted(bindings, key=lambda x: x.capability):
        # Check activation: by capability name, then by tool_name
        state = (
            act_index.get(b.capability)
            or act_index.get(b.tool_name)
            or ("inactive" if act_mgr else "unknown")
        )
        status_icon = "✓" if state == "active" else "✗"
        print(
            f"  {status_icon} {b.capability:<20s} "
            f"tool={b.tool_name}  resource={b.resource_name}  "
            f"priority={b.priority}  state={state}"
        )

    print()
    print(f"  Gate mode : {gate_mode}")
    cats = getattr(baxx, "categories", None) or {}
    if cats:
        print()
        print("=== TOOL CATEGORIES ===")
        for cname, rec in sorted(cats.items()):
            icon = "✓" if rec.status == "ready" else ("~" if rec.status == "degraded" else "🔒")
            print(
                f"  {icon} {cname:<16s} status={rec.status:<11s} "
                f"tier={rec.spec.trust_tier:<19s} effect={rec.spec.side_effect:<7s} "
                f"reason={rec.reason}"
            )
    print()


def _cmd_nlu(baxx, rest):
    if not rest:
        print("Usage: /nlu <text>"); return
    from core.nlu.canonicalizer import Canonicalizer
    bir = Canonicalizer().parse(rest)
    print(); print("=== NLU ===")
    print(f"  route      : {bir.route}")
    print(f"  intent     : {bir.intent}")
    print(f"  confidence : {bir.confidence}")
    print(f"  entities   : {bir.entities}")
    print()


def _cmd_obsidian(baxx, rest: str):
    from tools.obsidian import ObsidianVault
    acct_paths = getattr(baxx, "account_paths", None)
    vault = ObsidianVault(vault_path=acct_paths.vault_dir) if acct_paths else ObsidianVault()
    parts = rest.strip().split(maxsplit=2)
    action = parts[0].lower() if parts else "list"

    print()
    print("=== OBSIDIAN VAULT ===")
    if action in ("list", "ls"):
        if not _check_gate(baxx, "obsidian", capability="obsidian_list", detail=rest):
            return
        folder = parts[1] if len(parts) > 1 else ""
        notes = vault.list_notes(folder)
        if not notes:
            print(f"  No notes found in {vault.root}")
        else:
            print(f"  Vault: {vault.root} ({len(notes)} notes):")
            for n in notes:
                print(f"  • {n}")
    elif action in ("read", "cat"):
        if len(parts) < 2:
            print("Usage: /obsidian read <note_name>")
            print()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_read", detail=parts[1]):
            return
        content = vault.read_note(parts[1])
        print(f"--- {parts[1]} ---")
        print(content)
        print("------------------")
    elif action in ("write", "create"):
        if len(parts) < 3:
            print("Usage: /obsidian write <note_name> <content>")
            print()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_write", detail=parts[1]):
            return
        res = vault.write_note(parts[1], parts[2])
        print(f"  {res}")
    elif action in ("daily", "journal"):
        if len(parts) < 2:
            print("Usage: /obsidian daily <entry text>")
            print()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_write", detail="daily"):
            return
        entry_text = rest.strip()[len(action):].strip()
        res = vault.daily_note(entry_text)
        print(f"  {res}")
    elif action in ("search", "find"):
        if len(parts) < 2:
            print("Usage: /obsidian search <keyword>")
            print()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_read", detail=parts[1]):
            return
        kw = parts[1]
        matches = vault.search_notes(kw)
        if not matches:
            print(f"  No matches found for {kw!r}")
        else:
            print(f"  Found {len(matches)} match(es) for {kw!r}:")
            for m in matches:
                print(f"  • {m['note']}: {m['snippet']}")
    else:
        print("Usage: /obsidian [list|read|write|daily|search] [args]")
    print()


def _cmd_rag(baxx, rest: str):
    from tools.rag import LocalRAG
    acct_paths = getattr(baxx, "account_paths", None)
    rag = LocalRAG(db_path=acct_paths.rag_db) if acct_paths else LocalRAG()
    parts = rest.strip().split(maxsplit=1)
    action = parts[0].lower() if parts else "status"

    print()
    print("=== LOCAL RAG & DATABASE ===")
    if action == "status":
        stat = rag.status()
        print(f"  Database : {rag.db_path}")
        print(f"  Documents: {stat['documents']}")
        print(f"  Chunks   : {stat['chunks']}")
    elif action in ("index", "add"):
        default_dir = str(acct_paths.vault_dir) if acct_paths else "data/vault"
        target = parts[1] if len(parts) > 1 else default_dir
        if not _check_gate(baxx, "rag", capability="rag_index", detail=target):
            return
        p = Path(target).resolve()
        try:
            if p.is_dir():
                res = rag.index_directory(p)
                print(f"  Indexed directory {p}: {res['indexed_files']} file(s), {res['total_chunks']} chunks.")
            elif p.is_file():
                count = rag.index_file(p)
                print(f"  Indexed file {p}: {count} chunks.")
            else:
                print(f"  Target path does not exist: {target}")
        except PermissionError as exc:
            print(f"  [SECURITY BLOCKED] {exc}")
    elif action in ("query", "search", "ask"):
        if len(parts) < 2:
            print("Usage: /rag query <question_or_query>")
            print()
            return
        q = parts[1]
        if not _check_gate(baxx, "rag", capability="rag_query", detail=q[:80]):
            return
        results = rag.query(q, top_k=3)
        if not results:
            print(f"  No relevant knowledge found for {q!r}")
        else:
            print(f"  Query: {q!r}")
            print(f"  Top {len(results)} grounded chunk(s):")
            for idx, r in enumerate(results, 1):
                print(f"  [{idx}] {r['title']} (score: {r['score']}):")
                print(f"      {r['content'][:280]}...")
    else:
        print("Usage: /rag [status|index|query] [args]")
    print()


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

    print()
    print("=== MCP SERVERS & TOOLS ===")
    if action in ("list", "ls", "status"):
        servers = mgr.list_servers()
        if not servers:
            print("  No MCP servers configured.")
            print("  Add one with: /mcp add <name> <command...>")
            print("            or: /mcp add-http <name> <url>")
            print("            or: /mcp import <mcp_config.json>")
        for s in servers:
            conn = "connected" if mgr.is_connected(s.name) else "disconnected"
            tcount = len(mgr.all_tools(s.name))
            target = " ".join(s.command) if s.transport == "stdio" else s.url
            print(
                f"  • {s.name:<16s} transport={s.transport:<5s} "
                f"state={conn:<12s} tools={tcount:<3d} target={target}"
            )
    elif action == "add":
        tokens = shlex.split(arg_str) if arg_str else []
        if len(tokens) < 2:
            print("Usage: /mcp add <name> <command...>")
            print()
            return
        name, cmd = tokens[0], tokens[1:]
        mgr.add_server(MCPServerConfig(name=name, transport="stdio", command=cmd))
        print(f"  Added MCP stdio server {name!r}: {' '.join(cmd)}")
        try:
            tools = mgr.sync_server(
                name,
                integration_manager=getattr(baxx, "integration_manager", None),
                capability_registry=getattr(baxx, "capability_registry", None),
                activation_manager=getattr(baxx, "activation_manager", None),
                auto_approve=False,
            )
            print(f"  Discovered {len(tools)} tool(s) (state=PROPOSED).")
            print(f"  Run '/mcp approve {name} [allow|ask]' to authorize execution.")
        except Exception as exc:
            print(f"  Saved config (connect later with '/mcp connect {name}'): {exc}")
    elif action == "add-http":
        tokens = shlex.split(arg_str) if arg_str else []
        if len(tokens) != 2:
            print("Usage: /mcp add-http <name> <url>")
            print()
            return
        name, url = tokens
        mgr.add_server(MCPServerConfig(name=name, transport="http", url=url))
        print(f"  Added MCP HTTP server {name!r}: {url}")
        try:
            tools = mgr.sync_server(
                name,
                integration_manager=getattr(baxx, "integration_manager", None),
                capability_registry=getattr(baxx, "capability_registry", None),
                activation_manager=getattr(baxx, "activation_manager", None),
                auto_approve=False,
            )
            print(f"  Discovered {len(tools)} tool(s) (state=PROPOSED).")
            print(f"  Run '/mcp approve {name} [allow|ask]' to authorize execution.")
        except Exception as exc:
            print(f"  Saved config (connect later with '/mcp connect {name}'): {exc}")
    elif action == "import":
        if not arg_str:
            print("Usage: /mcp import <path_to_mcpServers.json>")
            print()
            return
        added = mgr.import_mcp_json(arg_str)
        print(f"  Imported {len(added)} MCP server(s): {', '.join(s.name for s in added)}")
    elif action in ("connect", "sync"):
        if not arg_str:
            print("Usage: /mcp connect <name>")
            print()
            return
        tools = mgr.sync_server(
            arg_str,
            integration_manager=getattr(baxx, "integration_manager", None),
            capability_registry=getattr(baxx, "capability_registry", None),
            activation_manager=getattr(baxx, "activation_manager", None),
            auto_approve=False,
        )
        print(f"  Discovered {len(tools)} tool(s) from {arg_str!r} (state=PROPOSED):")
        for t in tools:
            print(f"    - {t.name}: {t.description[:80]}")
        print(f"  Run '/mcp approve {arg_str} [allow|ask]' to permit execution.")
    elif action == "approve":
        sub = arg_str.split() if arg_str else []
        if not sub:
            print("Usage: /mcp approve <name> [ask|allow]")
            print()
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
        print(f"  Approved & activated {name!r} with policy={pol!r} ({len(tools)} tools).")
    elif action == "deny":
        if not arg_str:
            print("Usage: /mcp deny <name>")
            print()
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
        print(f"  Denied & deactivated MCP server {arg_str!r}.")
    elif action == "disconnect":
        if not arg_str:
            print("Usage: /mcp disconnect <name>")
            print()
            return
        mgr.disconnect(arg_str)
        print(f"  Disconnected {arg_str!r}.")
    elif action == "remove":
        if not arg_str:
            print("Usage: /mcp remove <name>")
            print()
            return
        removed = mgr.remove_server(arg_str)
        print(f"  Removed {arg_str!r}." if removed else f"  Server {arg_str!r} not found.")
    elif action == "tools":
        tools = mgr.all_tools(arg_str or None)
        if not tools:
            print("  No MCP tools cached. Run '/mcp connect <server>' first.")
        for t in tools:
            props = list(((t.input_schema or {}).get("properties") or {}).keys())
            print(f"  • {t.qualified_name} ({', '.join(props) or 'no args'}) — {t.description[:80]}")
    elif action == "packs":
        from core.installer import search_mcp_packs

        packs = search_mcp_packs(query=arg_str)
        for p in packs:
            tools_txt = ", ".join(p.get("tools_preview") or ())
            print(f"  • {p['id']:<18s} [{p['trust_label']}] tools={tools_txt}")
        print("  Install any pack (locked by default) with: /mcp install <pack_id>")
    elif action == "install":
        from core.installer import install_mcp_pack

        pack_id = arg_str.strip()
        if not pack_id:
            print("Usage: /mcp install <pack_id>  (see '/mcp packs')")
            print()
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
        print(
            f"  Installed {res['tool']} (state={res['state']}, policy={res['policy']}) "
            f"with tools: {', '.join(res['discovered_tools'])}"
        )
        print(f"  Authorize it when ready with: /mcp approve {pack_id} [ask|allow]")
    elif action == "call":
        sub = arg_str.split(maxsplit=2) if arg_str else []
        if len(sub) < 2:
            print("Usage: /mcp call <server> <tool> [json_args]")
            print()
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
            print(res.text or "(empty result)")
        else:
            print(f"  [ERROR] {res.error}")
    else:
        print("Usage: /mcp [list|packs|install|add|add-http|import|connect|approve|deny|disconnect|remove|tools|call]")
    print()


def _stop_ui_browser(baxx) -> None:
    proc = getattr(baxx, "_ui_browser_proc", None)
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            try:
                proc.kill()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
        baxx._ui_browser_proc = None


def launch_ai_profile_ui(baxx, srv, url: str) -> tuple[bool, str]:
    """Enable AI-profile-only lock on `srv` and open `url` exclusively inside Baxx's AI browser profile."""
    if os.environ.get("BAXX_UI_NO_BROWSER", "").strip().lower() in ("1", "true", "yes"):
        return False, "disabled via BAXX_UI_NO_BROWSER"
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("BAXX_TEST_ALLOW_GUI_LAUNCH") != "1":
        return False, "skipped during pytest"
    ui_app = getattr(srv, "_baxx_ui_app", None)
    bm = getattr(baxx, "browser_manager", None)
    if bm is None:
        from core.browser import BrowserProfileManager
        bm = BrowserProfileManager(secret_vault=getattr(baxx, "secret_vault", None))
        try:
            baxx.browser_manager = bm
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    tok = ui_app.enable_ai_profile_lock() if ui_app is not None else None
    proc, target_desc, err = bm.open_web_ui(url, launch_token=tok)
    if proc is None:
        if ui_app is not None:
            # Revert localhost lock cleanly in headless/CI environments where GUI browser cannot launch
            ui_app.ai_profile_only = False
            ui_app.ai_profile_token = None
        return False, err or "could not open AI browser profile"
    _stop_ui_browser(baxx)
    try:
        baxx._ui_browser_proc = proc
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    return True, target_desc or "ai-profile"


def _stop_ui_tunnel(baxx) -> None:
    proc = getattr(baxx, "_ui_tunnel_proc", None)
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            try:
                proc.kill()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
        baxx._ui_tunnel_proc = None
        baxx._ui_remote_url = None


def _cmd_remote(baxx, rest):
    """Shortcut for /ui remote [port|stop]."""
    arg = (rest or "").strip().lower()
    if arg == "stop":
        return _cmd_ui(baxx, "stop")
    return _cmd_ui(baxx, ("remote " + rest).strip())


def _cmd_models(baxx, rest):
    """Show installed GGUF models, engine, and hardware profile."""
    from core.cli import _cmd_models as _show_models
    _show_models()


def _cmd_ui(baxx, rest):
    """Start or stop the local Baxx Web UI (/ui [port|keep|remote|no-browser|stop])."""
    tokens = rest.strip().lower().split()
    arg = tokens[0] if tokens else ""
    if arg == "stop":
        _stop_ui_browser(baxx)
        _stop_ui_tunnel(baxx)
        srv = getattr(baxx, "_ui_server", None)
        if srv:
            ui_app = getattr(srv, "_baxx_ui_app", None)
            if getattr(baxx, "_in_web_ui", False) and ui_app is not None:
                ui_app.request_shutdown()
                print("\n  Baxx Web UI closing cleanly.\n")
                return
            if ui_app is not None:
                try:
                    ui_app._closed.set()
                    ui_app.notify_change()
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                    logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
            try:
                srv.shutdown()
                srv.server_close()
            except Exception as exc:
                print(f"UI stop warning: {exc}")
            baxx._ui_server = None
            baxx._ui_url = None
            baxx._ui_keep = False
            print("\n  Baxx Web UI stopped and port released.\n")
        else:
            print("\n  Baxx Web UI is not running.\n")
        return

    keep_open = False
    remote_mode = False
    no_browser = False
    port = 8765
    for tok in tokens:
        if tok in ("keep", "daemon"):
            keep_open = True
        elif tok == "remote":
            remote_mode = True
            keep_open = True
        elif tok in ("no-browser", "headless"):
            no_browser = True
        elif tok == "start":
            continue
        else:
            try:
                port = int(tok)
            except ValueError:
                print("\nUsage: /ui [port|keep|remote|no-browser|stop]\n")
                return
            if not (1024 <= port <= 65535):
                print("\n  Port must be between 1024 and 65535 (or omit for 8765).\n")
                return

    existing = getattr(baxx, "_ui_server", None)
    if existing is not None:
        if remote_mode and not getattr(getattr(existing, "_baxx_ui_app", None), "remote_enabled", False):
            # Upgrade running local UI cleanly into authenticated Remote Mode
            _stop_ui_browser(baxx)
            _stop_ui_tunnel(baxx)
            try:
                existing.shutdown()
                existing.server_close()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
            baxx._ui_server = None
            baxx._ui_url = None
        else:
            if keep_open:
                baxx._ui_keep = True
            url = getattr(baxx, "_ui_url", f"http://127.0.0.1:{port}/")
            if not remote_mode and not no_browser:
                opened, detail = launch_ai_profile_ui(baxx, existing, url)
                if opened:
                    print(f"\n  Baxx Web UI opened exclusively in AI Browser Profile ({detail}).")
                    print("  Direct local access from personal browsers is blocked.")
                else:
                    print(f"\n  Baxx Web UI is already running at: {url} (AI profile launch skipped: {detail})")
            else:
                print(f"\n  Baxx Web UI is already running at: {url}")
            if getattr(baxx, "_ui_remote_url", None):
                ui_app = getattr(existing, "_baxx_ui_app", None)
                tok = getattr(ui_app, "remote_token", "") if ui_app else ""
                print(f"  Mobile Tunnel URL: {baxx._ui_remote_url}/?token={tok}")
            print()
            return

    import errno
    from core.ui.server import start_quick_tunnel, start_ui_server

    explicit_port = any(t not in ("start", "keep", "daemon", "remote", "no-browser", "headless") for t in tokens)
    candidate_ports = [port] if explicit_port else [port] + list(range(8766, 8776))
    srv = None
    url = ""
    last_err: OSError | None = None
    for cand in candidate_ports:
        try:
            if remote_mode:
                srv, url = start_ui_server(
                    baxx=baxx,
                    port=cand,
                    background=True,
                    idle_timeout=0.0,
                    remote_mode=True,
                )
            else:
                srv, url = start_ui_server(baxx=baxx, port=cand, background=True)
            break
        except OSError as exc:
            last_err = exc
            if exc.errno != errno.EADDRINUSE:
                raise
            continue

    if srv is None:
        if explicit_port:
            print(f"\n  Port {port} is already in use (http://127.0.0.1:{port} may already be running).\n")
        else:
            print(f"\n  Could not bind Web UI port (8765-8775 busy): {last_err}\n")
        return

    baxx._ui_server = srv
    baxx._ui_url = url
    baxx._ui_keep = keep_open
    if not explicit_port and last_err is not None:
        print(f"\n  Port {port} was already in use (another Web UI / Docker container may be at http://127.0.0.1:{port}).")
    print(f"\n  Baxx Web UI started at: {url}")
    if remote_mode:
        ui_app = getattr(srv, "_baxx_ui_app", None)
        tok = getattr(ui_app, "remote_token", "") if ui_app else ""
        actual_port = srv.server_address[1]
        print(f"  Remote Mode : ON (outbound-tunnel ready, bound strictly to 127.0.0.1:{actual_port})")
        print(f"  Passcode    : {tok}")
        proc, tunnel_url, tunnel_err = start_quick_tunnel(actual_port)
        if proc is not None:
            baxx._ui_tunnel_proc = proc
        if tunnel_url:
            baxx._ui_remote_url = tunnel_url
            print(f"  Mobile URL  : {tunnel_url}/?token={tok}")
            if tunnel_err:
                print(f"  Note        : {tunnel_err}")
                print("                If mobile shows DNS/NXDOMAIN error, wait 20s and refresh, or use same-Wi-Fi bind:")
                print("                BAXX_UI_BIND=0.0.0.0 baxx ui remote")
            else:
                print("  Open Mobile URL on your phone (DNS verified; works behind Wi-Fi NAT/firewalls).")
        else:
            print(f"  Tunnel auto-start skipped ({tunnel_err}).")
            print("  To create an outbound HTTPS tunnel (no root/port-forwarding needed), install cloudflared once:")
            print("    mkdir -p /home/mohith/Project/Baxx/models/bin")
            print("    curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /home/mohith/Project/Baxx/models/bin/cloudflared")
            print("    chmod +x /home/mohith/Project/Baxx/models/bin/cloudflared")
            print(f"  Then run in another terminal (or rerun `/ui remote` after installing):")
            print(f"    cloudflared tunnel --url http://127.0.0.1:{actual_port}")
            print(f"  And open: https://<your-tunnel>.trycloudflare.com/?token={tok}")
    else:
        opened = False
        detail = "headless"
        if not no_browser:
            opened, detail = launch_ai_profile_ui(baxx, srv, url)
        if opened:
            print(f"  Opened exclusively in AI Browser Profile ({detail}).")
            print("  Personal browsers are blocked from accessing this local Web UI.")
        else:
            print(f"  Local browser auto-launch skipped ({detail}). Open this URL locally.")
    if not keep_open:
        print("  (Closes automatically on your next prompt, /ui stop, /exit, or 'Close & Lock UI' in browser. Use '/ui keep' to keep it open.)\n")
    else:
        print("  (Running in keep-open mode until '/ui stop' or '/exit'.)\n")


def _cmd_account(baxx, rest: str):
    """List, switch, create, rename, or delete isolated accounts (/account [list|use|create|rename|delete])."""
    from core.accounts import AccountManager

    am = getattr(baxx, "account_manager", None)
    if am is None:
        am = AccountManager()
        baxx.account_manager = am

    text = (rest or "").strip()
    parts = text.split(maxsplit=1) if text else ["list"]
    action = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    print()
    if action in ("list", "ls", "show", "status"):
        active = am.get_active()
        print(f"  Active Account: {active.name} ({active.id})")
        for a in am.list_accounts():
            marker = "*" if a.id == active.id else " "
            scope = "general tools only" if a.general_only else "all tools"
            print(f"  [{marker}] {a.id}: {a.name} — {a.description} ({scope})")
    elif action in ("use", "switch", "activate"):
        if not arg:
            print("Usage: /account use <account_id>")
        else:
            try:
                if hasattr(baxx, "switch_account"):
                    a = baxx.switch_account(arg)
                else:
                    a = am.set_active(arg)
                print(f"  Switched to Account: {a.name} ({a.id})")
            except KeyError as exc:
                print(f"  {exc}")
    elif action in ("create", "new", "add"):
        a = am.create_account(name=arg, activate=True)
        if hasattr(baxx, "switch_account"):
            baxx.switch_account(a.id)
        print(f"  Created & activated Account: {a.name} ({a.id}) [general tools only]")
    elif action == "rename":
        rtoks = arg.split(maxsplit=1)
        if len(rtoks) < 2:
            print("Usage: /account rename <account_id> <new_name>")
        else:
            try:
                a = am.rename_account(rtoks[0], rtoks[1])
                print(f"  Renamed account {a.id} to: {a.name}")
            except (KeyError, ValueError) as exc:
                print(f"  {exc}")
    elif action in ("delete", "rm"):
        if not arg:
            print("Usage: /account delete <account_id>")
        else:
            try:
                ok = am.delete_account(arg, purge_data=True)
                if ok and hasattr(baxx, "switch_account"):
                    baxx.switch_account(am.get_active().id)
                print(f"  Deleted account {arg!r}." if ok else f"  Account {arg!r} not found.")
            except ValueError as exc:
                print(f"  {exc}")
    else:
        print("Usage: /account [list|use <id>|create [name]|rename <id> <name>|delete <id>]")
    print()


def _cmd_persona(baxx, rest):
    pm = getattr(baxx, "persona", None)
    if pm is None:
        from core.persona import PersonaManager
        pm = PersonaManager()
        baxx.persona = pm

    tokens = rest.strip().split(None, 1)
    action = tokens[0].lower() if tokens else "show"
    arg = tokens[1].strip() if len(tokens) > 1 else ""

    print()
    if action in ("show", "status", ""):
        s = pm.state
        print(f"  User Name:       {s.user_name or '(unknown)'}")
        print(f"  Location:        {s.location or '(unset)'}")
        print(f"  Tone:            {s.tone}")
        print(f"  Expressiveness:  {s.expressiveness}")
        print(f"  Current Mood:    {s.mood}")
        print(f"  Emojis/ASCII:    emojis={'on' if s.use_emojis else 'off'}, ascii_art={'on' if s.use_ascii_art else 'off'}")
        if s.learned_preferences:
            print(f"  Preferences ({len(s.learned_preferences)}):")
            for pref in s.learned_preferences[-5:]:
                print(f"    - {pref}")
    elif action == "tone":
        if not arg:
            from core.persona import VALID_TONES
            print(f"Usage: /persona tone <{'|'.join(VALID_TONES)}>")
        else:
            try:
                s = pm.set_tone(arg)
                print(f"  Updated tone to: {s.tone}")
            except ValueError as exc:
                print(f"  {exc}")
    elif action in ("express", "expressiveness"):
        if not arg:
            from core.persona import VALID_EXPRESSIVENESS
            print(f"Usage: /persona express <{'|'.join(VALID_EXPRESSIVENESS)}>")
        else:
            try:
                s = pm.set_expressiveness(arg)
                print(f"  Updated expressiveness to: {s.expressiveness} (emojis={'on' if s.use_emojis else 'off'}, ascii_art={'on' if s.use_ascii_art else 'off'})")
            except ValueError as exc:
                print(f"  {exc}")
    elif action == "name":
        try:
            s = pm.set_user_name(arg)
            print(f"  Updated user name to: {s.user_name or '(cleared)'}")
        except ValueError as exc:
            print(f"  {exc}")
    elif action in ("city", "location"):
        try:
            s = pm.set_location(arg)
            print(f"  Updated location to: {s.location or '(cleared)'}")
        except ValueError as exc:
            print(f"  {exc}")
    elif action in ("emoji", "emojis"):
        low_arg = arg.lower()
        if low_arg in ("on", "true", "yes", "enable"):
            s = pm.set_use_emojis(True)
            print("  Updated emojis: on (rare/natural only, never repeated every reply)")
        elif low_arg in ("off", "false", "no", "disable"):
            s = pm.set_use_emojis(False)
            print("  Updated emojis: off (plain text only)")
        else:
            print("Usage: /persona emojis <on|off>")
    elif action == "reset":
        pm.reset()
        print("  Reset persona state to defaults.")
    else:
        print("Usage: /persona [show|tone <val>|express <high|medium|low>|emojis <on|off>|name <val>|city <val>|reset]")
    print()


def _cmd_report(baxx, rest: str):
    """Store or inspect full debugging reports (/report [note|list|show <id|latest>|clear])."""
    from core.reports import ReportManager, VALID_REPORT_REASONS, build_debug_snapshot

    rm = getattr(baxx, "report_manager", None)
    if rm is None:
        paths = getattr(baxx, "account_paths", None)
        rm = ReportManager(path=paths.reports_file if paths else None)
        baxx.report_manager = rm

    text = (rest or "").strip()
    parts = text.split(maxsplit=1) if text else []
    action = parts[0].lower() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    print()
    if action in ("list", "ls"):
        items = rm.list_reports(limit=20)
        if not items:
            print(f"  No debug reports stored in {rm.path}.")
        else:
            print(f"  Stored Debug Reports ({len(items)}) in {rm.path}:")
            for item in items:
                p_snip = str(item.get("prompt") or "")[:48].replace("\n", " ")
                ce = item.get("coding_execution") or {}
                ce_note = f" failed={len(ce.get('failed_items') or [])}" if ce else ""
                print(
                    f"  • {item.get('report_id')} [{item.get('reason')}] "
                    f"route={item.get('route') or 'unknown'}{ce_note} prompt={p_snip!r}"
                )
    elif action in ("show", "inspect", "view"):
        target = arg or "latest"
        items = rm.list_reports(limit=50)
        entry = (items[0] if items else None) if target == "latest" else rm.get_report(target)
        if entry is None:
            print(f"  Report {target!r} not found.")
        else:
            import json as _json
            print(_json.dumps(entry, indent=2, ensure_ascii=False))
    elif action == "clear":
        ok = rm.clear_reports()
        print("  Cleared debug reports for active account." if ok else "  No report file to clear.")
    else:
        reason = "incorrect_output"
        note = text
        if action in VALID_REPORT_REASONS:
            reason = action
            note = arg
        if hasattr(baxx, "report_last"):
            saved = baxx.report_last(reason=reason, note=note)
        else:
            trace = getattr(baxx, "_last_turn_trace", None) or getattr(baxx, "_current_trace", None)
            entry = build_debug_snapshot(baxx, reason=reason, note=note, trace=trace)
            saved = rm.save_report(entry)
        tel = saved.get("telemetry") or {}
        print(f"  Saved Debug Report : {saved.get('report_id')}")
        print(f"  Account / Route    : {(saved.get('account') or {}).get('id', 'account_1')} / {saved.get('route') or 'unknown'}")
        print(f"  Tools / MCP Active : {len([t for t in saved.get('tools', []) if t.get('active')])} active tools, {len([m for m in saved.get('mcp_servers', []) if m.get('enabled')])} enabled MCP servers")
        print(f"  Telemetry          : {tel.get('total_tokens', 0)} tokens, {tel.get('total_time_ms', 0)} ms")
        print(f"  Stored at          : {rm.path}")
    print()


def _cmd_priority(baxx, rest):
    """View or set Baxx resource priority (/priority [low|mid|high|status])."""
    from core.compute.resource_mode import get_resource_profile, resolve_resource_mode, save_resource_mode

    arg = (rest or "").strip().lower()
    print()
    if arg and arg not in ("status", "show", "info"):
        try:
            rt = getattr(baxx, "runtime", None)
            if rt is not None and hasattr(rt, "apply_resource_mode"):
                res = rt.apply_resource_mode(arg, restart=True)
                prof = res["profile"]
                rnote = " (restarted llama-server)" if res.get("restarted") else ""
            else:
                saved = save_resource_mode(arg)
                prof = get_resource_profile(saved)
                rnote = ""
            print(f"  Resource priority set to: {prof['label']}{rnote}")
            print(
                f"  Settings: accel={prof['accelerator']} | threads={prof['threads']} | "
                f"ctx={prof['context_size']} | nice={prof['nice_level']} | rag={prof['rag_device']} | "
                f"browser_headless={prof['browser_headless']}"
            )
        except ValueError as exc:
            print(f"  {exc}")
    else:
        rt = getattr(baxx, "runtime", None)
        has_gpu = False
        if rt is not None and getattr(rt, "compute", None) is not None:
            snap = rt.compute.refresh()
            has_gpu = any(
                getattr(d, "available", False) and getattr(d.accelerator, "value", "cpu") != "cpu"
                for d in getattr(snap, "devices", ())
            )
        prof = get_resource_profile(resolve_resource_mode(), has_gpu=has_gpu)
        print(f"  Resource priority: {prof['label']} (gpu_available={has_gpu})")
        print(
            f"  Settings: accel={prof['accelerator']} | threads={prof['threads']} | "
            f"ctx={prof['context_size']} | nice={prof['nice_level']} | rag={prof['rag_device']} | "
            f"browser_headless={prof['browser_headless']}"
        )
        print("  Switch anytime: /priority low | /priority mid | /priority high")
    print()


def _cmd_privacy(baxx, rest):
    """View or set BAXX_PRIVACY_LEVEL for cloud API fallback (/privacy [local_only|no_training|any_free|any])."""
    from core.setup_wizard import cloud_fallback_status, set_privacy_level

    arg = (rest or "").strip().lower()
    print()
    if arg:
        try:
            st = set_privacy_level(arg)
            print(f"  Privacy level set to : {st['privacy_level']}")
        except ValueError as exc:
            print(f"  Error: {exc}")
            print()
            return
    else:
        st = cloud_fallback_status()
        print(f"  Privacy level        : {st['privacy_level']}  (options: {', '.join(st['valid_privacy_levels'])})")
    provs = ", ".join(st["cloud_providers_configured"]) or "(none — set API keys in env)"
    state = "ACTIVE" if st["cloud_fallback_enabled"] else "BLOCKED"
    print(f"  Cloud providers (env): {provs}")
    print(f"  Cloud coding fallback: {state}")
    print()


def _cmd_chats(baxx, rest):
    """CLI handler for /chats [list|new|use|finish|save|delete]."""
    from core.chats import ChatStore

    cs = getattr(baxx, "chat_store", None)
    if cs is None:
        paths = getattr(baxx, "account_paths", None)
        cs = ChatStore(chats_dir=paths.chats_dir if paths else None)
        baxx.chat_store = cs

    text = (rest or "").strip()
    parts = text.split(maxsplit=1) if text else []
    action = parts[0].lower() if parts else "list"
    arg = parts[1].strip() if len(parts) > 1 else ""

    print()
    if action in ("list", "ls", ""):
        view = cs.list_view()
        active_id = view["active_id"]
        recent = view["recent"]
        archived = view["archived"]
        print(f"  Recent Chats (showing up to {len(recent)} / 5 latest):")
        for c in recent:
            mark = "*" if c["id"] == active_id else " "
            saved = " [saved]" if c.get("saved") else ""
            print(f"  {mark} {c['id']}  {c.get('title', 'New Chat')} ({c.get('message_count', 0)} msgs){saved}")
        if archived:
            print(f"  Archived (gzip compressed to save space): {len(archived)} older chat(s)")
            for c in archived[:10]:
                saved = " [saved]" if c.get("saved") else ""
                print(f"    - {c['id']}  {c.get('title', 'Chat')} ({c.get('message_count', 0)} msgs, .json.gz){saved}")
    elif action in ("new", "create", "start"):
        from core.chats import PendingFeedbackError
        try:
            new_chat, prev_summary = cs.start_new_chat(require_feedback=True)
        except PendingFeedbackError as exc:
            summ = exc.summary or {}
            print(f"  Cannot jump to a new chat yet: '{summ.get('title', summ.get('id', 'current chat'))}' is not closed.")
            print(f"  Summary: {summ.get('summary', '')}")
            print(f"  Please submit feedback first: `/chats save {summ.get('id', '')}` | `/chats remember {summ.get('id', '')}` | `/chats delete {summ.get('id', '')}`.")
            print()
            return
        if hasattr(baxx, "sync_conversation_from_chat"):
            baxx.sync_conversation_from_chat([])
        if prev_summary:
            print(f"  Previous chat ended: {prev_summary['id']} — {prev_summary.get('title')}")
            print(f"  Summary: {prev_summary.get('summary')}")
        print(f"  Active chat: {new_chat['id']} ({new_chat.get('title', 'New Chat')})")
    elif action in ("use", "switch", "open"):
        if not arg:
            print("  Usage: /chats use <chat_id>")
        else:
            try:
                chat = cs.switch_chat(arg)
                if hasattr(baxx, "sync_conversation_from_chat"):
                    baxx.sync_conversation_from_chat(chat.get("messages") or [])
                note = " [uncompressed from .json.gz]" if chat.get("was_compressed") else ""
                print(f"  Switched to chat {chat['id']}: {chat.get('title')} ({len(chat.get('messages') or [])} msgs){note}")
            except KeyError as exc:
                print(f"  {exc}")
    elif action in ("finish", "end", "summary", "summarize"):
        target = arg or cs.get_active_chat()["id"]
        try:
            summ = cs.summarize_chat(target)
            print(f"  Chat Summary ({summ['id']} — {summ.get('title')}):")
            print(f"  {summ.get('summary')}")
            print(f"  Choose: `/chats save {summ['id']}` to save, or `/chats delete {summ['id']}` to delete.")
        except KeyError as exc:
            print(f"  {exc}")
    elif action in ("save", "keep"):
        target = arg or cs.get_active_chat()["id"]
        try:
            saved = cs.save_chat(target)
            print(f"  Saved chat {saved['id']}: {saved.get('title')}")
        except KeyError as exc:
            print(f"  {exc}")
    elif action in ("rename", "title"):
        rparts = arg.split(maxsplit=1) if arg else []
        if len(rparts) < 2:
            print("  Usage: /chats rename <chat_id> <new title>")
        else:
            try:
                updated = cs.rename_chat(rparts[0], rparts[1])
                print(f"  Renamed chat {updated['id']} -> {updated.get('title')}")
            except (KeyError, ValueError) as exc:
                print(f"  {exc}")
    elif action in ("search", "find", "grep"):
        hits = cs.search_chats(arg)
        if not hits:
            print(f"  No chats matching {arg!r}.")
        else:
            print(f"  Matching Chats ({len(hits)}):")
            for c in hits:
                comp = " [.json.gz]" if c.get("compressed") else ""
                print(f"  • {c['id']}  {c.get('title')}{comp} — {c.get('snippet')}")
    elif action in ("remember", "promote", "takeaway"):
        rparts = arg.split(maxsplit=1) if arg else []
        if rparts and rparts[0].startswith("chat_"):
            cid = rparts[0]
            custom_note = rparts[1] if len(rparts) > 1 else ""
        else:
            cid = cs.get_active_chat()["id"]
            custom_note = arg
        try:
            takeaway = (custom_note or "").strip() or cs.suggest_takeaway(cid)
            stored = False
            mem = getattr(baxx, "memory", None)
            if mem is not None and hasattr(mem, "remember"):
                stored = bool(mem.remember(takeaway, category="chat_takeaway"))
            cs.save_chat(cid)
            print(f"  Chat {cid} saved." + (" Stored takeaway in long-term memory." if stored else " Takeaway already in memory or skipped."))
            print(f"  Takeaway: {takeaway}")
        except (KeyError, PermissionError) as exc:
            print(f"  {exc}")
    elif action in ("delete", "del", "rm", "remove"):
        target = arg or cs.get_active_chat()["id"]
        ok = cs.delete_chat(target)
        if ok:
            active = cs.get_active_chat()
            if hasattr(baxx, "sync_conversation_from_chat"):
                baxx.sync_conversation_from_chat(active.get("messages") or [])
            print(f"  Deleted chat {target}. Active chat is now {active['id']}.")
        else:
            print(f"  Chat {target!r} not found.")
    else:
        print("  Usage: /chats [list | new | use <id> | finish [id] | save [id] | rename <id> <title> | search <q> | remember [id] | delete [id]]")
    print()


def _cmd_pack(baxx, rest: str):
    """Pack workspace repository context into compact Markdown (/pack [subdir] [--full] [--max-chars N] [--out file.md])."""
    import shlex
    from core.config import BASE_DIR
    from tools.mcp_servers.code_intel_mcp import get_code_root, tool_pack_repo

    try:
        tokens = shlex.split(rest or "")
    except ValueError as exc:
        print(f"  Invalid /pack arguments: {exc}")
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
            print("Usage: /pack [subdir] [--compressed|--full] [--max-chars N] [--out path.md]")
            return
        elif not tok.startswith("-"):
            subdir = tok
        else:
            print(f"  Unknown option {tok!r}. Usage: /pack [subdir] [--compressed|--full] [--max-chars N] [--out path.md]")
            return
        i += 1

    args: dict[str, object] = {"subdir": subdir, "mode": mode}
    if max_chars is not None:
        args["max_chars"] = max_chars

    res = tool_pack_repo(args)
    print()
    print(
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
        print(f"  Saved repo pack to: {cand}")
    else:
        print()
        print(res["packed"])
    print()


def _prompt_secret(label: str, *, baxx=None) -> str:
    import getpass
    import sys as _sys
    if baxx is not None and getattr(baxx, "_in_web_ui", False):
        raise RuntimeError("WEB_UI_SECRET_PROMPT_BLOCKED")
    if _sys.stdin.isatty():
        return getpass.getpass(label)
    return input(label)


def _get_vault_stack(baxx):
    sv = getattr(baxx, "secret_vault", None)
    if sv is None:
        from core.vault import SecretVault
        ap = getattr(baxx, "account_paths", None)
        if ap is not None:
            sv = SecretVault(path=ap.vault_secrets_file, obsidian_dir=ap.vault_dir)
        else:
            sv = SecretVault()
        baxx.secret_vault = sv
    return sv


def _cmd_vault(baxx, rest: str):
    """Manage AES-256-GCM SecretVault & safe Obsidian index (/vault [status|init|unlock|lock|list|set|get|add-api|add-login|add-secret|delete|sync-obsidian|reset])."""
    import shlex
    from core.vault import VaultAuthError, VaultError, VaultLockedError

    def _emit_vault_step(action_name: str, summary: str) -> None:
        fn = getattr(baxx, "_trace_step", None)
        if callable(fn):
            try:
                fn("vault", "core/subsystem_commands.py:_cmd_vault", f"/vault {action_name}: {summary}")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)

    def _print_vault_lock_hint(st: dict) -> None:
        if not st.get("initialized"):
            print("  Vault is not initialized yet. Run `/vault init` in CLI or create a vault in Setup → Vault.")
        else:
            cnt = int(st.get("entries_count") or 0)
            print(
                f"  Vault is LOCKED ({cnt} encrypted entry/entries). "
                "Unlock in Setup → Vault or run `/vault unlock` in CLI first."
            )

    sv = _get_vault_stack(baxx)
    try:
        tokens = shlex.split(rest or "")
    except ValueError as exc:
        print()
        print(f"  Invalid /vault arguments: {exc}")
        print()
        return

    raw_action = tokens[0].lower() if tokens else "status"
    alias_map = {
        "ls": "list",
        "set": "add-secret",
        "add": "add-secret",
        "rm": "delete",
        "remove": "delete",
        "del": "delete",
        "info": "get",
        "show": "get",
    }
    action = alias_map.get(raw_action, raw_action)
    args = tokens[1:]
    in_web_ui = bool(getattr(baxx, "_in_web_ui", False))

    print()
    try:
        if action == "status":
            st = sv.status()
            print(f"  Vault File   : {st['path']}")
            print(f"  Initialized  : {st['initialized']}")
            print(f"  State        : {'UNLOCKED' if st['unlocked'] else 'LOCKED'}")
            if st["unlocked"]:
                print(f"  Auto-lock in : {st['ttl_remaining_s']}s")
            print(f"  Entries      : {st['entries_count']}")
            _emit_vault_step("status", "UNLOCKED" if st["unlocked"] else "LOCKED")
        elif action == "init":
            st0 = sv.status()
            if st0.get("initialized"):
                print("  SecretVault is already initialized. Run `/vault unlock` (or `/vault reset RESET_VAULT`).")
                _emit_vault_step("init", "already_initialized")
                print()
                return
            if not args and in_web_ui:
                print("  For passphrase privacy, initialize SecretVault in the Setup → Vault tab (masked input), or run `/vault init` in CLI.")
                _emit_vault_step("init", "directed_to_web_ui")
                print()
                return
            p1 = args[0] if args else _prompt_secret("Create vault master passphrase (>=6 chars): ", baxx=baxx)
            if not args:
                p2 = _prompt_secret("Confirm passphrase: ", baxx=baxx)
                if p1 != p2:
                    print("  Passphrases did not match.")
                    print()
                    return
            st = sv.init_vault(p1)
            bm = getattr(baxx, "browser_manager", None)
            if bm is not None:
                bm.sync_ui_cookies_to_vault()
            print(f"  Encrypted vault initialized and unlocked ({st['path']}, 0600).")
            _emit_vault_step("init", "initialized")
        elif action == "unlock":
            st0 = sv.status()
            if not st0.get("initialized"):
                print("  Vault is not initialized yet. Run `/vault init` in CLI or create a vault in Setup → Vault.")
                _emit_vault_step("unlock", "not_initialized")
                print()
                return
            if not args and in_web_ui:
                print("  For passphrase privacy, unlock SecretVault in the Setup → Vault tab (masked input), or run `/vault unlock` in CLI.")
                _emit_vault_step("unlock", "directed_to_web_ui")
                print()
                return
            pw = args[0] if args else _prompt_secret("Vault master passphrase: ", baxx=baxx)
            st = sv.unlock(pw)
            bm = getattr(baxx, "browser_manager", None)
            if bm is not None:
                bm.sync_ui_cookies_to_vault()
                bm.restore_vault_cookies_to_ui()
            print(f"  Vault unlocked ({st['entries_count']} entries, auto-locks in {st['ttl_remaining_s']}s).")
            _emit_vault_step("unlock", f"unlocked ({st['entries_count']} entries)")
        elif action == "lock":
            bm = getattr(baxx, "browser_manager", None)
            if bm is not None:
                if sv.is_unlocked():
                    bm.sync_ui_cookies_to_vault()
                bm._wipe_transient_state()
            sv.lock()
            mcp_mgr = getattr(baxx, "mcp_manager", None)
            if mcp_mgr is not None:
                mcp_mgr.disconnect_vault_servers()
            print("  SecretVault locked, AI browser cookies synced, and decrypted keys cleared from memory.")
            _emit_vault_step("lock", "locked")
        elif action == "list":
            st0 = sv.status()
            if not st0.get("unlocked"):
                _print_vault_lock_hint(st0)
                _emit_vault_step("list", "locked")
            else:
                items = sv.list_entries()
                if not items:
                    print("  No credentials stored in vault yet.")
                else:
                    print(f"  Vault Entries ({len(items)}, redacted):")
                    for item in items:
                        hosts = ", ".join(item["pinned_hosts"]) if item["pinned_hosts"] else "-"
                        print(f"  • {item['handle']} [{item['kind']}] user={item['username'] or '-'} hosts={hosts}")
                _emit_vault_step("list", f"{len(items)} entries")
        elif action == "get":
            if not args:
                print("Usage: /vault get <name>")
            else:
                st0 = sv.status()
                if not st0.get("unlocked"):
                    _print_vault_lock_hint(st0)
                    _emit_vault_step("get", "locked")
                else:
                    meta = sv.get_metadata(args[0])
                    if not meta:
                        print(f"  No vault entry found for {args[0]!r}.")
                        _emit_vault_step("get", "not_found")
                    else:
                        hosts = ", ".join(meta["pinned_hosts"]) if meta["pinned_hosts"] else "-"
                        print(f"  Handle  : {meta['handle']}")
                        print(f"  Kind    : {meta['kind']}")
                        print(f"  User    : {meta['username'] or '-'}")
                        print(f"  Hosts   : {hosts}")
                        print(f"  URL     : {meta['url'] or '-'}")
                        print("  Secret  : [REDACTED — use Setup → Vault → Reveal in UI to view]")
                        _emit_vault_step("get", meta["handle"])
        elif action == "add-api":
            if len(args) < 2:
                print("Usage: /vault add-api <name> <url_or_host> [api_key]")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("add-api", "locked")
            elif len(args) < 3 and in_web_ui:
                print("  Pass the API key or add it in Setup → Vault → '+ Add Password / API Key' (masked input).")
            else:
                name, target = args[0], args[1]
                key = args[2] if len(args) >= 3 else _prompt_secret(f"API key for {name}: ", baxx=baxx)
                pinned = [target] if "://" not in target else None
                url = target if "://" in target else ""
                meta = sv.set_entry(name, "api_key", {"api_key": key}, url=url, pinned_hosts=pinned)
                mgr = getattr(baxx, "web_api_manager", None)
                linked = mgr.link_vault_api(name, url=url) if mgr is not None else None
                extra = f" Auto-enabled Web API `{linked['name']}`." if linked else ""
                print(f"  Saved encrypted API key {meta['handle']} (hosts: {meta['pinned_hosts']}). Obsidian index synced.{extra}")
                _emit_vault_step("add-api", meta["handle"])
        elif action == "add-login":
            if len(args) < 3:
                print("Usage: /vault add-login <name> <login_url> <username> [password]")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("add-login", "locked")
            elif len(args) < 4 and in_web_ui:
                print("  Pass the password or add it in Setup → Vault → '+ Add Password / API Key' (masked input).")
            else:
                name, url, user = args[0], args[1], args[2]
                pwd = args[3] if len(args) >= 4 else _prompt_secret(f"Password for {user}@{url}: ", baxx=baxx)
                meta = sv.set_entry(name, "login", {"password": pwd}, url=url, username=user)
                print(f"  Saved encrypted login {meta['handle']} for {user}. Obsidian index synced.")
                _emit_vault_step("add-login", meta["handle"])
        elif action == "add-secret":
            if not args:
                print("Usage: /vault add-secret <name> [value]  (aliases: /vault set, /vault add)")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("add-secret", "locked")
            elif len(args) < 2 and in_web_ui:
                print("  Pass the value or add it in Setup → Vault → '+ Add Password / API Key' (masked input).")
            else:
                val = args[1] if len(args) >= 2 else _prompt_secret(f"Secret value for {args[0]}: ", baxx=baxx)
                meta = sv.set_entry(args[0], "secret", {"value": val})
                print(f"  Saved encrypted secret {meta['handle']}.")
                _emit_vault_step("add-secret", meta["handle"])
        elif action == "delete":
            if not args:
                print("Usage: /vault delete <name>  (aliases: rm, remove)")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("delete", "locked")
            else:
                ok = sv.delete_entry(args[0])
                print(f"  Deleted {args[0]!r}: {ok}")
                _emit_vault_step("delete", f"{args[0]}={ok}")
        elif action == "sync-obsidian":
            if not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("sync-obsidian", "locked")
            else:
                res = sv.sync_obsidian_index()
                print(f"  {res} (redacted handles only — zero raw secrets written).")
                _emit_vault_step("sync-obsidian", "synced")
        elif action == "reset":
            if not args and in_web_ui:
                print("  Pass `RESET_VAULT` (`/vault reset RESET_VAULT`) or use the Reset Vault button in Setup → Vault.")
                print()
                return
            confirm = args[0] if args else _prompt_secret("Type RESET_VAULT to permanently delete secrets.vault.enc: ", baxx=baxx)
            if confirm != "RESET_VAULT":
                print("  Cancelled (passphrase vault not deleted).")
                _emit_vault_step("reset", "cancelled")
            else:
                st = sv.reset_vault()
                mcp_mgr = getattr(baxx, "mcp_manager", None)
                if mcp_mgr is not None:
                    mcp_mgr.disconnect_vault_servers()
                print(f"  Vault reset cleanly (initialized={st['initialized']}). Run `/vault init` to set a new passphrase.")
                _emit_vault_step("reset", "reset")
        else:
            print(
                "Usage: /vault [status|init|unlock|lock|list|get|set|add-api|add-login|add-secret|delete|sync-obsidian|reset]"
            )
    except (VaultAuthError, VaultLockedError, VaultError, ValueError, KeyError) as exc:
        print(f"  {exc}")
        _emit_vault_step(action, f"error: {type(exc).__name__}")
    except RuntimeError as exc:
        if "WEB_UI_SECRET_PROMPT_BLOCKED" in str(exc):
            print("  Interactive passphrase prompt is disabled in Web UI chat; use the Setup → Vault tab.")
        else:
            raise
    print()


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

    print()
    if action == "list":
        for a in mgr.list_apis():
            st = "ON " if a["enabled"] else "OFF"
            print(f"  [{st}] {a['name']:<14} auth={a['auth_type']:<6} cred={a['credential_source']} quota={a['rpd_used']}/{a['rpd_limit']}")
    elif action == "enable":
        if not args:
            print("Usage: /api enable <name>")
        else:
            out = mgr.set_enabled(args[0], True)
            print(f"  Enabled Web API {out['name']!r} (credential: {out['credential_source']}).")
    elif action == "disable":
        if not args:
            print("Usage: /api disable <name>")
        else:
            out = mgr.set_enabled(args[0], False)
            print(f"  Disabled Web API {out['name']!r}.")
    elif action == "add":
        if len(args) < 2:
            print("Usage: /api add <name> <base_url> [none|bearer|header|query] [vault:<handle>|env:<VAR>] [header_param] [search|research|finance|rest]")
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
            print(f"  Registered Web API {out['name']!r} [{out['kind']}] -> {out['base_url']} (hosts: {out['allowed_hosts']}).")
    elif action == "test":
        if not args:
            print("Usage: /api test <name>")
        else:
            res = mgr.test_api(args[0])
            print(" ", json.dumps(res, indent=2))
    elif action == "call":
        if not args:
            print("Usage: /api call <name> [endpoint_or_query]")
        else:
            ep = args[1] if len(args) >= 2 else ""
            res = mgr.call(args[0], ep)
            print(" ", json.dumps(res["data"], indent=2, ensure_ascii=False)[:2500])
    elif action == "directory":
        if args and args[0].lower() in ("search", "find") and len(args) >= 2:
            args = args[1:]
        q = " ".join(args).strip()
        items = mgr.search_directory(query=q)
        if not items:
            print(f"  No directory APIs matched {q!r}." if q else "  Directory is empty.")
        else:
            for it in items[:25]:
                st = "INSTALLED" if it.get("installed") else "AVAILABLE"
                print(f"  [{st}] {it['name']:<22} ({it['category']:<9}) {it['display_name']} — {it['base_url']}")
            if len(items) > 25:
                print(f"  ... showing 25 of {len(items)} matches (narrow with `/api directory <keyword>`).")
    elif action == "install":
        if not args:
            print("Usage: /api install <directory_preset_name>")
        else:
            out = mgr.install_from_directory(args[0])
            print(f"  Installed & enabled {out['name']!r} -> {out['base_url']}")
    elif action == "sync-catalog":
        res = mgr.sync_public_apis()
        print(f"  Synced {res.get('synced_count', 0)} public-apis entries into {res.get('cache_path')}.")
    else:
        print("Usage: /api [list|add|enable|disable|test|call|directory|install|sync-catalog]")
    print()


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

    print()
    if action == "status":
        if bm.secret_vault is not None and bm.secret_vault.is_unlocked():
            bm.sync_ui_cookies_to_vault()
        st = bm.status()
        for k, v in st.items():
            print(f"  {k:<22}: {v}")
    elif action == "open":
        url = args[0] if args else "https://github.com"
        res = bm.open_url_in_ai_profile(url)
        print(" ", res)
    elif action == "sync":
        up = bm.sync_ui_cookies_to_vault()
        dn = bm.restore_vault_cookies_to_ui()
        print("  Sync Firefox -> Vault:", up)
        print("  Restore Vault -> Firefox:", dn)
    elif action == "login":
        url = args[0] if args else "https://github.com"
        print("  Opening isolated Baxx AI browser profile for sign-in (cookies auto-store when Vault is unlocked)...")
        res = bm.open_login_session(url)
        print(" ", res)
    elif action in ("fetch", "surf"):
        if not args:
            print(f"Usage: /browser {action} <url>" + (" [topic]" if action == "surf" else ""))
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
                    print(baxx._handle_captcha_challenge(err))
                else:
                    print(f"  CAPTCHA verification required at {err.url}. Please solve it in `/browser open {err.url}`.")
            elif not pages:
                print(f"  Could not extract content from {url}.")
            else:
                if hasattr(baxx, "_synthesize_browser_pages"):
                    print(baxx._synthesize_browser_pages(topic or url, pages))
                else:
                    print(f"  Title: {pages[0].get('title')} | URL: {pages[0].get('url')}")
                    print()
                    print((pages[0].get("text") or "")[:2000])
    elif action == "agent":
        if len(args) < 2:
            print("Usage: /browser agent <url> <goal>")
        else:
            from core.browser import CaptchaChallengeError
            from core.browser_agent import run_comet_lite_browse

            target_u = args[0]
            goal = " ".join(args[1:]).strip()
            try:
                ares = run_comet_lite_browse(baxx, target_u, goal, max_steps=5)
                print(f"  [engine={ares.get('engine')} headless={ares.get('headless')} ({ares.get('visibility_reason')})]")
                print()
                print(ares.get("answer") or "(done)")
            except CaptchaChallengeError as exc:
                print(baxx._handle_captcha_challenge(exc) if hasattr(baxx, "_handle_captcha_challenge") else str(exc))
    elif action in ("watch", "auto", "visible", "headless"):
        mode = action if action in ("auto", "visible", "headless") else (args[0].lower() if args else "status")
        if mode == "status":
            st = bm.status()
            print(f"  watch_mode={st.get('watch_mode')} | effective_headless={st.get('effective_headless')} ({st.get('visibility_reason')})")
        else:
            try:
                res = bm.set_watch_mode(mode)
                print(" ", res)
            except Exception as exc:
                print(f"  Error: {exc}")
    elif action == "vault-login":
        if not args:
            print("Usage: /browser vault-login <vault_entry_name> [url]")
        else:
            res = bm.login_with_vault(args[0], args[1] if len(args) >= 2 else None)
            print(" ", res)
    elif action == "clear":
        ok = bm.clear_session()
        print(f"  Cleared encrypted & local AI profile cookies/session: {ok}")
    else:
        print("Usage: /browser [status|open|login|sync|fetch|surf|agent|watch|vault-login|clear]")
    print()


def _cmd_curiosity(baxx, rest: str):
    """Toggle or inspect Baxx's gated curiosity engine (/curiosity [on|off|status|clear|mute <topic>|unmute <topic>])."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None:
        print("  Adaptive subsystem is not initialized.")
        return
    toks = rest.strip().split()
    act = toks[0].lower() if toks else "status"
    arg = toks[1].strip() if len(toks) > 1 else ""
    print()
    if act == "on":
        st = adp.curiosity.set_enabled(True)
        print(f"  Curiosity enabled (cooldown={st['cooldown_turns']} turns, max_queue={st.get('max_queue', 5)}, ttl={st.get('ttl_turns', 20)} turns, queued={len(st['queued'])}).")
    elif act == "off":
        adp.curiosity.set_enabled(False)
        print("  Curiosity disabled.")
    elif act == "clear":
        adp.curiosity.clear()
        print("  Cleared queued curiosity questions.")
    elif act == "mute" and arg:
        st = adp.curiosity.mute_topic(arg)
        print(f"  Muted curiosity topic '{arg}'. Muted total: {len(st.get('muted_topics') or [])}.")
    elif act == "unmute" and arg:
        adp.curiosity.unmute_topic(arg)
        print(f"  Unmuted curiosity topic '{arg}'.")
    else:
        st = adp.curiosity.status()
        print(
            f"  Enabled: {st['enabled']} | Cooldown: {st['turns_since_last']}/{st['cooldown_turns']}"
            f" | Queue: {len(st['queued'])}/{st.get('max_queue', 5)} (TTL {st.get('ttl_turns', 20)} turns)"
            f" | Answered: {st['answered_count']}"
        )
        muted = st.get("muted_topics") or []
        if muted:
            print(f"  Muted topics: {', '.join(muted)}")
        for q in st["queued"][:5]:
            why = f"  ({q['reason']})" if q.get("reason") else ""
            print(f"   - [{q['topic']}] {q['question']}{why}")
        stats = st.get("topic_stats") or {}
        if stats:
            summary = ", ".join(
                f"{k}(ask={v.get('asked', 0)},ans={v.get('answered', 0)},skip={v.get('skipped', 0)},dis={v.get('dismissed', 0)})"
                for k, v in sorted(stats.items())[:8]
            )
            print(f"  Topic stats: {summary}")
    print()


def _cmd_skill(baxx, rest: str):
    """Manage learned SKILL.md workflows (/skill [list|save <name> | <triggers> | <instructions>|delete <name>])."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None:
        print("  Adaptive subsystem is not initialized.")
        return
    raw = (rest or "").strip()
    parts = raw.split(maxsplit=1)
    act = parts[0].lower() if parts else "list"
    arg = parts[1].strip() if len(parts) > 1 else ""
    print()
    if act == "save":
        segs = [s.strip() for s in arg.split("|", 2)]
        if len(segs) < 3:
            print("  Usage: /skill save <name> | <trigger1, trigger2> | <instructions>")
        else:
            sk = adp.skills.save_skill(segs[0], triggers=segs[1], instructions=segs[2])
            print(f"  Saved SKILL.md '{sk['name']}' (triggers: {', '.join(sk['triggers'])})")
    elif act == "delete":
        ok = adp.skills.delete_skill(arg)
        print(f"  Deleted skill '{arg}': {ok}")
    else:
        skills = adp.skills.list_skills()
        if not skills:
            print("  No learned SKILL.md workflows saved yet.")
        for sk in skills:
            print(f"  - {sk['name']} ({', '.join(sk['triggers'])}): {sk['instructions'][:90]}")
    print()


def _cmd_adaptive(baxx, rest: str):
    """Inspect continuity context, skills, curiosity queue, and curated feedback dataset."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None:
        print("  Adaptive subsystem is not initialized.")
        return
    st = adp.status()
    ds = st["dataset"]
    print()
    print("  [Adaptive Continuity & Learning]")
    print("  Context brief:", st["continuity"]["brief"] or "(empty)")
    print("  Learned skills:", len(st["skills"]))
    print("  Curiosity queued/answered:", f"{len(st['curiosity']['queued'])} / {st['curiosity']['answered_count']}")
    print("  Feedback counts:", ds["feedback_counts"], "| Training pairs:", ds["training_pairs"])
    print()


def _cmd_eval(baxx, rest: str):
    """Run offline eval regression gate (/eval [--live])."""
    eg = getattr(baxx, "eval_gate", None)
    if eg is None:
        print("  EvalRegressionGate is not initialized.")
        return
    check_live = "--live" in (rest or "").lower()
    res = eg.run(candidate_label="cli", baxx=baxx, check_live_llm=check_live)
    print()
    status_lbl = "PASSED" if res["passed"] else "FAILED"
    print(f"  [Eval Gate: {status_lbl}] {res['passed_count']}/{res['total_count']} (score={res['score']})")
    for f_item in res.get("failed") or []:
        print(f"   - FAIL {f_item['name']}: {f_item['detail']}")
    print()


def _cmd_train(baxx, rest: str):
    """Manage dataset curation, local 1.5B QLoRA, and GGUF LoRA adapters (/train [status|collect|run|adapters|activate <file>|rollback])."""
    from core.training import detect_training_readiness

    curator = getattr(baxx, "curator", None)
    lora_mgr = getattr(baxx, "lora_manager", None)
    adp = getattr(baxx, "adaptive", None)
    if curator is None or lora_mgr is None:
        print("  Training subsystem is not initialized.")
        return
    toks = (rest or "").strip().split()
    act = toks[0].lower() if toks else "status"
    arg = " ".join(toks[1:]).strip() if len(toks) > 1 else ""
    print()
    if act in ("collect", "prepare", "export"):
        from core.agents.lessons import DEFAULT_LESSONS_PATH
        lessons_p = getattr(getattr(baxx, "account_paths", None), "root", None)
        man = curator.collect_and_export(
            skills=adp.skills.list_skills() if adp else None,
            lessons_path=os.environ.get("BAXX_CODING_LESSONS_FILE") or DEFAULT_LESSONS_PATH,
            chats_dir=getattr(getattr(baxx, "chat_store", None), "chats_dir", None),
        )
        print(f"  Curated {man['total_examples']} unique example(s): train={man['train_count']}, val={man['val_count']}")
        print(f"  7B Colab script: {man['colab_7b_script']}")
        if man.get("total_examples", 0) == 0:
            print("  Warning: 0 training examples exported (give 👍/Teach feedback or record lessons first).")
    elif act == "run":
        man = curator.load_manifest()
        res = lora_mgr.run_local_1_5b_qlora(
            man.get("train_file") or curator.train_path,
            force="--force" in (rest or "").lower(),
            runtime=getattr(baxx, "runtime", None),
            baxx=baxx,
        )
        print(" ", res)
    elif act == "adapters":
        items = lora_mgr.list_adapters()
        if not items:
            print(f"  No .gguf LoRA adapters in {lora_mgr.adapters_dir}")
        for it in items:
            mark = " [ACTIVE]" if it["active"] else ""
            print(f"  - {it['name']} ({it['size_mb']} MB){mark}")
    elif act == "activate":
        if not arg:
            print("  Usage: /train activate <adapter.gguf>")
        else:
            res = lora_mgr.activate_adapter(arg, runtime=getattr(baxx, "runtime", None), baxx=baxx)
            print(" ", res)
    elif act == "rollback":
        res = lora_mgr.rollback_or_clear(runtime=getattr(baxx, "runtime", None))
        print("  Active adapter now:", res.get("active_adapter") or "(none)")
    else:
        rd = detect_training_readiness()
        man = curator.load_manifest()
        print("  Readiness:", rd)
        print("  Dataset manifest:", man)
        print("  Active adapter:", lora_mgr.get_active_adapter() or "(none)")
        if man.get("total_examples", 0) == 0 and adp is not None:
            try:
                fstats = adp.feedback.stats()
                pending_pairs = int(fstats.get("training_pairs") or 0)
                if pending_pairs > 0:
                    print(f"  Note: {pending_pairs} training pair(s) ready in {fstats.get('dataset_file')}; run `/train prepare` to export train.jsonl / val.jsonl.")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    print()


def _cmd_traces(baxx, rest: str):
    """Inspect live and persisted execution traces (/traces [list [q]|show <id|latest>|last|clear])."""
    ts = getattr(baxx, "trace_store", None)
    if ts is None:
        from core.trace_store import TraceDocumentStore
        acct_paths = getattr(baxx, "account_paths", None)
        traces_dir = (acct_paths.root / "traces") if acct_paths is not None else None
        ts = TraceDocumentStore(traces_dir=traces_dir)
        baxx.trace_store = ts

    parts = (rest or "").strip().split(maxsplit=1)
    act = parts[0].lower() if parts else "list"
    arg = parts[1].strip() if len(parts) > 1 else ""
    if act in ("last", "latest"):
        act, arg = "show", "latest"

    print()
    if act == "clear":
        removed = ts.clear_documents()
        print(f"  Cleared {removed} trace file(s).")
    elif act == "show":
        target = arg or "latest"
        if target in ("latest", "last"):
            rows = ts.list_documents(limit=1)
            if not rows:
                print("  No saved traces yet.")
                print()
                return
            target = str(rows[0]["trace_id"])
        try:
            doc = ts.get_document(target)
        except (KeyError, ValueError) as exc:
            print(f"  Trace error: {exc}")
            print()
            return
        tr = doc["trace"]
        print(f"  Trace   : {doc['trace_id']} ({tr.get('timestamp_local') or tr.get('timestamp_utc')})")
        print(f"  Route   : {tr.get('route')} | Intent: {tr.get('intent')} | Duration: {tr.get('duration_ms')} ms")
        print(f"  Files   : {doc['md_file']}")
        tcalls = tr.get("tool_calls") or []
        print(f"  Tools   : {len(tcalls)} call(s)")
        for tc in tcalls[:12]:
            print(f"    - [{tc.get('stage')}] {tc.get('tool')}: status={tc.get('status')} ({tc.get('action')})")
        print("  Steps   :")
        for st in (tr.get("steps") or [])[:25]:
            print(f"    {st.get('seq'):>2}. [{st.get('stage')}] {st.get('action')} ({st.get('elapsed_ms')} ms)")
    else:
        q = arg if act == "list" else (rest or "").strip()
        rows = ts.list_documents(limit=15, q=q)
        if not rows:
            print("  No matching saved traces found.")
        else:
            print(f"  Saved Traces (showing {len(rows)}):")
            for r in rows:
                t_ms = r.get("duration_ms") or 0
                t_calls = r.get("tool_calls_count") or 0
                print(
                    f"  - {r.get('trace_id')} [{r.get('route') or '-'}] "
                    f"{t_ms}ms tools={t_calls} | {(r.get('prompt_preview') or '')[:60]}"
                )
    print()


def _cmd_feedback(baxx, rest: str):
    """Rate or teach the last reply from CLI (/feedback [up|down|teach <note_or_reply>])."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None or getattr(adp, "feedback", None) is None:
        print("  Adaptive feedback store is not initialized.")
        return

    raw = (rest or "").strip()
    parts = raw.split(maxsplit=1)
    act = parts[0].lower() if parts else "status"
    arg = parts[1].strip() if len(parts) > 1 else ""

    print()
    if act in ("status", "stats"):
        st = adp.feedback.stats()
        print("  Feedback counts:", st.get("feedback_counts"))
        print("  Training pairs :", st.get("training_pairs"))
        print()
        return

    rating_map = {"up": "up", "good": "up", "+": "up", "down": "down", "bad": "down", "-": "down", "teach": "correct", "correct": "correct"}
    rating = rating_map.get(act)
    if not rating:
        print("  Usage: /feedback [status|up [note]|down [note]|teach <corrected reply>]")
        print()
        return

    tr = getattr(baxx, "_last_turn_trace", None) if isinstance(getattr(baxx, "_last_turn_trace", None), dict) else {}
    last_prompt = str(tr.get("user_prompt") or "").strip()
    last_output = str(tr.get("output") or "").strip()
    last_route = str(tr.get("route") or "").strip()
    if (not last_prompt or not last_output) and getattr(baxx, "conversation", None) is not None:
        msgs = list(baxx.conversation.get_messages() or [])
        for m in reversed(msgs):
            r = m.get("role") if isinstance(m, dict) else getattr(m, "role", "")
            c = m.get("content", "") if isinstance(m, dict) else getattr(m, "content", "")
            if r == "assistant" and not last_output:
                last_output = str(c or "").strip()
            elif r == "user" and not last_prompt:
                last_prompt = str(c or "").strip()
            if last_prompt and last_output:
                break

    if not last_prompt or not last_output:
        print("  No completed exchange yet to rate.")
        print()
        return

    if rating == "correct" and not arg:
        print("  Usage: /feedback teach <corrected reply text>")
        print()
        return

    res = adp.feedback.record_feedback(
        rating=rating,
        prompt=last_prompt,
        output=last_output,
        corrected_output=arg if rating == "correct" else "",
        note=arg if rating != "correct" else "CLI teach correction",
        route=last_route,
        persona=getattr(baxx, "persona", None),
    )
    print(f"  Recorded '{rating}' feedback (saved_training_pair={res.get('saved_training_pair')}). Stats: {res.get('stats')}")
    print()

