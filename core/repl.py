"""CLI REPL loop, TTY readline setup, startup chat selector, and inspection displays."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import fcntl
import os
import select
import struct
import sys
import termios
from typing import Any


def apply_startup_chat(baxx: Any, startup_mode: str = "prompt", resume_chat_id: str | None = None) -> str | None:
    """Handle CLI startup chat continuation or fresh chat creation."""
    cs = getattr(baxx, "chat_store", None)
    if resume_chat_id and cs is not None:
        chat = cs.switch_chat(resume_chat_id)
        baxx.sync_conversation_from_chat(chat.get("messages") or [])
        print(f"Resumed chat: {chat.get('title', chat['id'])} ({len(chat.get('messages') or [])} msgs)\n")
        return chat["id"]
    if startup_mode == "continue" and cs is not None:
        view = cs.list_view()
        recent = [c for c in (view.get("recent") or []) if int(c.get("message_count") or 0) > 0]
        if recent:
            chat = cs.switch_chat(recent[0]["id"])
            baxx.sync_conversation_from_chat(chat.get("messages") or [])
            print(f"Continuing chat: {chat.get('title', chat['id'])} ({len(chat.get('messages') or [])} msgs)\n")
            return chat["id"]
        return None
    if startup_mode == "new" and cs is not None:
        new_chat, _ = cs.start_new_chat(require_feedback=False)
        baxx.sync_conversation_from_chat([])
        print(f"Started new chat: {new_chat['id']}\n")
        return new_chat["id"]
    return prompt_startup_chat_selection(baxx)


def prompt_startup_chat_selection(baxx: Any, input_fn: Any = None) -> str | None:
    """Ask the CLI user whether to continue an existing chat or start a new one."""
    from core.chats import PendingFeedbackError

    if input_fn is None and not getattr(sys.stdin, "isatty", lambda: False)():
        return None
    cs = getattr(baxx, "chat_store", None)
    if cs is None:
        return None

    view = cs.list_view()
    recent_non_empty = [c for c in (view.get("recent") or []) if int(c.get("message_count") or 0) > 0]
    archived = [c for c in (view.get("archived") or []) if int(c.get("message_count") or 0) > 0]
    if not recent_non_empty and not archived:
        return None

    reader = input_fn or input
    acct = baxx.account_manager.get_active() if getattr(baxx, "account_manager", None) else None
    acct_label = acct.name if acct is not None else "Account 1"
    print(f"Previous chats for {acct_label}:")
    for idx, c in enumerate(recent_non_empty, start=1):
        state = "saved" if c.get("saved") else ("needs feedback" if c.get("needs_feedback") else "open")
        print(f"  [{idx}] Continue: {c.get('title', 'Chat')} ({c.get('message_count', 0)} msgs, {state})")
    if archived:
        print(f"  (+ {len(archived)} older compressed chat(s) available via `/chats search` or `/chats use <id>`)")
    new_opt = len(recent_non_empty) + 1
    print(f"  [{new_opt}] Start a New Chat")

    try:
        raw = str(reader(f"Choose chat [1-{new_opt}] (default 1): ") or "").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None

    choice = int(raw) if raw.isdigit() else 1
    if 1 <= choice <= len(recent_non_empty):
        target = recent_non_empty[choice - 1]
        chat = cs.switch_chat(target["id"])
        baxx.sync_conversation_from_chat(chat.get("messages") or [])
        print(f"Continuing chat: {chat.get('title', chat['id'])} ({len(chat.get('messages') or [])} msgs)\n")
        return chat["id"]

    if choice == new_opt:
        try:
            new_chat, _ = cs.start_new_chat(require_feedback=True)
            baxx.sync_conversation_from_chat([])
            print(f"Started new chat: {new_chat['id']}\n")
            return new_chat["id"]
        except PendingFeedbackError as exc:
            prev = exc.summary or cs.get_active_chat()
            print(f"\nPrevious chat '{prev.get('title', prev['id'])}' is not closed yet.")
            print(f"Summary: {prev.get('summary', '')}")
            try:
                fb_raw = str(
                    reader("Submit feedback to close: [s]ave, [r]emember takeaway, [d]elete, or [c]ancel (default s): ") or ""
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if fb_raw.startswith("c"):
                chat = cs.switch_chat(prev["id"])
                baxx.sync_conversation_from_chat(chat.get("messages") or [])
                print(f"Continuing chat: {chat.get('title', chat['id'])}\n")
                return chat["id"]
            if fb_raw.startswith("d"):
                cs.delete_chat(prev["id"])
            elif fb_raw.startswith("r"):
                takeaway = cs.suggest_takeaway(prev["id"])
                if getattr(baxx, "memory", None) is not None:
                    try:
                        baxx.memory.remember(takeaway, category="chat_takeaway")
                    except PermissionError:
                        pass
                cs.save_chat(prev["id"], feedback="remember_takeaway")
            else:
                cs.save_chat(prev["id"], feedback="saved")
            new_chat, _ = cs.start_new_chat(require_feedback=True)
            baxx.sync_conversation_from_chat([])
            print(f"Feedback recorded. Started new chat: {new_chat['id']}\n")
            return new_chat["id"]

    return None


def configure_tty_readline() -> None:
    """Enable GNU readline editing, bracketed paste, and slash-command completion on TTYs."""
    if not sys.stdin.isatty():
        return
    try:
        import readline

        slash_cmds = [
            "/help", "/status", "/ui", "/remote", "/models", "/agents",
            "/tools", "/activation", "/activate", "/deactivate",
            "/mcp", "/chats", "/conversations", "/account", "/traces", "/inspector",
            "/feedback", "/report", "/reports", "/usage", "/privacy",
            "/persona", "/curiosity", "/skill", "/skills", "/adaptive", "/eval", "/train",
            "/obsidian", "/rag", "/vault", "/api", "/browser", "/research",
            "/plan", "/pack", "/memory", "/remember", "/forget",
            "/clear", "/clear-short", "/clear-memory",
            "/providers", "/chains", "/subsystems", "/resources",
            "/exit", "/quit",
        ]

        def _complete(text: str, state: int):
            if not text.startswith("/"):
                return None
            matches = [c for c in slash_cmds if c.startswith(text)]
            return matches[state] if state < len(matches) else None

        readline.set_completer_delims(" \t\n")
        readline.set_completer(_complete)
        readline.parse_and_bind("tab: complete")
        readline.parse_and_bind("set enable-bracketed-paste on")
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/repl.py: %s", exc)


def read_repl_input() -> str:
    """Read one prompt from the user, coalescing immediately buffered pasted lines."""
    first = input("Baxx > ")
    chunks = [first]
    if getattr(sys.stdin, "isatty", lambda: False)():
        try:
            fd = sys.stdin.fileno()
            total_chars = len(first)
            for _ in range(32):
                ready, _, _ = select.select([fd], [], [], 0.02)
                if not ready:
                    break
                avail = struct.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, b"\x00" * 4))[0]
                if avail <= 0:
                    break
                raw = os.read(fd, min(avail, 16384 - total_chars))
                if not raw:
                    break
                text = raw.decode(getattr(sys.stdin, "encoding", None) or "utf-8", errors="replace")
                if text:
                    chunks.append(text.lstrip("\r\n").rstrip("\r\n"))
                    total_chars += len(text)
                if total_chars >= 16384:
                    break
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/repl.py: %s", exc)
    return "\n".join(c for c in chunks if c != "" or len(chunks) == 1).strip()


def show_memory(baxx: Any) -> None:
    data = baxx.memory.current()
    print()
    print("===== VERY-SHORT =====")
    if data["very_short"]:
        for item in data["very_short"]:
            print(f"User: {item['user']}")
            print(f"Baxx: {item['assistant']}\n")
    else:
        print("(empty)")

    print("===== SHORT =====")
    if data["short"]:
        for item in data["short"]:
            print(f"User: {item['user']}")
            print(f"Baxx: {item['assistant']}\n")
    else:
        print("(empty)")

    print("===== LONG =====")
    if data["long"]:
        for index, item in enumerate(data["long"], start=1):
            print(f"{index}. [{item.get('category', 'general')}] {item.get('text', '')}")
    else:
        print("(empty)")
    print()


def show_status(baxx: Any) -> None:
    running = (
        baxx.runtime.process is not None
        and baxx.runtime.process.poll() is None
    )
    data = baxx.memory.current()
    print()
    management_status = baxx.management.status()
    gate = getattr(baxx, "tool_gate", None)
    cap_reg = getattr(baxx, "capability_registry", None)
    act_mgr = getattr(baxx, "activation_manager", None)

    gate_mode = gate.mode if gate else "unavailable"
    cap_count = len(cap_reg.all()) if cap_reg else 0
    active_tools: list[str] = []
    if act_mgr:
        for rec in act_mgr.all_records():
            if rec.state.value == "active":
                active_tools.append(rec.package_id)

    print("===== BAXX STATUS =====")
    print(f"Version        : {management_status.version}")
    print(f"Management     : {management_status.management}")
    print(f"LLM runtime    : {'running' if running else 'stopped'}")
    print(f"Conversation   : {len(baxx.conversation)} messages")
    print(f"Very-short     : {len(data['very_short'])} turns")
    print(f"Short          : {len(data['short'])} turns")
    print(f"Long           : {len(data['long'])} memories")
    print(f"LLM endpoint   : {baxx.llm.endpoint}")
    print(f"ToolGate mode  : {gate_mode}")
    print(f"Capabilities   : {cap_count} registered")
    if active_tools:
        print(f"Active tools   : {', '.join(sorted(active_tools))}")
    else:
        print("Active tools   : (none bootstrapped yet)")
    acct_mgr = getattr(baxx, "account_manager", None)
    if acct_mgr is not None:
        acct = acct_mgr.get_active()
        print(f"Account        : {acct.name} ({acct.id})")
    pm = getattr(baxx, "persona", None)
    if pm is not None and getattr(pm, "state", None) is not None:
        st = pm.state
        print(f"Persona        : tone={st.tone}, mood={st.mood}, expressiveness={st.expressiveness}, emojis={st.use_emojis}")
    wm = getattr(baxx, "web_api_manager", None)
    mcp_mgr = getattr(baxx, "mcp_manager", None)
    bm = getattr(baxx, "browser_manager", None)
    if wm is not None:
        apis = wm.list_apis()
        print(f"Web APIs       : {sum(1 for a in apis if a.get('enabled'))}/{len(apis)} enabled (+ {len(wm.search_directory())} directory presets)")
    if mcp_mgr is not None:
        srvs = mcp_mgr.list_servers()
        conn = sum(1 for s in srvs if mcp_mgr.is_connected(s.name))
        print(f"MCP servers    : {conn}/{len(srvs)} connected ({len(mcp_mgr.all_tools())} cached tools)")
    if bm is not None and callable(getattr(bm, "status", None)):
        try:
            bst = bm.status()
            print(f"Browser profile: ready={bst.get('ready')} engine={bst.get('preferred_engine')} watch={bst.get('watch_mode')} headless={bst.get('effective_headless')}")
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/repl.py: %s", exc)
    adp = getattr(baxx, "adaptive", None)
    lora_mgr = getattr(baxx, "lora_manager", None)
    if adp is not None:
        try:
            ast = adp.status()
            ds = ast["dataset"]
            cur = ast["curiosity"]
            lora_act = lora_mgr.get_active_adapter() if lora_mgr is not None else None
            print(
                f"Adaptive / LoRA: skills={len(ast['skills'])}, curiosity={'on' if cur['enabled'] else 'off'} "
                f"(q={len(cur['queued'])}/ans={cur['answered_count']}), pairs={ds['training_pairs']}, adapter={lora_act or 'none'}"
            )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/repl.py: %s", exc)
    ts = getattr(baxx, "trace_store", None)
    if ts is not None and callable(getattr(ts, "list_documents", None)):
        try:
            print(f"Saved traces   : {len(ts.list_documents(limit=500))} document(s) (inspect via `/traces`)")
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/repl.py: %s", exc)
    try:
        from core.setup_wizard import cloud_fallback_status
        cf = cloud_fallback_status()
        provs = ", ".join(cf["cloud_providers_configured"]) or "none"
        cf_state = "active" if cf["cloud_fallback_enabled"] else "blocked"
        print(f"Cloud fallback : {cf_state} (privacy={cf['privacy_level']}, keys={provs})")
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/repl.py: %s", exc)
    print("=======================\n")


def handle_integration_command(baxx: Any, user_input: str) -> None:
    """Handle integration administration without LLM routing."""
    from core.integration.manager import IntegrationManager
    from core.integration.registry import RegistryLoadError

    parts = user_input.strip().split()
    if len(parts) < 2:
        print("Usage: /integration <discover|propose|approve|status> ...")
        return

    action = parts[1].lower()
    try:
        manager = getattr(baxx, "_integration_manager", None)
        if manager is None:
            manager = IntegrationManager()
            baxx._integration_manager = manager

        if action == "discover":
            if len(parts) < 3:
                print("Usage: /integration discover <name> [description]")
                return
            name = parts[2]
            description = " ".join(parts[3:]).strip()
            record = manager.discover(name=name, description=description)
            print(f"Tool discovered: {record.name}")
            print(f"State: {record.state.value}")
            print("No tool code was executed.")
            return

        if action == "propose":
            if len(parts) != 3:
                print("Usage: /integration propose <name>")
                return
            proposal = manager.proposal(parts[2])
            print(f"Tool: {proposal['tool']}")
            print(f"State: {proposal['state']}")
            print(f"Confidence: {proposal['confidence']:.2f}")
            capabilities = proposal["proposed_capabilities"]
            print("Proposed capabilities: " + (", ".join(capabilities) if capabilities else "(none)"))
            print(f"Evidence: {proposal['evidence']}")
            if proposal.get("reason"):
                print(f"Reason: {proposal['reason']}")
            print("Explicit user approval is required.")
            return

        if action == "approve":
            if len(parts) < 4:
                print("Usage: /integration approve <name> <capability> [capability ...]")
                return
            name = parts[2]
            capabilities = parts[3:]
            record = manager.approve(name, capabilities)
            print(f"Tool approved: {record.name}")
            print(f"Capabilities: {', '.join(record.capabilities)}")
            print("This records approval; it does not execute tool code.")
            return

        if action == "status":
            if len(parts) != 3:
                print("Usage: /integration status <name>")
                return
            record = manager.registry.get(parts[2])
            if record is None:
                print(f"Unknown tool: {parts[2]}")
                return
            evidence = record.evidence
            print(f"Tool: {record.name}")
            print(f"State: {record.state.value}")
            print(f"Version: {record.version or '(unspecified)'}")
            print(f"Description: {record.description or '(none)'}")
            print(f"Confidence: {record.confidence:.2f}")
            print("Capabilities: " + (", ".join(record.capabilities) or "(none)"))
            print(f"Total uses: {evidence.total_uses}")
            print(f"Successful uses: {evidence.successful_uses}")
            print(f"Failed uses: {evidence.failed_uses}")
            return

        print("Unknown integration action. Use discover, propose, approve, or status.")
    except (KeyError, ValueError, RegistryLoadError, OSError) as exc:
        print(f"Integration command failed: {exc}")


def show_help() -> None:
    print("""
Baxx commands:

System & Subsystems:
  /help                             Show this help message
  /status                           System & microkernel status
  /tools                            List registered capabilities and gate status
  /subsystems                       Inspect status of all 8 microkernel subsystems
  /resources                        Inspect resource manager DAG & states
  /activation                       List activation records & lease status
  /activate <tool>                  Activate a tool/integration
  /deactivate <tool>                Deactivate a tool/integration

Execution & Planning:
  /plan [-x] <task>                 Decompose request into executable plan (-x to execute)
  /pack [dir] [--full] [--out f.md] Pack .gitignore-filtered repo AST context or source bundle
  /agents <task> | <test_cmd>       Run autonomous coding feedback loop
  /research <query>                 Run iterative local deep research
  /nlu <text>                       Inspect NLU parsing & canonicalization

Knowledge & Notes:
  /obsidian [list|read|write|daily|search]  Obsidian markdown vault manager
  /rag [status|index|query]                 Local vector RAG & document database
  /vault [status|init|unlock|lock|list|get|set|add-api|add-login|add-secret|delete|sync-obsidian|reset]  AES-GCM credential vault
  /api [list|add|enable|disable|test|call|directory|install|sync-catalog]  Web APIs & indexed free API directory
  /browser [status|open|login|sync|fetch|surf|agent|watch|vault-login|clear]  Isolated Baxx AI browser (Comet-Lite + vault cookies)

Integrations & Management:
  /mcp [list|add|add-http|import|connect|approve|deny|tools|call|remove]  External MCP tools
  /ui [port|keep|remote|stop]      Start/stop local Web UI (or 'remote' for passcode-gated mobile tunnel)
  /integration discover <name> [desc]
  /integration propose <name>
  /integration approve <name> <cap...>
  /integration status <name>

Memory & Accounts:
  /account [list|use|create|rename|delete]  Manage isolated user accounts
  /chats [list|new|use|finish|save|rename|search|remember|delete]  Manage multi-chats, search & takeaways
  /report [note|list|show|clear]    Store or inspect debug reports for incorrect/error turns
  /traces [list|show <id|latest>|clear]  Inspect saved turn execution traces & tool_calls
  /feedback [up|down|teach <text>]  Rate/teach the last reply for adaptive persona & LoRA training
  /privacy [level]                  View/set privacy level for cloud coding fallback (local_only|no_training|any_free|any)
  /providers [status|test|enable|disable]  Inspect AI model providers & quota
  /chains                           Show active model fallback chains (chat, coding, fix)
  /memory                           Show current memory state
  /persona [tone|express|name|city|reset]  View or customize Baxx persona & preferences
  /curiosity [on|off|status|clear]  Manage Baxx's gated curiosity question popups
  /skill [list|save|delete]         Manage learned SKILL.md workflow recipes
  /adaptive                         Inspect continuity context, skills & training dataset stats
  /eval [--live]                    Run offline NLU/safety/grounding regression eval gate
  /train [status|collect|run|adapters|activate|rollback]  Curate dataset & manage GGUF LoRA adapters
  /remember <text>                  Store long-term memory
  /forget <text>                    Remove long-term memory
  /clear-short                      Clear short-term context
  /clear-memory                     Clear all memories

Terminal Popups (interactive TTY):
  API recovery, CAPTCHA verification, and Curiosity prompts appear automatically as boxed terminal popups.

Lifecycle:
  /exit                             Shutdown Baxx
""")
