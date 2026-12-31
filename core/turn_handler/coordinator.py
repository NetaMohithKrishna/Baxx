from __future__ import annotations

import logging
import re
from typing import Any

from core.llm import LLMError
from core.output import capture_output, emit
from core.telemetry import telemetry
from tools.calculator import CalculatorError, calculate, format_result
from tools.date_time import get_date, get_time

from .browser_blocked import _handle_pending_blocked_task
from .pre_router import _handle_builtin_slash_command, _resolve_route_and_prechecks
from .search_llm import _handle_llm_route, _handle_search_intent
from .trace_hooks import _finalize_turn_trace, _init_turn_trace

logger = logging.getLogger(__name__)

_GREET_PAT = r"^\s*(hi+|hlo|helo|hello|hey+|hai)( baxx)?[!.?,]*\s*$"
_THANKS_PAT = r"^\s*(thanks|thank you|much appreciated|i appreciate( it)?)( baxx)?[!.?,]*\s*$"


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

        from core.memory_api import active_structured_facts
        import os as _os_rm
        from .turn_contract import build_turn_contract, record_turn_contract
        from .unified_router import TurnInput, finalize_unified_decision, plan_prompt_tasks, route_turn

        _fact_keys = tuple({
            str(f.get("field") or "")
            for f in active_structured_facts(baxx)
            if f.get("field")
        } | {
            str(f.get("entity") or "")
            for f in active_structured_facts(baxx)
            if f.get("entity") not in ("", "kv", "identity")
        })
        unified_in = TurnInput.from_raw(
            user_input,
            account_id=str(getattr(getattr(baxx, "account_paths", None), "account_id", "default") or "default"),
            previous_user=previous_user,
            previous_intent=previous_intent,
            active_fact_keys=_fact_keys,
        )
        _router_mode = _os_rm.environ.get("BAXX_ROUTER_MODE", "gbnf_spine").strip().lower()
        _task_plan = plan_prompt_tasks(unified_in)
        unified_decision = _task_plan[0][1] if len(_task_plan) == 1 else route_turn(unified_in)

        # Default KV-cached short GBNF spine router (`BAXX_ROUTER_MODE=gbnf_spine`).
        # Set `BAXX_ROUTER_MODE=legacy` for instant rollback to regex-only routing.
        # In `gbnf_spine` mode, ONLY security firewall (`block`), blank input (`empty`),
        # and Baxx slash commands (`command`: /ui, /help, /memory, ...) take the fast-path;
        # all natural-language prompts go through GBNF so regexes never hijack them.
        if _router_mode == "gbnf_spine" and unified_decision.action not in ("block", "empty", "command"):
            unified_decision = type(unified_decision)(
                turn_id=unified_decision.turn_id,
                action="llm",
                target="llm",
                args={},
                reason="gbnf_spine_only_commands_fast_path",
                source="unified_router",
            )

        if _router_mode == "gbnf_spine" and unified_decision.action == "llm":
            from .gbnf_spine_router import route_with_gbnf_spine
            from core.turn_telemetry import record_guard_event

            _sp = route_with_gbnf_spine(baxx, user_input, active_keys=list(_fact_keys))
            if isinstance(getattr(baxx, "_current_trace", None), dict):
                baxx._current_trace["gbnf_spine"] = {
                    "layer": _sp.layer,
                    "tool": _sp.tool,
                    "reason": _sp.reason,
                    "ms": round(_sp.ms, 2),
                    "valid": _sp.valid,
                    "cached_prefix_used": _sp.cached_prefix_used,
                }
            if _sp.valid and _sp.tool not in ("none", ""):
                record_guard_event(f"gbnf_spine:{_sp.tool}")
                _mapped = "coding_edit" if _sp.tool == "run_coding_task" else _sp.tool
                finalize_unified_decision(baxx, _mapped, source="gbnf_spine", reason=_sp.reason)
                unified_decision = type(unified_decision)(
                    turn_id=unified_decision.turn_id,
                    action=_mapped,
                    target=_sp.tool,
                    args=dict(unified_decision.args),
                    reason=_sp.reason,
                    source="gbnf_spine",
                )

        if isinstance(getattr(baxx, "_current_trace", None), dict):
            baxx._current_trace["unified_input"] = unified_in.to_dict()
            baxx._current_trace["unified_decision"] = unified_decision.to_dict()
            if len(_task_plan) > 1:
                baxx._current_trace["task_plan"] = [
                    {"turn_id": ti.turn_id, "text": ti.text, "action": dec.action}
                    for ti, dec in _task_plan
                ]

        pre_contract = build_turn_contract(user_input, route=unified_decision.action, intent=previous_intent or "")
        record_turn_contract(baxx, pre_contract)

        # Direct execution from unified_decision for pure fast-path actions (no duplicate pre_router checks).
        _ud_action = unified_decision.action
        if _ud_action == "block":
            from core.route_decision import make_decision
            from core.turn_telemetry import record_guard_event

            _guard_src = unified_decision.source or "safety_guard"
            make_decision("safety_guard", "tier0", unified_decision.reason or _guard_src, handled_early=True)
            record_guard_event("early_url_ssrf_blocked" if _guard_src == "ssrf_guard" else "safety_guard_blocked")
            request.route = "safety_guard"
            _refusal = str(unified_decision.args.get("refusal") or "Blocked by safety policy.")
            emit(f"Baxx: {_refusal}")
            baxx._record_turn(user_input, _refusal)
            return
        if _ud_action == "empty":
            from core.route_decision import make_decision

            make_decision("empty_prompt", "tier0", "empty_or_punctuation_only", handled_early=True)
            request.route = "empty_prompt"
            _msg_empty = "Your prompt appears to be empty or punctuation-only. Please enter a question or command."
            emit(f"Baxx: {_msg_empty}")
            baxx._record_turn(user_input, _msg_empty)
            return
        if _ud_action == "greeting":
            request.route = "greeting"
            _res_g = "Hello! How can I help?"
            emit(f"Baxx: {_res_g}")
            baxx._record_turn(user_input, _res_g)
            return
        if _ud_action == "thanks":
            request.route = "thanks"
            _res_t = "You're welcome!"
            emit(f"Baxx: {_res_t}")
            baxx._record_turn(user_input, _res_t)
            return
        if _ud_action in ("memory_write", "memory_delete"):
            from core.memory_api import apply_memory_ops, delete_memory
            from core.turn_telemetry import record_route_decision

            _ops = list(unified_decision.args.get("ops") or [])
            if _ud_action == "memory_delete" and _ops:
                _fld = str(_ops[0].get("field") or "")
                _ent = str(_ops[0].get("entity") or "")
                _q = f"{_ent}.{_fld}" if (_ent and _ent != "kv") else _fld
                _ok = delete_memory(baxx, _q)
                _reply = "Forgotten." if _ok else "No matching memory found."
                record_route_decision("tier1", "unified_memory_delete")
                request.route = "memory_delete"
                emit(f"Baxx: {_reply}")
                baxx._record_turn(user_input, _reply)
                return
            if _ud_action == "memory_write" and _ops:
                apply_memory_ops(baxx, _ops)
                _parts = [
                    (
                        f"forgot {o['field']}" if o.get("op") == "DELETE"
                        else (f"{o['field']}={o['value']}" if o.get("entity") == "kv" else f"{o['entity']}.{o['field']}={o['value']}")
                    )
                    for o in _ops
                ]
                _reply = "Saved: " + ", ".join(_parts) + "."
                record_route_decision("tier1", "unified_memory_write")
                if not unified_decision.args.get("compound"):
                    request.route = "memory_write"
                    emit(f"Baxx: {_reply}")
                    baxx._record_turn(user_input, _reply)
                    return
                # Compound prompt (e.g. "Save: ... Convert 512 MiB to bytes."): save facts now,
                # emit confirmation, and continue so the trailing task executes too.
                emit(f"Baxx: {_reply}")
        if _ud_action == "memory_recall":
            from core.memory_api import active_structured_facts
            from core.turn_telemetry import record_route_decision

            _keys = {str(k).lower() for k in (unified_decision.args.get("keys") or [])}
            _facts = [
                f for f in active_structured_facts(baxx)
                if str(f.get("field") or "").lower() in _keys or str(f.get("entity") or "").lower() in _keys
            ]
            if _facts:
                _lines = [
                    (f"{f['field']}: {f['value']}" if f.get("entity") in ("kv", "identity") else f"{f['entity']}.{f['field']}: {f['value']}")
                    for f in _facts
                ]
                _reply = ", ".join(_lines) + "."
                record_route_decision("tier1", "unified_memory_recall")
                request.route = "memory_recall"
                emit(f"Baxx: {_reply}")
                baxx._record_turn(user_input, _reply)
                return
        if unified_decision.source == "gbnf_spine":
            from core.memory_api import active_structured_facts, apply_memory_ops, delete_memory
            from core.turn_telemetry import record_route_decision

            if _ud_action == "provenance":
                _prov_fn = getattr(baxx, "_try_answer_provenance_followup", None)
                if callable(_prov_fn):
                    _p_ok, _p_out = _prov_fn(user_input)
                    if _p_ok:
                        record_route_decision("tier3_gbnf", "gbnf_spine:provenance")
                        request.route = "provenance"
                        emit(f"Baxx: {_p_out}")
                        baxx._record_turn(user_input, _p_out)
                        return
            elif _ud_action == "web_search":
                record_route_decision("tier3_gbnf", "gbnf_spine:web_search")
                _handle_search_intent(baxx, user_input, request)
                return
            elif _ud_action == "memory_save":
                _m_kv = re.search(r"([a-z][a-z0-9_]{1,40})\s*(?:=|\bis\s+now\b|\bis\b|\bto\b)\s*([A-Za-z0-9._:/+\-]+)", user_input, re.I)
                if _m_kv:
                    _k, _v = _m_kv.group(1).lower(), _m_kv.group(2).strip(".")
                    if _k not in ("it", "this", "that", "they", "my", "your", "the", "a", "an", "what", "which", "who"):
                        apply_memory_ops(baxx, [{"op": "UPDATE", "entity": "kv", "field": _k, "value": _v, "category": "project"}])
                        _reply = f"Saved: {_k}={_v}."
                        record_route_decision("tier3_gbnf", "gbnf_spine:memory_save")
                        request.route = "memory_write"
                        emit(f"Baxx: {_reply}")
                        baxx._record_turn(user_input, _reply)
                        return
            elif _ud_action == "memory_recall":
                _low = user_input.lower()
                _facts = [
                    f for f in active_structured_facts(baxx)
                    if f.get("field") and re.search(rf"\b{re.escape(str(f['field']).lower())}\b", _low)
                ]
                if not _facts:
                    _facts = active_structured_facts(baxx)[:5]
                if _facts:
                    _lines = []
                    for f in _facts:
                        if f.get("entity") == "identity" and f.get("field") in ("name", "user_name"):
                            _lines.append(f"Your name is {f['value']}")
                        elif f.get("entity") == "identity" and f.get("field") == "location":
                            _lines.append(f"You live in {f['value']}")
                        elif f.get("entity") in ("kv", "identity"):
                            _lines.append(f"{f['field']}: {f['value']}")
                        else:
                            _lines.append(f"{f['entity']}.{f['field']}: {f['value']}")
                    _reply = ", ".join(_lines) + "."
                else:
                    _reply = "I don't have any matching saved facts."
                record_route_decision("tier3_gbnf", "gbnf_spine:memory_recall")
                request.route = "memory_recall"
                emit(f"Baxx: {_reply}")
                baxx._record_turn(user_input, _reply)
                return
            elif _ud_action == "memory_delete":
                _del_key = ""
                for _k in _fact_keys:
                    if re.search(rf"\b{re.escape(_k.lower())}\b", user_input.lower()):
                        _del_key = _k
                        break
                if _del_key:
                    _ok = delete_memory(baxx, _del_key)
                    _reply = "Forgotten." if _ok else "No matching memory found."
                    record_route_decision("tier3_gbnf", "gbnf_spine:memory_delete")
                    request.route = "memory_delete"
                    emit(f"Baxx: {_reply}")
                    baxx._record_turn(user_input, _reply)
                    return

        decision = _resolve_route_and_prechecks(
            baxx, user_input, previous_user, previous_intent, request, is_report_cmd
        )
        route = decision.route
        intent = decision.intent
        finalize_unified_decision(baxx, route, source="pre_router" if decision.handled_early else "router")
        record_turn_contract(baxx, build_turn_contract(user_input, route=route, intent=intent))
        if decision.handled_early:
            return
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
            from core.route_decision import make_decision
            make_decision(
                str(route or "capability"),
                "tier1",
                f"capability_dispatch:{route or 'unknown'}",
                evidence_required="memory" if str(route or "").startswith("memory_") else "tool_verified",
            )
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

        if route in ("time", "date", "date_time"):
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
            from core.route_decision import make_decision

            make_decision("memory_recall", "tier2", "route:memory_recall", evidence_required="memory")
            result = recall_memory_entries(baxx, user_input)
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if route == "memory_write":
            from core.route_decision import make_decision
            make_decision("memory_write", "tier2", "route:memory_write", evidence_required="memory")
            result = baxx._remember(user_input)
            baxx._record_turn(user_input, result)
            return

        if route == "memory_delete":
            from core.route_decision import make_decision
            make_decision("memory_delete", "tier2", "route:memory_delete", evidence_required="memory")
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
            from core.route_decision import make_decision
            make_decision("calculation", "tier1", "route:calculator", evidence_required="tool_verified")
            try:
                result = format_result(calculate(data["expression"]))
            except CalculatorError as exc:
                result = f"Calculator error: {exc}"
            emit(f"Baxx: {result}")
            baxx._record_turn(user_input, result)
            return

        if intent == "search_request":
            from core.route_decision import make_decision
            make_decision("search_request", "tier2", "intent:search_request", evidence_required="live_api_or_web")
            _handle_search_intent(baxx, user_input, request)
            return

        if intent == "date_time" and route == "llm":
            lower = (user_input or "").lower()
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

        if route == "llm":
            from core.route_decision import make_decision
            make_decision("llm", "fallback", f"llm_fallback:{intent or 'unknown'}")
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
