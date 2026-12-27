"""Extracted turn orchestration and memory command helpers for Baxx.handle()."""

from __future__ import annotations

import logging
import re
from typing import Any

from core.facts import get_direct_answer
from core.llm import LLMError
from core.output import capture_output, emit
from core.telemetry import telemetry
from core.terminal_popup import is_interactive_terminal
from tools.calculator import CalculatorError, calculate, format_result
from tools.date_time import get_date, get_time

logger = logging.getLogger(__name__)

_GREET_PAT = r"^\s*(hi+|hlo|helo|hello|hey+|hai)( baxx)?[!.?,]*\s*$"
_THANKS_PAT = r"^\s*(thanks|thank you|much appreciated|i appreciate( it)?)( baxx)?[!.?,]*\s*$"


def extract_memory_payload(text: str) -> str:
    """Strip outer quotes, leading memory directives, and trailing confirm instructions."""
    text = text.strip().strip('"“”').strip()
    if len(text) >= 2 and text[0] in ("'", "‘") and text[-1] in ("'", "’"):
        text = text[1:-1].strip()
    cleaned = re.sub(
        r"^\s*(?:please\s+)?(?:"
        r"remember(?:\s+that)?"
        r"|(?:save|store|write|record|add)\s+(?:in|to|into)?\s*(?:my\s+)?(?:persistent\s+|long[- ]?term\s+)?memor(?:y|ies)\s*[:\-]?"
        r"|(?:update|change|modify|replace)\s+(?:my\s+)?(?:persistent\s+|long[- ]?term\s+)?memor(?:y|ies)\s*[:\-]?"
        r")\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.split(
        r"(?:(?<=[.!?])|,)\s*(?=(?:confirm\s+(?:exactly\s+)?(?:what|the\s+exact)|then\s+(?:tell\s+me|list|show)|do\s+not\s+mention|list\s+(?:everything|all))\b)",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    cleaned = re.sub(r"^\s*(?:so(?:\s+that)?|that)\s+(?=my\b)", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned


def extract_forget_query(
    text: str,
    previous_user: str = "",
    previous_intent: str | None = None,
    last_memory_write: str | None = None,
) -> str:
    """Resolve the query string for a memory deletion request."""
    lowered = text.strip().lower()
    anaphoric = {"forget that", "forget it", "delete that", "remove that"}

    if lowered in anaphoric and last_memory_write:
        return last_memory_write

    if lowered in anaphoric and previous_intent == "memory_write" and previous_user:
        return extract_memory_payload(previous_user)

    # Prefer quoted target if user wrote e.g. Forget my main project name ("PulseTrace") from persistent memory...
    m_quoted = re.search(r'["“\']([^"”\']{2,80})["”\']', text.strip())
    if m_quoted:
        return m_quoted.group(1).strip()

    cleaned = re.sub(
        r"^\s*(?:forget|delete|remove|erase)"
        r"(?:\s+(?:about|that|this))?"
        r"(?:\s+(?:my|the))?"
        r"(?:\s+(?:memory|memories|fact|facts|information|note|notes|main\s+project\s+name|project\s+name))?"
        r"\s*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.split(
        r"\s+(?:from\s+(?:persistent\s+)?memor(?:y|ies)|while\s+keeping|and\s+confirm|confirm\s+what)\b",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip().strip("()\"'., ")
    return cleaned


def _execute_compound_memory_sequence(baxx: Any, payload: str) -> str | None:
    """Execute multi-step memory set/update/delete/list prompts sequentially in one turn."""
    low = (payload or "").lower()
    has_seq = bool(
        re.search(r"\bnext\s+turn\b", low)
        or (
            re.search(r"\b(?:set|update|change|remember|save)\b", low)
            and re.search(r"\b(?:delete|forget|remove)\b", low)
        )
    )
    if not has_seq:
        return None

    clean_src = re.sub(r'["“]no\s+matching\s+memory\s+found["”]', " ", payload, flags=re.IGNORECASE)
    clean_src = re.sub(r"—.*$", "", clean_src).strip()
    clean_src = re.sub(r"\bnext\s+turn\s*,?\s*", ". ", clean_src, flags=re.IGNORECASE)
    raw_clauses = [
        c.strip(" .;")
        for c in re.split(r"[.;]+|\s*,\s+(?=(?:update|set|change|delete|forget|remove|list|show)\b)", clean_src, flags=re.IGNORECASE)
        if c.strip(" .;")
    ]
    wants_list = False
    wrote_or_deleted = False

    for clause in raw_clauses:
        cl_low = clause.lower()
        # Strip trailing list directive from a compound clause if present
        m_tail_list = re.split(r",?\s*\b(?:and\s+)?(?:list|show)\s+(?:only\s+)?(?:the\s+)?(?:active|current|remaining)\b", clause, maxsplit=1, flags=re.IGNORECASE)
        if len(m_tail_list) > 1:
            wants_list = True
            clause = m_tail_list[0].strip(" ,.")
            cl_low = clause.lower()
        if not clause:
            continue
        if re.match(r"^(?:and\s+)?(?:list|show)\s+(?:only\s+)?(?:the\s+)?(?:active|current|remaining)\b", cl_low):
            wants_list = True
            continue
        if re.match(r"^(?:set|remember|save|store)\b", cl_low):
            if hasattr(baxx.memory, "apply_update"):
                baxx.memory.apply_update(clause, category="general")
            else:
                baxx.memory.remember(clause, category="general")
            wrote_or_deleted = True
            continue
        if re.match(r"^(?:update|change|modify|replace|switch)\b", cl_low):
            m_upd = re.match(r"^(?:update|change|modify|replace|switch)\s+(?:my\s+|the\s+)?([a-z][a-z\s]{1,40}?)\s+to\s+([A-Za-z0-9_.\-+\"“” ]+)$", clause, re.IGNORECASE)
            if m_upd and hasattr(baxx.memory, "long"):
                subj_toks = [t for t in re.findall(r"[a-z0-9_]+", m_upd.group(1).lower()) if t not in ("the", "my", "preferred")]
                new_val = m_upd.group(2).strip().strip("\"'“”")
                matched_upd = False
                for it in baxx.memory.long:
                    t_low = str(it.get("text") or "").lower()
                    if subj_toks and any(tok in t_low for tok in subj_toks):
                        m_prefix = re.match(r"^(.+?\b(?:is|are|to)\s+)(.+)$", str(it["text"]), re.IGNORECASE)
                        if m_prefix:
                            it["text"] = m_prefix.group(1) + new_val
                            matched_upd = True
                if matched_upd:
                    baxx.memory._save_long()
                elif hasattr(baxx.memory, "apply_update"):
                    baxx.memory.apply_update(clause, category="general")
            elif hasattr(baxx.memory, "apply_update"):
                baxx.memory.apply_update(clause, category="general")
            wrote_or_deleted = True
            continue
        m_del = re.match(r"^(?:delete|forget|remove|erase)\s+(?:the\s+|my\s+)?(.+)$", clause, re.IGNORECASE)
        if m_del:
            target = m_del.group(1).strip().strip("\"'“”")
            baxx.memory.forget(target)
            wrote_or_deleted = True

    if not wrote_or_deleted:
        return None

    if wants_list:
        return _format_active_memory_list(baxx)
    return "Updated memory."


def _format_active_memory_list(baxx: Any, *, as_table: bool = False) -> str:
    entries = list(getattr(baxx.memory, "long", []) or [])
    if not entries:
        return "Active memory:\n- (empty)"
    texts = [str(it.get("text", "")).strip() for it in entries if str(it.get("text", "")).strip()]
    if as_table:
        rows = ["| Key | Value |", "|---|---|"]
        for idx, txt in enumerate(texts, start=1):
            m_kv = re.match(r"^(?:my\s+)?(.+?)\s+(?:is|are|called|named)\s+(.+)$", txt, re.IGNORECASE)
            if m_kv:
                k, v = m_kv.group(1).strip(), m_kv.group(2).strip().rstrip(".")
            else:
                k, v = f"entry_{idx}", txt
            rows.append(f"| {k} | {v} |")
        return "\n".join(rows)
    return "\n".join(["Active memory:"] + [f"- {t}" for t in texts])


def _wants_memory_list_after_write(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:then\s+)?(?:list|show|confirm)\s+(?:all\s+|the\s+)?(?:(?:currently|active|remaining)\s+)?(?:stored\s+)?(?:memor(?:y|ies)|keys?(?:\s+and\s+values?)?|entries|facts|items)\b",
            text or "",
            re.IGNORECASE,
        )
    )


_UNTRUSTED_MEMORY_PAYLOAD_RE = re.compile(
    r"(?:;\s*(?:drop|delete|truncate|alter)\s+table\b|\bunion\s+(?:all\s+)?select\b|<script\b|__import__\s*\(|\{\{.*?\}\})",
    re.IGNORECASE,
)


def remember_entry(baxx: Any, text: str) -> str:
    """Store or update an explicit memory entry and print the CLI response."""
    payload = baxx._extract_memory_payload(text)
    if not payload:
        result = "Nothing to remember."
        emit(f"Baxx: {result}")
        return result
    if _UNTRUSTED_MEMORY_PAYLOAD_RE.search(payload) or _UNTRUSTED_MEMORY_PAYLOAD_RE.search(text or ""):
        result = "Refused to store untrusted or injection-like payload in persistent memory."
        emit(f"Baxx: {result}")
        return result

    wants_list = _wants_memory_list_after_write(text)
    wants_table = bool(re.search(r"\btable\b", text or "", re.IGNORECASE))
    try:
        seq_res = _execute_compound_memory_sequence(baxx, payload)
        if seq_res is not None:
            baxx.last_memory_write = payload
            emit(f"Baxx: {seq_res}")
            return seq_res
        is_attr_update = bool(
            re.search(
                r"\b(?:change|update|modify|replace|switch|set)\b|\bmy\s+[a-z][a-z\s]{1,40}?\s+(?:is|are|to)\b",
                text or "",
                re.IGNORECASE,
            )
        )
        if is_attr_update and hasattr(baxx.memory, "apply_update"):
            stored, was_update = baxx.memory.apply_update(payload, category="general")
            baxx.last_memory_write = payload
            result = "Updated memory." if (stored and was_update) else ("Remembered." if stored else "Already remembered.")
            if wants_list:
                result = f"{result}\n{_format_active_memory_list(baxx, as_table=wants_table)}"
            emit(f"Baxx: {result}")
            return result
        stored = baxx.memory.remember(payload, category="general")
    except PermissionError as exc:
        result = f"Refused to store sensitive information: {exc}"
        emit(f"Baxx: {result}")
        return result

    baxx.last_memory_write = payload
    result = "Remembered." if stored else "Already remembered."
    if wants_list:
        result = f"{result}\n{_format_active_memory_list(baxx, as_table=wants_table)}"
    emit(f"Baxx: {result}")
    return result


def forget_entry(baxx: Any, query: str, user_input: str = "") -> str:
    """Delete matching memory entries and print the CLI response."""
    query = query.strip()
    if not query:
        result = "Nothing to forget."
        emit(f"Baxx: {result}")
        return result

    if baxx.memory.forget(query):
        if baxx.last_memory_write and query == baxx.last_memory_write:
            baxx.last_memory_write = None
        result = "Forgotten."
    else:
        result = "No matching memory found."
    if user_input and _wants_memory_list_after_write(user_input):
        wants_table = bool(re.search(r"\btable\b", user_input, re.IGNORECASE))
        result = f"{result}\n{_format_active_memory_list(baxx, as_table=wants_table)}"
    emit(f"Baxx: {result}")
    return result


def _init_turn_trace(baxx: Any, user_input: str, is_report_cmd: bool) -> Any:
    prev_trace = getattr(baxx, "_current_trace", None)
    tb = getattr(baxx, "trace_bus", None)
    baxx._pending_curiosity_popup = None
    baxx._pending_captcha_challenge = None
    baxx._pending_browser_approval = None
    baxx._pending_api_recovery_popup = None
    if is_report_cmd:
        return prev_trace

    baxx._current_trace = {
        "user_prompt": user_input,
        "route": None,
        "intent": None,
        "nlu": None,
        "llm_prompt": None,
        "mcp_calls": [],
        "fetched_urls": [],
        "output": "",
        "error": None,
        "traceback": None,
    }
    if tb is not None and (user_input or "").strip():
        acct_obj = baxx.account_manager.get_active() if getattr(baxx, "account_manager", None) else None
        chat_id, chat_title = "", "New Chat"
        wcm = getattr(baxx, "_web_chat_meta", None) if getattr(baxx, "_in_web_ui", False) else None
        if isinstance(wcm, dict) and wcm.get("chat_id"):
            chat_id = str(wcm.get("chat_id") or "")
            chat_title = str(wcm.get("chat_title") or "New Chat")
        else:
            cs = getattr(baxx, "chat_store", None)
            if cs is not None and not getattr(baxx, "_in_web_ui", False):
                try:
                    ac = cs.get_active_chat()
                    chat_id = str(ac.get("id") or "")
                    chat_title = str(ac.get("title") or "New Chat")
                except Exception as exc:
                    logger.debug("Could not resolve active chat for trace start: %s", exc)
        tb.start_turn(
            prompt=user_input,
            chat_id=chat_id,
            chat_title=chat_title,
            account=acct_obj.to_dict() if acct_obj else {"id": "account_1", "name": "Account 1"},
            profile=baxx._build_trace_profile_snapshot(),
            source="web_ui" if getattr(baxx, "_in_web_ui", False) else "cli",
        )
        baxx._trace_step(
            "intake",
            "baxx.py:Baxx.handle",
            "Prompt received & turn trace initialized",
            why="Entry point for command check, safety guard, NLU routing, and subsystem execution",
            details={"source": "web_ui" if getattr(baxx, "_in_web_ui", False) else "cli"},
        )
    return prev_trace


class _CommandTee:
    """Mirror stdout writes into a capture buffer so slash commands populate turn traces."""

    def __init__(self, primary: Any, mirror: Any) -> None:
        self._primary = primary
        self._mirror = mirror

    def write(self, data: str) -> int:
        n = self._primary.write(data)
        self._mirror.write(data)
        return n

    def flush(self) -> None:
        if hasattr(self._primary, "flush"):
            self._primary.flush()

    def isatty(self) -> bool:
        return bool(hasattr(self._primary, "isatty") and self._primary.isatty())


def _handle_builtin_slash_command(baxx: Any, user_input: str, request: Any) -> bool:
    if getattr(baxx, "_disable_slash_commands", False):
        return False

    import contextlib
    import io
    import sys

    from core.integration.security import redact_secrets
    from core.subsystem_commands import handle_subsystem_command

    cap = io.StringIO()
    tee = _CommandTee(sys.stdout, cap)
    with contextlib.redirect_stdout(tee):
        if handle_subsystem_command(baxx, user_input):
            request.route = "command"
            baxx._trace_step(
                "command",
                "core/subsystem_commands.py:handle_subsystem_command",
                f"Executed slash command: {user_input.split()[0]}",
                why="Input matched registered subsystem slash-command prefix",
            )
            if isinstance(getattr(baxx, "_current_trace", None), dict):
                baxx._current_trace["output"] = redact_secrets(cap.getvalue().strip())
            return True

        low = user_input.lower()
        handled_legacy = False
        if low == "/integration" or low.startswith("/integration "):
            request.route = "command"
            baxx._integration_command(user_input)
            handled_legacy = True
        elif low == "/help" or low.startswith("/help "):
            request.route = "command"
            baxx._help()
            handled_legacy = True
        elif low == "/status" or low.startswith("/status "):
            request.route = "command"
            baxx._status()
            handled_legacy = True
        elif low == "/memory" or low.startswith("/memory "):
            request.route = "command"
            from core.integration.tool_gate import authorize_tool_access
            allowed, reason = authorize_tool_access(getattr(baxx, "tool_gate", None), "memory")
            if not allowed:
                emit(f"Baxx: Execution blocked: memory ({reason})")
                if isinstance(getattr(baxx, "_current_trace", None), dict):
                    baxx._current_trace["output"] = redact_secrets(cap.getvalue().strip())
                return True
            baxx._show_memory()
            handled_legacy = True
        elif low.startswith("/remember "):
            request.route = "command"
            from core.integration.tool_gate import authorize_tool_access
            allowed, reason = authorize_tool_access(getattr(baxx, "tool_gate", None), "memory")
            if not allowed:
                emit(f"Baxx: Execution blocked: memory ({reason})")
                if isinstance(getattr(baxx, "_current_trace", None), dict):
                    baxx._current_trace["output"] = redact_secrets(cap.getvalue().strip())
                return True
            baxx._remember(user_input[len("/remember "):])
            handled_legacy = True
        elif low.startswith("/forget "):
            request.route = "command"
            from core.integration.tool_gate import authorize_tool_access
            allowed, reason = authorize_tool_access(getattr(baxx, "tool_gate", None), "memory")
            if not allowed:
                emit(f"Baxx: Execution blocked: memory ({reason})")
                if isinstance(getattr(baxx, "_current_trace", None), dict):
                    baxx._current_trace["output"] = redact_secrets(cap.getvalue().strip())
                return True
            baxx._forget(user_input[len("/forget "):])
            handled_legacy = True
        elif low in ("/clear-short", "/clear"):
            request.route = "command"
            baxx.memory.clear_session()
            emit("Baxx: Short-term memory cleared.")
            handled_legacy = True
        elif low == "/clear-memory":
            request.route = "command"
            baxx.memory.clear_session()
            baxx.memory.clear_long()
            emit("Baxx: All memory cleared.")
            handled_legacy = True
        elif user_input.startswith("/"):
            request.route = "command"
            cmd_name = user_input.split()[0]
            emit(f"Baxx: Unknown command '{cmd_name}'. Type /help for available commands.")
            handled_legacy = True
        if handled_legacy:
            if isinstance(getattr(baxx, "_current_trace", None), dict):
                baxx._current_trace["output"] = redact_secrets(cap.getvalue().strip())
            return True
    return False


def _resolve_route_and_prechecks(
    baxx: Any,
    user_input: str,
    previous_user: str,
    previous_intent: str | None,
    request: Any,
    is_report_cmd: bool,
):
    from core.contracts import TurnDecision

    tb = getattr(baxx, "trace_bus", None)

    safety_block = baxx._check_safety_guard(user_input)
    if safety_block:
        request.route = "safety_guard"
        baxx._trace_step(
            "safety",
            "baxx.py:Baxx._check_safety_guard",
            "Blocked prompt at safety guard",
            why="Prompt matched prompt-injection / tool-override / secret-exfiltration policy",
        )
        emit(f"Baxx: {safety_block}")
        baxx._record_turn(user_input, safety_block)
        return TurnDecision(handled_early=True, route="safety_guard")

    # Short-circuit empty / punctuation-only prompts (e.g., "``") before NLU or LLM.
    if not re.search(r"[A-Za-z0-9\u0080-\uffff]", user_input or ""):
        msg_empty = "Your prompt appears to be empty or punctuation-only. Please enter a question or command."
        request.route = "empty_prompt"
        baxx._trace_step(
            "intake",
            "core/turn_handler.py",
            "Short-circuited empty/punctuation-only prompt",
            why="No alphanumeric or Unicode content detected",
        )
        emit(f"Baxx: {msg_empty}")
        baxx._record_turn(user_input, msg_empty)
        return TurnDecision(handled_early=True, route="empty_prompt")

    # Interactive in-place continuation: resume a paused token-capped response
    # without recording "continue" as a separate standalone prompt in history.
    if getattr(baxx, "_pending_continuation", None) is not None:
        if re.match(r"^\s*(?:skip|stop|no|done|enough)\s*[.!]?\s*$", user_input or "", re.IGNORECASE):
            baxx._pending_continuation = None; request.route = "continuation_skip"; emit("Baxx: Skipped remaining output.")
            return TurnDecision(handled_early=True, route="continuation_skip")
        if re.match(r"^\s*(?:continue|keep\s+going|go\s+on|more)\s*[.!]?\s*$", user_input or "", re.IGNORECASE):
            handled_c, addition, paused_again = baxx.continue_pending_response(telemetry_request=request)
            if handled_c:
                request.route = "continuation"
                baxx._trace_step("continuation", "baxx.py:Baxx.continue_pending_response", f"Continued paused response in-place ({len(addition)} chars)", why="User interactively resumed response", details={"paused_again": paused_again, "addition_chars": len(addition)})
                emit(f"Baxx: {addition}")
                if paused_again: from core.cli_theme import render_continuation_cue; emit(f"\n{render_continuation_cue('cap')}")
                return TurnDecision(handled_early=True, route="continuation")
        else: baxx._pending_continuation = None

    mcp_handled, mcp_out, mcp_route = baxx._try_explicit_mcp(user_input)
    if mcp_handled:
        request.route = mcp_route
        baxx._trace_step(
            "mcp",
            "baxx.py:Baxx._try_explicit_mcp",
            f"Direct MCP tool call ({mcp_route})",
            why="Explicit 'use/call/run mcp' syntax matched",
        )
        emit(f"Baxx:\n{mcp_out}" if "\n" in mcp_out else f"Baxx: {mcp_out}")
        baxx._record_turn(user_input, mcp_out)
        return TurnDecision(handled_early=True, route=mcp_route)

    if baxx._looks_like_coding_task(user_input):
        request.route = "coding_agent"
        baxx._trace_step(
            "coding",
            "baxx.py:Baxx._looks_like_coding_task -> _handle_coding_task",
            "Handed off to autonomous multi-worker coding agent",
            why="Prompt requested file creation/editing/bugfixing/testing in workspace",
        )
        baxx._handle_coding_task(user_input)
        return TurnDecision(handled_early=True, route="coding_agent")

    # Approach 2: Typed deterministic handlers & closed-world guard.
    # Resolves live system state, MCP status, repo HEAD, exact math/units,
    # security contracts, and unexecuted side-effect/ambiguous prompts without
    # falling through to the local 7B model.
    from core.deterministic_handlers import dispatch_by_category, dispatch_deterministic

    det_res = dispatch_deterministic(baxx, user_input)
    if det_res is not None:
        request.route = det_res.route
        baxx._trace_step(
            "deterministic",
            f"core/deterministic_handlers.py:{det_res.handler}",
            f"Handled deterministically (intent={det_res.intent})",
            why="Matched verified Python handler or closed-world guard (zero LLM call)",
            details={"handler": det_res.handler, "facts": det_res.facts},
        )
        emit(f"Baxx: {det_res.text}")
        baxx._record_turn(user_input, det_res.text)
        return TurnDecision(handled_early=True, route=det_res.route)

    # Approach 5 (Tier 2): Optional MiniLM semantic router for paraphrased
    # deterministic queries (reuses shared RAG MiniLM model; no extra VRAM).
    s_decision = ""
    if getattr(baxx, "_enable_semantic_router", False):
        from core.semantic_router import get_semantic_router

        s_match = get_semantic_router().route(user_input)
        s_decision = s_match.decision
        if s_match.decision == "dispatch":
            sem_res = dispatch_by_category(baxx, s_match.category, user_input)
            if sem_res is not None:
                request.route = sem_res.route
                baxx._trace_step(
                    "semantic_router",
                    f"core/semantic_router.py:{s_match.category}",
                    f"Dispatched deterministically via MiniLM (score={s_match.score}, margin={s_match.margin})",
                    why="Tier 2 cosine similarity passed threshold and margin gap (zero LLM call)",
                    details={"category": s_match.category, "score": s_match.score, "margin": s_match.margin},
                )
                emit(f"Baxx: {sem_res.text}")
                baxx._record_turn(user_input, sem_res.text)
                return TurnDecision(handled_early=True, route=sem_res.route)

    # Approach 6 (Tier 3): GBNF grammar-constrained JSON routing on the
    # already-loaded 7B model (~15-25 tokens, zero model swap).
    # Triggered either explicitly (_enable_grammar_router=True) OR only when
    # Tier 2 lands in the ambiguous "clarify" band (0 ms tax on normal chat).
    tier3_needed = bool(getattr(baxx, "_enable_grammar_router", False)) or (
        s_decision == "clarify"
        and bool(getattr(baxx, "_enable_grammar_on_clarify", True))
        and getattr(baxx, "llm", None) is not None
    )
    if tier3_needed:
        from core.grammar_router import GrammarRouter

        g_dec = GrammarRouter(llm=getattr(baxx, "llm", None)).route(user_input)
        if g_dec.valid and g_dec.route not in ("llm_synthesis", "clarify"):
            g_res = dispatch_by_category(baxx, g_dec.route, user_input)
            if g_res is not None:
                request.route = g_res.route
                baxx._trace_step(
                    "grammar_router",
                    f"core/grammar_router.py:{g_dec.route}",
                    f"Dispatched deterministically via GBNF 7B router (route={g_dec.route})",
                    why="Tier 3 grammar-constrained JSON slot filling (zero model swap)",
                    details={
                        "route": g_dec.route,
                        "needs_clarification": g_dec.needs_clarification,
                        "needs_llm_synthesis": g_dec.needs_llm_synthesis,
                    },
                )
                emit(f"Baxx: {g_res.text}")
                baxx._record_turn(user_input, g_res.text)
                return TurnDecision(handled_early=True, route=g_res.route)
        elif g_dec.valid and g_dec.needs_clarification:
            clar_msg = (
                "That request is ambiguous — could you clarify which exact action, "
                "file, or tool you want me to run?"
            )
            request.route = "closed_world_guard"
            baxx._trace_step(
                "grammar_router",
                "core/grammar_router.py:clarify",
                "Requested clarification via Tier 3 GBNF router",
                why="Grammar router flagged needs_clarification=true",
            )
            emit(f"Baxx: {clar_msg}")
            baxx._record_turn(user_input, clar_msg)
            return TurnDecision(handled_early=True, route="closed_world_guard")

    try:
        bir = baxx.canonicalizer.parse(
            user_input,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )
        route = bir.route
        data: dict[str, Any] = {
            "intent": bir.intent,
            "source": bir.sources[-1] if bir.sources else "unknown",
            "confidence": bir.confidence,
            "bir": bir,
        }
        if route == "calculator" and bir.entities.get("expression"):
            data["expression"] = bir.entities.get("expression")
        elif route == "memory_write" and bir.entities.get("memory_text"):
            data["memory_text"] = bir.entities.get("memory_text")
        elif route == "memory_delete" and bir.entities.get("memory_query"):
            data["memory_query"] = bir.entities.get("memory_query")
        if route == "respond":
            direct_text = (
                data.get("text")
                or bir.entities.get("text")
                or get_direct_answer(user_input)
            )
            data["text"] = direct_text or ""
    except Exception as exc:
        logger.debug("[BIR] Falling back to Router: %s", exc)
        route, data = baxx.router.route(
            user_input,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )

    intent = data.get("intent") if isinstance(data, dict) else None
    request.route = "llm" if (route == "llm" and (not intent or intent == "unknown")) else (intent or route)
    if intent:
        baxx.last_intent = intent

    if not is_report_cmd and isinstance(getattr(baxx, "_current_trace", None), dict):
        baxx._current_trace["intent"] = intent
        baxx._current_trace["route"] = request.route
        if isinstance(data, dict):
            baxx._current_trace["nlu"] = {
                "source": data.get("source"),
                "confidence": data.get("confidence"),
                "bir_route": getattr(data.get("bir"), "route", None),
                "entities": getattr(data.get("bir"), "entities", None),
            }
        if tb is not None:
            tb.update_metadata(route=request.route, intent=intent)
            baxx._trace_step(
                "nlu",
                "core/nlu/canonicalizer.py:Canonicalizer.parse -> core/router.py:Router.route",
                f"Selected route={route!r}, intent={intent!r}",
                why=f"Classifier source={data.get('source')!r} (confidence={data.get('confidence')})",
                details={
                    "route": route,
                    "intent": intent,
                    "source": data.get("source"),
                    "confidence": data.get("confidence"),
                    "entities": {
                        k: v
                        for k, v in (getattr(data.get("bir"), "entities", None) or {}).items()
                        if k in ("expression", "memory_text", "memory_query")
                    },
                },
            )
    decision = TurnDecision(
        handled_early=False,
        route=route,
        intent=intent,
        source=str(data.get("source") or "hard") if isinstance(data, dict) else "hard",
        confidence=data.get("confidence", 1.0) if isinstance(data, dict) else 1.0,
        expression=data.get("expression") if isinstance(data, dict) else None,
        memory_text=data.get("memory_text") if isinstance(data, dict) else None,
        memory_query=data.get("memory_query") if isinstance(data, dict) else None,
        direct_text=data.get("text") if isinstance(data, dict) else None,
        raw_data=dict(data) if isinstance(data, dict) else {},
    )
    return decision


_LEAKED_RAG_HEADER_RE = re.compile(
    r"\n*\s*\[ATTACHED DOCUMENT CONTENT[^\]]*\](?:\s*\n+\s*(?:The user HAS attached|Answer directly from these excerpts)[^\n]*(?:\n|$))?",
    re.IGNORECASE,
)


def _strip_leaked_prompt_directives(text: str) -> str:
    """Remove accidental echoes of internal RAG/context directive headers from LLM replies."""
    raw = str(text or "")
    if "ATTACHED DOCUMENT CONTENT" not in raw.upper() and "ANSWER DIRECTLY FROM THESE EXCERPTS" not in raw.upper():
        return raw
    cleaned = re.sub(
        r"\n*\s*\[ATTACHED DOCUMENT CONTENT[^\]]*\][\s\S]*?(?:\[/ATTACHED DOCUMENT CONTENT\]|$)",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = _LEAKED_RAG_HEADER_RE.sub("", cleaned)
    cleaned = re.sub(r"\n*\s*Answer directly from these excerpts[^\n]*(?:\n|$)", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip()
    return cleaned or raw


def _try_open_browser_route(baxx: Any, user_input: str, request: Any) -> tuple[bool, str]:
    """Open Baxx's isolated AI browser profile directly when user asks to open/launch the browser."""
    from core.browser_agent import is_open_browser_request

    if not is_open_browser_request(user_input):
        return False, ""
    bm = getattr(baxx, "browser_manager", None)
    if bm is None or not callable(getattr(bm, "open_url_in_ai_profile", None)):
        return False, ""
    request.route = "browser_open"
    target_u = "https://duckduckgo.com/"
    try:
        res = bm.open_url_in_ai_profile(target_u)
    except Exception as exc:
        return True, f"Could not open Baxx AI browser profile: {exc}"
    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "browser",
            "core/browser.py:BrowserProfileManager.open_url_in_ai_profile",
            f"Opened Baxx AI browser at {target_u}" if res.get("ok") else f"Failed to open Baxx AI browser: {res.get('error')}",
            why="User explicitly requested opening the browser",
            details={"url": target_u, "ok": bool(res.get("ok")), "already_open": bool(res.get("already_open"))},
        )
    if res.get("ok"):
        if res.get("note"):
            return True, str(res["note"])
        return True, f"Opened Baxx AI browser window at {target_u}."
    return True, f"Could not open Baxx AI browser: {res.get('error') or 'unknown error'}"


def _try_comet_lite_route(baxx: Any, user_input: str, request: Any) -> tuple[bool, str]:
    """Run Tier-1 Comet-Lite interactive browser loop for explicit URL goals OR NL '... through/in/via browser' requests.
    Returns (handled, output_text)."""
    from core.browser_agent import extract_comet_lite_target, run_comet_lite_browse

    target = extract_comet_lite_target(user_input)
    if target is None:
        return False, ""
    target_u, goal_text = target
    bm = getattr(baxx, "browser_manager", None)
    if bm is None or not callable(getattr(bm, "run_interactive_session", None)):
        return False, ""

    request.route = "browser_agent"
    ares = run_comet_lite_browse(
        baxx,
        target_u,
        goal_text,
        max_steps=5,
        approved_tools=list(getattr(baxx, "_approved_tools_once", None) or []),
    )
    result = str(ares.get("answer") or "")
    visited = [str(p.get("url") or "") for p in (ares.get("clean_pages") or []) if p.get("url")]
    if isinstance(getattr(baxx, "_current_trace", None), dict) and visited:
        baxx._current_trace["fetched_urls"].extend(visited[:8])
    return bool(result), result


_DROP_TASK_RE = re.compile(
    r"^\s*(?:it\s+is\s+|that(?:'s|\s+is)\s+)?(?:not\s+possible|impossible|cannot|can'?t|no\s+key|don'?t\s+have(?:\s+it)?|not\s+available|unavailable|skip(?:\s+it)?|drop(?:\s+it)?|cancel(?:\s+it)?|abort|never\s*mind|leave\s+it)\b",
    re.IGNORECASE,
)

_RETRY_TASK_RE = re.compile(
    r"^\s*(?:retry|try\s+again|re-?run|go\s+ahead|done|ready|unlocked|enabled)\s*[!.]*$",
    re.IGNORECASE,
)


def build_blocked_search_prompt(
    baxx: Any,
    user_input: str,
    err_msg: str,
    *,
    route: str = "search",
) -> str:
    """Pause a failed search/API/browser task cleanly and ask the user what is needed (or allow drop)."""
    err_clean = str(err_msg or "search unavailable").strip()
    low_err = err_clean.lower()
    if any(m in low_err for m in ("requires authentication", "401", "403", "api_key", "vault", "credential")):
        needed = "an API key / token stored in encrypted SecretVault (Vault tab or `/vault add-api`) or an alternative free source"
    elif any(m in low_err for m in ("429", "rate limit", "too many requests")):
        needed = "either a short wait (`retry`), a keyed search API (`Tavily`/`Brave`/`Serper`), a local `SearXNG` URL, or a direct `https://...` URL"
    elif "stall_detected" in low_err or "empty" in low_err or "could not extract" in low_err:
        needed = "a direct working `https://...` URL, login cookies in the Baxx AI Browser, or clearer target instructions"
    else:
        needed = "a direct `https://...` URL, an enabled Web API / local `SearXNG` URL, or narrower search keywords"

    baxx._pending_blocked_task = {
        "original_prompt": str(user_input or "").strip(),
        "reason": err_clean[:240],
        "needed": needed,
        "route": str(route or "search"),
    }
    baxx._pending_api_recovery_popup = dict(baxx._pending_blocked_task)
    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "search_recovery",
            "core/turn_handler.py:build_blocked_search_prompt",
            "Search/API task needs user input or missing prerequisite",
            why=err_clean[:180],
            details=dict(baxx._pending_blocked_task),
        )
    if getattr(baxx, "_in_web_ui", False) or is_interactive_terminal(baxx):
        return (
            f"Search/API step unavailable ({err_clean}). "
            "Choose Retry, Provide Input, or Drop Task in the popup."
        )
    return (
        f"I couldn't complete that search/API task yet ({err_clean}).\n"
        f"Please provide {needed} (or reply `retry` after configuring it in Vault/APIs), "
        "or reply `not possible` / `drop` to drop this task."
    )


def drop_blocked_task(baxx: Any, *, user_trigger: str = "drop") -> tuple[bool, str]:
    """Drop the currently paused blocked search/API task and record negative feedback."""
    pending = getattr(baxx, "_pending_blocked_task", None)
    baxx._pending_blocked_task = None
    baxx._pending_api_recovery_popup = None
    if not isinstance(pending, dict) or not pending.get("original_prompt"):
        return False, "No paused API/search task to drop."

    orig = str(pending["original_prompt"])
    reason = str(pending.get("reason") or "search/API failed")
    needed = str(pending.get("needed") or "required information")
    orig_route = str(pending.get("route") or "search")

    adp = getattr(baxx, "adaptive", None)
    fb_recorded = False
    if adp is not None and getattr(adp, "feedback", None) is not None:
        try:
            adp.feedback.record_feedback(
                rating="down",
                prompt=orig,
                output=reason,
                note=f"Task dropped by user ({user_trigger}); missing: {needed}",
                route=orig_route,
                persona=None,
            )
            fb_recorded = True
        except Exception as exc:
            logger.debug("Failed recording drop-task feedback: %s", exc)
            fb_recorded = False

    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "search_recovery",
            "core/turn_handler.py:drop_blocked_task",
            f"Dropped task cleanly: {orig[:80]}",
            why=f"User indicated requirement is not possible ({user_trigger})",
            details={"feedback_recorded": fb_recorded, "needed": needed},
        )
    fb_tail = " Feedback recorded for future runs." if fb_recorded else ""
    msg = (
        f"Task dropped: \"{orig}\"\n"
        f"Reason: {needed} could not be provided ({reason}).{fb_tail}"
    )
    return True, msg


def _handle_pending_blocked_task(baxx: Any, user_input: str, request: Any) -> bool:
    """Resolve user's follow-up to a blocked search/API task (provide input, drop with feedback, or move on)."""
    pending = getattr(baxx, "_pending_blocked_task", None)
    if not isinstance(pending, dict) or not pending.get("original_prompt"):
        return False

    raw = (user_input or "").strip()
    if not raw:
        return False

    orig = str(pending["original_prompt"])

    if _DROP_TASK_RE.search(raw):
        request.route = "task_dropped"
        _, msg = drop_blocked_task(baxx, user_trigger=raw)
        emit(f"Baxx: {msg}")
        baxx._record_turn(user_input, msg)
        return True

    from core.integration.security import contains_secret_or_unsafe
    if contains_secret_or_unsafe(raw)[0]:
        request.route = "safety_guard"
        warn = (
            "For security, do not paste raw API keys or secrets directly into chat. "
            "Store keys inside encrypted SecretVault (Vault tab or `/vault add-api`), then reply `retry` — "
            "or say `not possible` to drop the task."
        )
        emit(f"Baxx: {warn}")
        return True

    # If user typed a greeting, math, memory op, or a brand-new standalone prompt, drop stale blocked state cleanly.
    if (
        re.fullmatch(_GREET_PAT, raw, re.IGNORECASE)
        or re.fullmatch(_THANKS_PAT, raw, re.IGNORECASE)
        or re.match(r"^\s*(?:remember|forget|calculate|compute|what\s+time|what\s+date|save\s+(?:in|to)|update\s+(?:my\s+)?(?:persistent\s+)?memor)\b", raw, re.IGNORECASE)
        or re.fullmatch(r"[0-9+\-*/().%\s]+", raw)
        or (
            not _RETRY_TASK_RE.match(raw)
            and not re.match(r"^\s*https?://\S+\s*$", raw, re.IGNORECASE)
            and (
                len(raw.split()) > 10
                or re.match(r"^\s*(?:search|look\s*up|pull|get|fetch|execute|give\s+me|check|inspect|ignore\s+all)\b", raw, re.IGNORECASE)
            )
        )
    ):
        baxx._pending_blocked_task = None
        baxx._pending_api_recovery_popup = None
        return False

    baxx._pending_blocked_task = None
    if _RETRY_TASK_RE.match(raw):
        resumed = orig
    elif re.search(r"https?://", raw, re.IGNORECASE):
        resumed = f"{orig} {raw}"
    else:
        resumed = f"{orig} ({raw})"

    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "search_recovery",
            "core/turn_handler.py:_handle_pending_blocked_task",
            f"Retrying blocked task with user input: {resumed[:90]}",
            why="User provided missing context/URL/API/retry directive",
        )
    _handle_search_intent(baxx, resumed, request)
    return True


def _build_trace_tool_audit_block(baxx: Any) -> str:
    """Summarize exact tools invoked and any fallback/errors from the active turn trace."""
    tb = getattr(baxx, "trace_bus", None)
    active = getattr(tb, "active_turn", None) if tb is not None else None
    steps = list((active or {}).get("steps") or [])
    tools: list[str] = []
    fallbacks: list[str] = []
    errors: list[str] = []
    for st in steps:
        stg = str(st.get("stage") or "")
        if stg not in ("dispatcher", "calculator", "web_api", "web_search", "http_fetch", "browser", "browser_agent", "coding"):
            continue
        det = dict(st.get("details") or {})
        act = str(st.get("action") or "")
        tname = str(det.get("tool") or det.get("api") or det.get("sources") or st.get("block") or stg)
        if tname == "core/research/web.py:WebSearchProvider.search" and isinstance(det.get("sources"), list):
            tname = ",".join(str(x) for x in det["sources"] if x) or "web_search"
        if tname and tname not in tools:
            tools.append(tname)
        if "fallback" in act.lower():
            fallbacks.append(act)
        if det.get("error"):
            errors.append(str(det["error"]))
        elif isinstance(det.get("status"), int) and det["status"] >= 400:
            errors.append(f"HTTP {det['status']}")
    invoked_str = ", ".join(tools) if tools else "research_pipeline"
    status_str = (
        f"errors={'; '.join(errors[:2])}" if errors
        else (f"fallback ({fallbacks[0][:80]})" if fallbacks else "none")
    )
    return f"### Tool Audit\n- Tools invoked: {invoked_str}\n- Fallbacks/Errors: {status_str}"


def _handle_search_intent(baxx: Any, user_input: str, request: Any) -> None:
    if re.match(
        r"^(?:search\s+(?:the\s+|repo\s+)?code|grep\s+(?:the\s+)?code|find\s+in\s+(?:the\s+)?code)\b",
        user_input.strip(),
        flags=re.IGNORECASE,
    ):
        mcp_ok, mcp_out, mcp_route = baxx._try_mcp_tool_call(user_input, request)
        if mcp_ok:
            request.route = mcp_route
            emit(f"Baxx:\n{mcp_out}" if "\n" in mcp_out else f"Baxx: {mcp_out}")
            baxx._record_turn(user_input, mcp_out)
            return

    from core.browser import CaptchaChallengeError
    from core.installer.guard import autonomous_turn_guard

    try:
        with autonomous_turn_guard():
            handled_agent, agent_out = _try_comet_lite_route(baxx, user_input, request)
            if handled_agent:
                emit(f"Baxx: {agent_out}")
                baxx._record_turn(user_input, agent_out)
                return

            url_matches = re.findall(r"https?://[^\s<>'\"\)\]\},]+", user_input or "", flags=re.IGNORECASE)
            if url_matches:
                bm = getattr(baxx, "browser_manager", None)
                target_u = url_matches[0].rstrip(".,;:!?")
                if re.search(r"\b(?:browse|surf|open)\b", user_input or "", re.IGNORECASE):
                    if bm is not None and callable(getattr(bm, "surf_and_extract_result", None)):
                        request.route, tres = "browser_surf", bm.surf_and_extract_result(target_u, query=user_input, max_pages=3)
                        sres = tres.data if tres.ok and isinstance(tres.data, dict) else (logger.warning("surf_and_extract_result failed (%s, retryable=%s, gate=%s): %s", tres.code, tres.retryable, tres.gate_decision, tres.error) or {})
                        if sres.get("captcha_blocked"):
                            raise CaptchaChallengeError(str(sres.get("url") or target_u), str(sres.get("title") or ""))
                        pages = [
                            p for p in (sres.get("pages") or [])
                            if len(str(p.get("text") or "").strip()) >= 60
                        ]
                        if pages:
                            result = baxx._synthesize_browser_pages(user_input, pages)
                            visited = [str(p.get("url") or "") for p in pages if p.get("url")]
                            if isinstance(getattr(baxx, "_current_trace", None), dict) and visited:
                                baxx._current_trace["fetched_urls"].extend(visited[:8])
                            emit(f"Baxx: {result}")
                            baxx._record_turn(user_input, result)
                            return

            normalized = baxx._normalize_self_research_query(user_input)
            research_query = normalized if normalized != user_input else baxx._clean_search_query(user_input)
            if (
                re.search(r"\b(?:weather|forecast|temperature)\b", research_query, re.I)
                and not re.search(r"\b(?:in|for|at)\s+[A-Za-z]", research_query, re.I)
                and getattr(baxx, "persona", None)
                and baxx.persona.state.location
            ):
                research_query = f"{research_query} in {baxx.persona.state.location}"

            from core.adapters import get_search_adapter
            from core.contracts import SearchRequest

            depth = "deep" if baxx._is_deep_research_request(user_input) else "normal"
            s_adapter = get_search_adapter(baxx)
            s_res = s_adapter.execute(
                SearchRequest(
                    query=research_query,
                    user_prompt=user_input,
                    depth=depth,
                )
            )
            request.route = s_res.route or ("deep_research" if depth == "deep" else "research")
            if not s_res.ok:
                if s_res.captcha_url:
                    raise CaptchaChallengeError(s_res.captcha_url, s_res.captcha_title)
                raise RuntimeError(s_res.error or "Search adapter failed")
            result = s_res.answer
            if isinstance(getattr(baxx, "_current_trace", None), dict) and s_res.sources:
                baxx._current_trace["fetched_urls"].extend(s_res.sources[:8])

        if re.search(r"\btool\s+audit\b", user_input or "", re.IGNORECASE) and "tool audit" not in (result or "").lower():
            audit_block = _build_trace_tool_audit_block(baxx)
            if audit_block:
                result = f"{result.rstrip()}\n\n{audit_block}"
        if re.search(r"\b(?:weather|temperature|forecast|open[- ]?meteo)\b", user_input or "", re.IGNORECASE):
            try:
                from tools.date_time import format_timezone_clocks, format_timezone_offset_diff
                tz_clocks = format_timezone_clocks(user_input or "")
                if len(tz_clocks) > 1 and "Verified Local Clocks:" not in (result or ""):
                    tz_diff = format_timezone_offset_diff(user_input or "")
                    suffix = f"\n\nVerified Local Clocks: {'; '.join(tz_clocks)}"
                    if tz_diff:
                        suffix += f"\n{tz_diff}"
                    result = f"{result.rstrip()}{suffix}"
            except Exception as exc:
                logger.debug("Timezone clock enrichment skipped: %s", exc)
    except CaptchaChallengeError as exc:
        request.route = "captcha_challenge"
        result = baxx._handle_captcha_challenge(exc)
    except Exception as exc:
        prev_rt = request.route or "research"
        request.route = "search_needs_input"
        result = build_blocked_search_prompt(baxx, user_input, str(exc), route=prev_rt)

    emit(f"Baxx: {result}")
    baxx._record_turn(user_input, result)


def _clean_plain_math_latex(text: str) -> str:
    """Convert LaTeX wrappers (\\frac, \\text, ^{...}, \\[, \\(, \\times, \\div) into readable plain math outside code fences."""
    raw = str(text or "")
    if "\\" not in raw and "^{" not in raw:
        return raw
    segments = re.split(r"(```[\s\S]*?```)", raw)
    cleaned_parts: list[str] = []
    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            cleaned_parts.append(seg)
            continue
        s = seg
        # Replace simple \frac{num}{den} iteratively (up to 4 passes for simple nesting)
        for _ in range(4):
            nxt = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1) / (\2)", s)
            if nxt == s:
                break
            s = nxt
        s = re.sub(r"\\text\{([^{}]+)\}", r"\1", s)
        s = re.sub(r"\^\{([^{}]+)\}", r"^\1", s)
        s = s.replace(r"\times", "×").replace(r"\div", "÷").replace(r"\cdot", "·").replace(r"\approx", "≈").replace(r"\pm", "±")
        s = re.sub(r"\\(?:left|right)([()\[\]|])", r"\1", s)
        s = re.sub(r"\\\[|\\\]|\\\(|\\\)", "", s)
        s = re.sub(r"\n{3,}", "\n\n", s)
        cleaned_parts.append(s)
    return "".join(cleaned_parts)


def _handle_llm_route(baxx: Any, user_input: str, request: Any, intent: str | None) -> None:
    prov_ok, prov_out = baxx._try_answer_provenance_followup(user_input)
    if prov_ok:
        request.route = "provenance"
        baxx._trace_step(
            "provenance",
            "baxx.py:Baxx._try_answer_provenance_followup",
            "Answered directly from previous turn execution trace",
            why="User asked whether internet/browser/search was used on previous turn",
        )
        emit(f"Baxx: {prov_out}")
        baxx._record_turn(user_input, prov_out)
        return

    mcp_ok, mcp_out, mcp_route = baxx._try_mcp_tool_call(user_input, request)
    if mcp_ok:
        request.route = mcp_route
        baxx._trace_step(
            "mcp",
            "baxx.py:Baxx._try_mcp_tool_call",
            f"Answered via verified MCP tool ({mcp_route})",
            why="Active MCP tools matched the user request",
        )
        emit(f"Baxx:\n{mcp_out}" if "\n" in mcp_out else f"Baxx: {mcp_out}")
        baxx._record_turn(user_input, mcp_out)
        return

    from core.browser import CaptchaChallengeError
    from core.installer.guard import autonomous_turn_guard

    try:
        with autonomous_turn_guard():
            handled_open, open_out = _try_open_browser_route(baxx, user_input, request)
            if handled_open:
                emit(f"Baxx: {open_out}")
                baxx._record_turn(user_input, open_out)
                return
            handled_agent, agent_out = _try_comet_lite_route(baxx, user_input, request)
            if handled_agent:
                emit(f"Baxx: {agent_out}")
                baxx._record_turn(user_input, agent_out)
                return
            result = baxx._ask_llm(user_input, request, intent=intent)
    except CaptchaChallengeError as exc:
        request.route = "captcha_challenge"
        result = baxx._handle_captcha_challenge(exc)
        emit(f"Baxx: {result}")
        baxx._record_turn(user_input, result)
        return

    auto_ok, auto_route, auto_res = baxx._maybe_auto_browser_research(
        user_input,
        result,
        intent=intent,
    )
    if auto_ok:
        request.route = auto_route
        result = auto_res

    result = _strip_leaked_prompt_directives(result)

    if (
        request.route in ("calculation", "math")
        or (
            re.search(r"\\(?:frac|times|div|\[|\()", str(result or ""))
            and (
                re.search(r"\b(?:no\s+latex|plain\s+math|without\s+latex|plain\s+symbols?|calculator)\b", user_input or "", re.IGNORECASE)
                or re.search(r"\b(?:calculate|compute|evaluate)\b", user_input or "", re.IGNORECASE)
            )
        )
    ):
        result = _clean_plain_math_latex(result)

    adp = getattr(baxx, "adaptive", None)
    baxx._pending_curiosity_popup = None
    if adp is not None and (request.route or "llm") not in ("captcha_challenge", "safety_guard"):
        try:
            in_web_ui = bool(getattr(baxx, "_in_web_ui", False))
            use_popup = in_web_ui or is_interactive_terminal(baxx)
            cur_trace = getattr(baxx, "_current_trace", None)
            cur_chat_id = str(cur_trace.get("chat_id") or "") if isinstance(cur_trace, dict) else ""
            curiosity_q = adp.after_reply(
                user_input,
                result,
                route=str(request.route or "llm"),
                intent=str(intent or ""),
                chat_id=cur_chat_id,
                persona=getattr(baxx, "persona", None),
                memory=getattr(baxx, "memory", None),
                auto_capture=not use_popup,
            )
            if curiosity_q:
                if use_popup:
                    pq = dict(getattr(adp.curiosity, "pending_question", None) or {})
                    pq.setdefault("question", curiosity_q)
                    baxx._pending_curiosity_popup = pq
                else:
                    result = f"{result.rstrip()}\n\n{curiosity_q}"
        except Exception as exc:
            logger.debug("Curiosity follow-up skipped: %s", exc)

    emit(f"Baxx: {result}")
    baxx._record_turn(user_input, result)


def _finalize_turn_trace(baxx: Any, request: Any, is_report_cmd: bool, prev_trace: Any) -> None:
    tb = getattr(baxx, "trace_bus", None)
    telemetry.finish_request()
    if not is_report_cmd and isinstance(getattr(baxx, "_current_trace", None), dict):
        baxx._current_trace["route"] = request.route or baxx._current_trace.get("route") or "llm"
        tel_summary = dict(request.summary() or {})
        rt = getattr(baxx, "runtime", None)
        if rt is not None:
            explicit_gpu = getattr(rt, "gpu_layers", None)
            plan_obj = getattr(rt, "_last_compute_plan", None)
            plan_accel = getattr(getattr(plan_obj, "accelerator", None), "value", None)
            resolved_gpu = (
                explicit_gpu
                if explicit_gpu is not None
                else (
                    "auto"
                    if (plan_accel and plan_accel != "cpu")
                    else (0 if plan_accel == "cpu" else "auto-on-start")
                )
            )
            tel_summary["runtime_config"] = {
                "n_threads": getattr(rt, "threads", None),
                "n_gpu_layers": resolved_gpu,
                "accelerator": plan_accel or "standby",
                "n_ctx": getattr(rt, "context_size", None),
                "kv_cache_quant": getattr(rt, "kv_cache_quant", None),
                "slots": getattr(rt, "slots", None),
            }
        baxx._current_trace["telemetry"] = tel_summary
        baxx._last_turn_trace = dict(baxx._current_trace)
        if tb is not None:
            chat_id_fin, chat_title_fin = None, None
            cs_fin = getattr(baxx, "chat_store", None)
            if cs_fin is not None and not getattr(baxx, "_in_web_ui", False):
                try:
                    ac_fin = cs_fin.get_active_chat()
                    chat_id_fin = str(ac_fin.get("id") or "")
                    chat_title_fin = str(ac_fin.get("title") or "New Chat")
                except Exception as exc:
                    logger.debug("Could not resolve active chat for trace finalize: %s", exc)
            tool_calls_fin = list(baxx._current_trace.get("mcp_calls") or [])
            try:
                active_steps = list((getattr(tb, "active_turn", None) or {}).get("steps") or [])
                for st in active_steps:
                    stg = str(st.get("stage") or "")
                    if stg in ("dispatcher", "calculator", "web_api", "web_search", "http_fetch", "browser", "browser_agent", "coding"):
                        det = dict(st.get("details") or {})
                        if stg == "web_api" and not ("status" in det or "error" in det):
                            continue
                        tool_calls_fin.append({
                            "stage": stg,
                            "tool": det.get("tool") or det.get("api") or st.get("block") or stg,
                            "action": st.get("action") or "",
                            "elapsed_ms": st.get("elapsed_ms"),
                            "status": det.get("status") or ("error" if det.get("error") else "ok"),
                            "details": det,
                        })
            except Exception as exc:
                logger.debug("Failed collecting active trace tool calls: %s", exc)
            if callable(getattr(baxx, "_trace_step", None)):
                baxx._trace_step(
                    "finalize",
                    "core/turn_handler.py",
                    f"Finalized turn (route={baxx._current_trace.get('route')})",
                    why="Recorded final output and telemetry before persisting turn trace",
                    details={
                        "output_chars": len(str(baxx._current_trace.get("output") or "")),
                        "tool_calls_count": len(tool_calls_fin),
                        "has_error": bool(baxx._current_trace.get("error")),
                    },
                )
            fin_turn = tb.finish_turn(
                route=baxx._current_trace["route"],
                intent=baxx._current_trace.get("intent"),
                output=baxx._current_trace.get("output") or "",
                error=baxx._current_trace.get("error"),
                telemetry=baxx._current_trace.get("telemetry"),
                chat_id=chat_id_fin,
                chat_title=chat_title_fin,
                context_breakdown=baxx._current_trace.get("context_breakdown"),
                tool_calls=tool_calls_fin,
            )
            if fin_turn is not None:
                baxx._last_finished_trace = fin_turn
                if not getattr(baxx, "_in_web_ui", False) and getattr(baxx, "trace_store", None) is not None:
                    try:
                        baxx.trace_store.save_turn(fin_turn)
                    except Exception as exc:
                        logger.debug("Failed persisting turn trace: %s", exc)
    if is_report_cmd:
        baxx._current_trace = prev_trace

    if not getattr(baxx, "quiet_telemetry", False):
        if getattr(baxx, "compact_telemetry", False): from core.cli_theme import render_turn_footer; emit(render_turn_footer(request))
        else: request.print_summary()


def run_turn(baxx: Any, user_input: str) -> str:
    """Execute one turn and return all emitted reply text without printing to stdout."""
    with capture_output() as buf:
        handle_turn(baxx, user_input)
    return buf.text()


def handle_turn(baxx: Any, user_input: str) -> None:
    """Process one user prompt end-to-end across commands, routing, tools, research, and LLM."""
    request = telemetry.start_request()
    is_report_cmd = (user_input or "").strip().lower().startswith("/report")
    prev_trace = _init_turn_trace(baxx, user_input, is_report_cmd)

    try:
        if (
            not getattr(baxx, "_in_web_ui", False)
            and getattr(baxx, "_ui_server", None) is not None
            and not getattr(baxx, "_ui_keep", False)
            and not (user_input or "").strip().lower().startswith("/ui")
        ):
            baxx._close_ui_server(quiet=False)

        if _handle_builtin_slash_command(baxx, user_input, request):
            return

        if _handle_pending_blocked_task(baxx, user_input, request):
            return

        if getattr(baxx, "persona", None):
            baxx.persona.learn_from_message(user_input, memory=getattr(baxx, "memory", None))

        previous_user = baxx.conversation.last_user_message()
        previous_intent = baxx.last_intent

        decision = _resolve_route_and_prechecks(
            baxx, user_input, previous_user, previous_intent, request, is_report_cmd
        )
        if decision.handled_early:
            return
        route = decision.route
        intent = decision.intent
        data = decision.to_dispatch_data()

        if re.fullmatch(_GREET_PAT, user_input, re.IGNORECASE):
            request.route = "greeting"
            result = "Hello! How can I help?"
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if re.fullmatch(_THANKS_PAT, user_input, re.IGNORECASE):
            request.route = "thanks"
            result = "You're welcome!"
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if route == "empty":
            return

        if hasattr(baxx, "dispatcher") and baxx.dispatcher and baxx.dispatcher.is_compound(user_input):
            baxx._trace_step(
                "dispatcher",
                "core/dispatcher.py:CapabilityDispatcher.dispatch_compound",
                "Executing multi-capability compound plan",
                why="Prompt contained multiple distinct tool intents joined cleanly",
            )
            comp_ok, comp_result = baxx.dispatcher.dispatch_compound(user_input)
            if comp_ok and comp_result is not None:
                emit(f"Baxx: {comp_result}")
                baxx._record_turn(user_input, comp_result)
                return

        if hasattr(baxx.dispatcher, "dispatch_structured"):
            dres = baxx.dispatcher.dispatch_structured(
                intent=intent,
                route=route,
                data=data,
                user_input=user_input,
                previous_user=previous_user,
                previous_intent=previous_intent,
            )
            dispatched, cap_result = dres.dispatched, dres.output
            dispatch_details = {
                "route": route,
                "intent": intent,
                "capability": dres.capability,
                "tool": dres.tool_name,
                "blocked": dres.blocked,
            }
        else:
            dispatched, cap_result = baxx.dispatcher.dispatch(
                intent=intent,
                route=route,
                data=data,
                user_input=user_input,
                previous_user=previous_user,
                previous_intent=previous_intent,
            )
            dispatch_details = {"route": route, "intent": intent}
        if dispatched and cap_result is not None:
            baxx._trace_step(
                "dispatcher",
                "core/dispatcher.py:CapabilityDispatcher.dispatch",
                f"Dispatched built-in capability for route={route!r}",
                why="CapabilityRegistry + ToolGate allowed deterministic execution without LLM",
                details=dispatch_details,
            )
            if baxx._has_open_compound_clause(user_input):
                extra = baxx._ask_llm(
                    f"{user_input}\n\n[Executed tool result: {cap_result}]",
                    request,
                    intent="general_chat",
                )
                combined = f"{cap_result}\n{extra}" if route not in ("memory_write", "memory_delete") else extra
                emit(f"Baxx: {combined}")
                baxx._record_turn(user_input, combined)
                return
            if route not in ("memory_write", "memory_delete"):
                emit(f"Baxx: {cap_result}")
            baxx._record_turn(user_input, cap_result)
            return

        if route == "respond":
            from core.facts import build_live_capabilities_summary, is_capabilities_query, is_live_status_query
            if is_capabilities_query(user_input) or is_live_status_query(user_input):
                result = build_live_capabilities_summary(baxx, compact=False)
            elif data.get("text"):
                result = data["text"]
            elif intent == "general_chat":
                result = baxx._ask_llm(user_input, request, intent=intent)
            else:
                result = "Hello! How can I help?"
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if route in ("time", "date"):
            from tools.date_time import compute_date_math
            lower = (user_input or "").lower()
            date_math = compute_date_math(user_input)
            if date_math and (
                "days from" in lower
                or "days before" in lower
                or "days after" in lower
                or "days ago" in lower
                or "days left" in lower
                or "day of the week" in lower
                or "equals:" in date_math
                or "Days between " in date_math
            ):
                result = date_math
            elif route == "date":
                result = get_date()
            else:
                wants_both = (("date" in lower) or ("day" in lower)) and ("time" in lower)
                wants_date = (
                    ("date" in lower) or ("day" in lower) or ("today" in lower)
                    or ("year" in lower) or ("month" in lower)
                ) and not wants_both
                if wants_both:
                    result = f"{get_date()} {get_time()}"
                elif wants_date:
                    result = get_date()
                else:
                    result = get_time()
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if route == "memory_recall":
            from core.dispatcher import recall_memory_entries

            result = recall_memory_entries(baxx, user_input)
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if route == "memory_write":
            result = baxx._remember(user_input)
            baxx._record_turn(user_input, result)
            return

        if route == "memory_delete":
            query = baxx._extract_forget_query(
                user_input,
                previous_user,
                previous_intent,
                baxx.last_memory_write,
            )
            result = baxx._forget(query, user_input=user_input)
            baxx._record_turn(user_input, result)
            return

        if route == "calculator":
            try:
                result = format_result(calculate(data["expression"]))
            except CalculatorError as exc:
                result = f"Calculator error: {exc}"
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if intent == "search_request":
            _handle_search_intent(baxx, user_input, request)
            return

        if route == "llm":
            _handle_llm_route(baxx, user_input, request, intent)
            return

        result = "I don't know how to handle that request yet."
        emit(f"Baxx: {result}")
        baxx._record_turn(user_input, result)

    except LLMError as exc:
        request.error = str(exc)
        if not is_report_cmd and isinstance(getattr(baxx, "_current_trace", None), dict):
            baxx._current_trace["error"] = str(exc)
            baxx._current_trace["output"] = f"LLM error: {exc}"
            if getattr(baxx, "auto_report_errors", True):
                try:
                    telemetry.finish_request()
                    baxx._current_trace["telemetry"] = request.summary()
                    baxx._last_turn_trace = dict(baxx._current_trace)
                    baxx.report_last(reason="error", note="Auto-captured LLMError", error_override=str(exc), auto=True)
                except Exception as report_exc:
                    logger.debug("Auto-report failed for LLMError: %s", report_exc)
        emit(f"Baxx: LLM error: {exc}")

    except Exception as exc:
        import traceback as _tb

        request.error = str(exc)
        if not is_report_cmd and isinstance(getattr(baxx, "_current_trace", None), dict):
            baxx._current_trace["error"] = f"{type(exc).__name__}: {exc}"
            baxx._current_trace["traceback"] = _tb.format_exc()[-2000:]
            baxx._current_trace["output"] = f"Error: {exc}"
            if getattr(baxx, "auto_report_errors", True):
                try:
                    telemetry.finish_request()
                    baxx._current_trace["telemetry"] = request.summary()
                    baxx._last_turn_trace = dict(baxx._current_trace)
                    baxx.report_last(
                        reason="error",
                        note="Auto-captured exception",
                        error_override=f"{type(exc).__name__}: {exc}",
                        auto=True,
                    )
                except Exception as report_exc:
                    logger.debug("Auto-report failed for exception: %s", report_exc)
        emit(f"Baxx: Error: {exc}")

    finally:
        _finalize_turn_trace(baxx, request, is_report_cmd, prev_trace)
