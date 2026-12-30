from __future__ import annotations

import logging
from typing import Any

from core.output import emit
from core.telemetry import telemetry

logger = logging.getLogger(__name__)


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
                    "core/turn_handler/",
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
                _route_fin = str(fin_turn.get("route") or "")
                if _route_fin in ("llm", "comparison", "factual_question", "research", "coding_agent"):
                    try:
                        from core.compute.draft_ab_trial import record_draft_trial_turn
                        record_draft_trial_turn(
                            getattr(baxx, "runtime", None),
                            route=_route_fin,
                            latency_ms=float(fin_turn.get("duration_ms") or 0.0),
                            output_chars=len(str(fin_turn.get("output") or "")),
                        )
                    except Exception as exc:
                        logger.debug("Draft A/B trial hook skipped: %s", exc)
                if not getattr(baxx, "_in_web_ui", False) or getattr(baxx, "_enable_bg_mem", True):
                    try:
                        from core.memory_graph import enqueue_background_extract, store_for_baxx
                        enqueue_background_extract(
                            baxx,
                            _route_fin,
                            str(fin_turn.get("prompt") or fin_turn.get("prompt_preview") or ""),
                            str(fin_turn.get("output") or ""),
                            store=store_for_baxx(baxx),
                        )
                    except Exception as exc:
                        logger.debug("Background memory queue hook skipped: %s", exc)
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
