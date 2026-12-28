"""Planning, coding agents, research, tools, NLU, notes, RAG, account, persona, and chat commands."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.output import emit

logger = logging.getLogger(__name__)
from .gates import _check_gate

def _cmd_plan(baxx, rest):
    if not rest:
        emit("Usage: /plan [-x] <task description>")
        return

    execute = False
    tokens = rest.split(None, 1)
    if tokens[0] in ("-x", "--execute"):
        execute = True
        rest = tokens[1] if len(tokens) > 1 else ""
        if not rest:
            emit("Usage: /plan [-x] <task description>")
            return

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.planner.planner import Planner
    plan = Planner().plan(rest)
    emit()
    emit("=== PLAN ===")
    emit(json.dumps(plan, indent=2))
    emit()

    if execute and hasattr(baxx, "dispatcher") and baxx.dispatcher:
        dispatched, result = baxx.dispatcher.dispatch_plan(plan, rest)
        if dispatched and result:
            emit("=== EXECUTION ===")
            emit(result)
            emit()


def _cmd_agents(baxx, rest):
    if not rest or "|" not in rest:
        emit("Usage: /agents <task> | <test command>")
        return
    task, test_cmd = [p.strip() for p in rest.split("|", 1)]
    if not _check_gate(baxx, "coding_agent", detail=task[:80]):
        return

    ws_env = os.environ.get("BAXX_AGENT_WORKSPACE")
    workspace = Path(ws_env) if ws_env else (Path.cwd() / "agent-sandbox")
    ws_resolved = workspace.expanduser().resolve()
    home_resolved = Path.home().resolve()
    if ws_resolved in (Path("/"), home_resolved) or str(ws_resolved).startswith(("/etc", "/root", "/usr", "/bin")):
        emit(f"  Execution blocked: unsafe agent workspace {ws_resolved}")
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
    emit()
    emit("=== AGENT ===")
    emit(f"  ok         : {r.success}")
    emit(f"  summary    : {r.summary}")
    emit(f"  elapsed    : {r.elapsed_seconds:.1f}s")
    if r.report_id:
        emit(f"  report     : {r.report_id}")
    emit()
    emit(r.format_human())
    emit()


def _cmd_research(baxx, rest):
    if not rest:
        emit("Usage: /research <query>")
        return
    if not _check_gate(baxx, "research", detail=rest[:80]):
        return

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.research.manager import ResearchManager
    r = ResearchManager().research(rest)
    emit()
    emit("=== RESEARCH ===")
    emit(r.answer)
    emit()


def _cmd_tools(baxx, rest):
    cap_reg = getattr(baxx, "capability_registry", None)
    act_mgr = getattr(baxx, "activation_manager", None)
    gate    = getattr(baxx, "tool_gate", None)

    emit()
    emit("=== REGISTERED CAPABILITIES ===")
    if cap_reg is None:
        emit("  CapabilityRegistry not attached.")
        emit()
        return

    bindings = cap_reg.all()
    if not bindings:
        emit("  No capabilities registered.")
        emit()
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
        emit(
            f"  {status_icon} {b.capability:<20s} "
            f"tool={b.tool_name}  resource={b.resource_name}  "
            f"priority={b.priority}  state={state}"
        )

    emit()
    emit(f"  Gate mode : {gate_mode}")
    cats = getattr(baxx, "categories", None) or {}
    if cats:
        emit()
        emit("=== TOOL CATEGORIES ===")
        for cname, rec in sorted(cats.items()):
            icon = "✓" if rec.status == "ready" else ("~" if rec.status == "degraded" else "🔒")
            emit(
                f"  {icon} {cname:<16s} status={rec.status:<11s} "
                f"tier={rec.spec.trust_tier:<19s} effect={rec.spec.side_effect:<7s} "
                f"reason={rec.reason}"
            )
    emit()


def _cmd_nlu(baxx, rest):
    if not rest:
        emit("Usage: /nlu <text>"); return
    from core.nlu.canonicalizer import Canonicalizer
    bir = Canonicalizer().parse(rest)
    emit(); emit("=== NLU ===")
    emit(f"  route      : {bir.route}")
    emit(f"  intent     : {bir.intent}")
    emit(f"  confidence : {bir.confidence}")
    emit(f"  entities   : {bir.entities}")
    emit()


def _cmd_obsidian(baxx, rest: str):
    from tools.obsidian import ObsidianVault
    acct_paths = getattr(baxx, "account_paths", None)
    vault = ObsidianVault(vault_path=acct_paths.vault_dir) if acct_paths else ObsidianVault()
    parts = rest.strip().split(maxsplit=2)
    action = parts[0].lower() if parts else "list"

    emit()
    emit("=== OBSIDIAN VAULT ===")
    if action in ("list", "ls"):
        if not _check_gate(baxx, "obsidian", capability="obsidian_list", detail=rest):
            return
        folder = parts[1] if len(parts) > 1 else ""
        notes = vault.list_notes(folder)
        if not notes:
            emit(f"  No notes found in {vault.root}")
        else:
            emit(f"  Vault: {vault.root} ({len(notes)} notes):")
            for n in notes:
                emit(f"  • {n}")
    elif action in ("read", "cat"):
        if len(parts) < 2:
            emit("Usage: /obsidian read <note_name>")
            emit()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_read", detail=parts[1]):
            return
        content = vault.read_note(parts[1])
        emit(f"--- {parts[1]} ---")
        emit(content)
        emit("------------------")
    elif action in ("write", "create"):
        if len(parts) < 3:
            emit("Usage: /obsidian write <note_name> <content>")
            emit()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_write", detail=parts[1]):
            return
        res = vault.write_note(parts[1], parts[2])
        emit(f"  {res}")
    elif action in ("daily", "journal"):
        if len(parts) < 2:
            emit("Usage: /obsidian daily <entry text>")
            emit()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_write", detail="daily"):
            return
        entry_text = rest.strip()[len(action):].strip()
        res = vault.daily_note(entry_text)
        emit(f"  {res}")
    elif action in ("search", "find"):
        if len(parts) < 2:
            emit("Usage: /obsidian search <keyword>")
            emit()
            return
        if not _check_gate(baxx, "obsidian", capability="obsidian_read", detail=parts[1]):
            return
        kw = parts[1]
        matches = vault.search_notes(kw)
        if not matches:
            emit(f"  No matches found for {kw!r}")
        else:
            emit(f"  Found {len(matches)} match(es) for {kw!r}:")
            for m in matches:
                emit(f"  • {m['note']}: {m['snippet']}")
    else:
        emit("Usage: /obsidian [list|read|write|daily|search] [args]")
    emit()


def _cmd_rag(baxx, rest: str):
    from tools.rag import LocalRAG
    acct_paths = getattr(baxx, "account_paths", None)
    rag = LocalRAG(db_path=acct_paths.rag_db) if acct_paths else LocalRAG()
    parts = rest.strip().split(maxsplit=1)
    action = parts[0].lower() if parts else "status"

    emit()
    emit("=== LOCAL RAG & DATABASE ===")
    if action == "status":
        stat = rag.status()
        emit(f"  Database : {rag.db_path}")
        emit(f"  Documents: {stat['documents']}")
        emit(f"  Chunks   : {stat['chunks']}")
    elif action in ("index", "add"):
        default_dir = str(acct_paths.vault_dir) if acct_paths else "data/vault"
        target = parts[1] if len(parts) > 1 else default_dir
        if not _check_gate(baxx, "rag", capability="rag_index", detail=target):
            return
        p = Path(target).resolve()
        try:
            if p.is_dir():
                res = rag.index_directory(p)
                emit(f"  Indexed directory {p}: {res['indexed_files']} file(s), {res['total_chunks']} chunks.")
            elif p.is_file():
                count = rag.index_file(p)
                emit(f"  Indexed file {p}: {count} chunks.")
            else:
                emit(f"  Target path does not exist: {target}")
        except PermissionError as exc:
            emit(f"  [SECURITY BLOCKED] {exc}")
    elif action in ("query", "search", "ask"):
        if len(parts) < 2:
            emit("Usage: /rag query <question_or_query>")
            emit()
            return
        q = parts[1]
        if not _check_gate(baxx, "rag", capability="rag_query", detail=q[:80]):
            return
        results = rag.query(q, top_k=3)
        if not results:
            emit(f"  No relevant knowledge found for {q!r}")
        else:
            emit(f"  Query: {q!r}")
            emit(f"  Top {len(results)} grounded chunk(s):")
            for idx, r in enumerate(results, 1):
                emit(f"  [{idx}] {r['title']} (score: {r['score']}):")
                emit(f"      {r['content'][:280]}...")
    else:
        emit("Usage: /rag [status|index|query] [args]")
    emit()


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

    emit()
    if action in ("list", "ls", "show", "status"):
        active = am.get_active()
        emit(f"  Active Account: {active.name} ({active.id})")
        for a in am.list_accounts():
            marker = "*" if a.id == active.id else " "
            scope = "general tools only" if a.general_only else "all tools"
            emit(f"  [{marker}] {a.id}: {a.name} — {a.description} ({scope})")
    elif action in ("use", "switch", "activate"):
        if not arg:
            emit("Usage: /account use <account_id>")
        else:
            try:
                if hasattr(baxx, "switch_account"):
                    a = baxx.switch_account(arg)
                else:
                    a = am.set_active(arg)
                emit(f"  Switched to Account: {a.name} ({a.id})")
            except KeyError as exc:
                emit(f"  {exc}")
    elif action in ("create", "new", "add"):
        a = am.create_account(name=arg, activate=True)
        if hasattr(baxx, "switch_account"):
            baxx.switch_account(a.id)
        emit(f"  Created & activated Account: {a.name} ({a.id}) [general tools only]")
    elif action == "rename":
        rtoks = arg.split(maxsplit=1)
        if len(rtoks) < 2:
            emit("Usage: /account rename <account_id> <new_name>")
        else:
            try:
                a = am.rename_account(rtoks[0], rtoks[1])
                emit(f"  Renamed account {a.id} to: {a.name}")
            except (KeyError, ValueError) as exc:
                emit(f"  {exc}")
    elif action in ("delete", "rm"):
        if not arg:
            emit("Usage: /account delete <account_id>")
        else:
            try:
                ok = am.delete_account(arg, purge_data=True)
                if ok and hasattr(baxx, "switch_account"):
                    baxx.switch_account(am.get_active().id)
                emit(f"  Deleted account {arg!r}." if ok else f"  Account {arg!r} not found.")
            except ValueError as exc:
                emit(f"  {exc}")
    else:
        emit("Usage: /account [list|use <id>|create [name]|rename <id> <name>|delete <id>]")
    emit()


from .workspace_chats import _cmd_chats, _cmd_persona  # noqa: E402, F401
