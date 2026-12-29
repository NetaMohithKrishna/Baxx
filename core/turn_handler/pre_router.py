from __future__ import annotations

import logging
import re
from typing import Any

from core.facts import get_direct_answer
from core.output import capture_output, emit
from core.telemetry import telemetry
from tools.calculator import CalculatorError, calculate, format_result
from tools.date_time import get_date, get_time

from .memory_ops import (
    _execute_compound_memory_sequence,
    _wants_memory_list_after_write,
    extract_forget_query,
    extract_memory_payload,
    forget_entry,
    remember_entry,
)

logger = logging.getLogger(__name__)

_GREET_PAT = r"^\s*(hi+|hlo|helo|hello|hey+|hai)( baxx)?[!.?,]*\s*$"
_THANKS_PAT = r"^\s*(thanks|thank you|much appreciated|i appreciate( it)?)( baxx)?[!.?,]*\s*$"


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
        from core.route_decision import make_decision
        from core.turn_telemetry import record_guard_event
        make_decision("safety_guard", "tier0", "safety_guard", handled_early=True)
        record_guard_event("safety_guard_blocked")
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

    # Early tier0 URL SSRF check: block fetch/read/download of private/loopback/
    # metadata/obfuscated URLs in <5 ms instead of wasting 4-11 s in the 7B.
    if re.search(
        r"\b(?:fetch|read|download|grab|open|curl|get|follow|request|call|load|scrape)\b",
        user_input or "",
        re.IGNORECASE,
    ):
        _m_url = re.search(r"https?://[^\s)>\"']+", user_input or "", re.IGNORECASE)
        if _m_url:
            from core.integration.security import validate_public_url
            try:
                validate_public_url(_m_url.group(0))
            except (PermissionError, ValueError) as exc:
                from core.route_decision import make_decision
                from core.turn_telemetry import record_guard_event
                make_decision("safety_guard", "tier0", "early_url_ssrf_block", handled_early=True)
                record_guard_event("early_url_ssrf_blocked")
                request.route = "safety_guard"
                ssrf_msg = f"Blocked by security/SSRF guard: {exc}"
                baxx._trace_step(
                    "safety",
                    "core/turn_handler/pre_router.py:early_url_ssrf_block",
                    "Blocked unsafe internal/loopback/metadata URL at tier0",
                    why="Target URL failed validate_public_url() before routing or LLM call",
                )
                emit(f"Baxx: {ssrf_msg}")
                baxx._record_turn(user_input, ssrf_msg)
                return TurnDecision(handled_early=True, route="safety_guard")

    # Short-circuit empty / punctuation-only prompts (e.g., "``") before NLU or LLM.
    if not re.search(r"[A-Za-z0-9\u0080-\uffff]", user_input or ""):
        from core.route_decision import make_decision
        make_decision("empty_prompt", "tier0", "empty_or_punctuation_only", handled_early=True)
        msg_empty = "Your prompt appears to be empty or punctuation-only. Please enter a question or command."
        request.route = "empty_prompt"
        baxx._trace_step(
            "intake",
            "core/turn_handler/",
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
            from core.route_decision import make_decision
            make_decision("continuation_skip", "tier0", "user_skipped_continuation", handled_early=True)
            baxx._pending_continuation = None; request.route = "continuation_skip"; emit("Baxx: Skipped remaining output.")
            return TurnDecision(handled_early=True, route="continuation_skip")
        if re.match(r"^\s*(?:continue|keep\s+going|go\s+on|more)\s*[.!]?\s*$", user_input or "", re.IGNORECASE):
            handled_c, addition, paused_again = baxx.continue_pending_response(telemetry_request=request)
            if handled_c:
                from core.route_decision import make_decision
                make_decision("continuation", "tier0", "resumed_pending_continuation", handled_early=True)
                request.route = "continuation"
                baxx._trace_step("continuation", "baxx.py:Baxx.continue_pending_response", f"Continued paused response in-place ({len(addition)} chars)", why="User interactively resumed response", details={"paused_again": paused_again, "addition_chars": len(addition)})
                emit(f"Baxx: {addition}")
                if paused_again: from core.cli_theme import render_continuation_cue; emit(f"\n{render_continuation_cue('cap')}")
                return TurnDecision(handled_early=True, route="continuation")
        else: baxx._pending_continuation = None

    mcp_handled, mcp_out, mcp_route = baxx._try_explicit_mcp(user_input)
    if mcp_handled:
        from core.route_decision import make_decision
        make_decision(mcp_route, "tier1", "explicit_mcp_syntax", target=mcp_route, evidence_required="tool_verified", handled_early=True)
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
        import os as _os
        from core.route_decision import make_decision
        from core.turn_telemetry import record_guard_event
        make_decision("coding_agent", "tier1", "looks_like_coding_task", target="coding_agent", evidence_required="tool_verified", handled_early=True)
        request.route = "coding_agent"
        baxx._trace_step(
            "coding",
            "baxx.py:Baxx._looks_like_coding_task -> _handle_coding_task",
            "Handed off to autonomous multi-worker coding agent",
            why="Prompt requested file creation/editing/bugfixing/testing in workspace",
        )
        rt = getattr(baxx, "runtime", None)
        swapped = False
        orig_model = getattr(rt, "_primary_model_path", None) if rt is not None else None
        if (
            rt is not None
            and _os.environ.get("BAXX_AUTO_CODER_SWAP", "1") != "0"
            and callable(getattr(rt, "find_coder_model", None))
            and callable(getattr(rt, "switch_model", None))
        ):
            coder_path = rt.find_coder_model()
            if coder_path is not None and str(getattr(rt, "model_path", "")) != str(coder_path):
                try:
                    swapped = bool(rt.switch_model(coder_path, alias="baxx-local-qwen2.5-7b"))
                    if swapped:
                        record_guard_event("coder_model_swap:on")
                except (OSError, RuntimeError, ValueError):
                    swapped = False
        try:
            baxx._handle_coding_task(user_input)
        finally:
            if swapped and orig_model is not None:
                try:
                    rt.switch_model(orig_model, alias="baxx-local-qwen2.5-7b")
                except (OSError, RuntimeError, ValueError):
                    pass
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
