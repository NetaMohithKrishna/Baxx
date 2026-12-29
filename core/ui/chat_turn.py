"""Single-turn chat & SSE streaming orchestration for the Baxx Web UI."""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import re
import threading
import time
from typing import Any

from core.integration.security import redact_secrets

from .http_helpers import _extract_baxx_reply

logger = logging.getLogger(__name__)


def run_chat_turn(
    self: Any,
    app: Any,
    msg: str,
    approved_once: set[str],
    emit: Any = None,
    attached_docs: list[str] | None = None,
) -> dict[str, Any]:
    pending_approval: dict[str, Any] | None = None
    streamed_parts: list[str] = []
    buf = io.StringIO()
    t0 = time.perf_counter()

    def _emit(ev: str, data_obj: dict[str, Any]) -> None:
        if emit is not None:
            emit(ev, data_obj)

    if not app.acquire_chat_slot(emit=emit):
        raise RuntimeError(
            "Timed out waiting for active tool / free RAM. Please retry in a moment."
        )
    if True:
        prev_quiet = getattr(app.baxx, "quiet_telemetry", False)
        prev_web_ui = getattr(app.baxx, "_in_web_ui", False)
        prev_suppress_chat = getattr(app.baxx, "_suppress_chat_store", False)
        pol = app.pol
        prev_confirm = getattr(pol, "confirm_interactive", None) if pol else None
        rt = getattr(app.baxx, "runtime", None)
        prev_rt_start = getattr(rt, "start", None) if rt is not None else None
        llm_obj = getattr(app.baxx, "llm", None)
        prev_llm_gen = getattr(llm_obj, "generate", None) if llm_obj is not None else None
        mcp_obj = app.mcp
        prev_mcp_call = getattr(mcp_obj, "call_tool", None) if mcp_obj is not None else None
        prev_coding_fn = getattr(app.baxx, "_handle_coding_task", None)

        def _web_confirm(tool: str, capability: str | None = None, detail: str = "") -> bool:
            nonlocal pending_approval
            if tool in approved_once or (capability and capability in approved_once):
                return True
            if pending_approval is None:
                pending_approval = {
                    "tool": tool,
                    "capability": capability or "",
                    "detail": detail,
                }
                _emit("approval", pending_approval)
            return False

        def _rt_start_hook(*a: Any, **kw: Any) -> Any:
            _emit("status", {"phase": "runtime", "message": "Starting local AI engine…"})
            assert prev_rt_start is not None
            return prev_rt_start(*a, **kw)

        def _mcp_call_hook(server_name: str, tool_name: str, *a: Any, **kw: Any) -> Any:
            _emit("tool", {
                "server": server_name,
                "tool": tool_name,
                "state": "running",
                "message": f"Running mcp:{server_name}:{tool_name}…",
            })
            assert prev_mcp_call is not None
            out = prev_mcp_call(server_name, tool_name, *a, **kw)
            _emit("tool", {
                "server": server_name,
                "tool": tool_name,
                "state": "done" if getattr(out, "ok", False) else "error",
            })
            return out

        def _llm_gen_hook(prompt: str, *a: Any, **kw: Any) -> str:
            internal_json_markers = (
                "Available MCP tools:\n",
                "Break the user's request into a small JSON todo list",
                "OUTPUT SCHEMA",
                "Return ONLY valid JSON",
                "You are Baxx's local browser navigation planner.",
            )
            if emit is not None and any(m in prompt for m in internal_json_markers):
                if "Available MCP tools:\n" in prompt:
                    _emit("status", {"phase": "mcp_select", "message": "Selecting matching MCP tool…"})
                elif "You are Baxx's local browser navigation planner." in prompt:
                    _emit("status", {"phase": "browser_plan", "message": "Planning next browser action…"})
                assert prev_llm_gen is not None
                return prev_llm_gen(prompt, *a, **kw)
            gen_stream = getattr(llm_obj, "generate_stream", None)
            if emit is not None and callable(gen_stream):
                from core.persona import _ANY_EMOJI_RE
                allow_stream_emojis = bool(
                    getattr(getattr(app, "persona", None), "state", None)
                    and getattr(app.persona.state, "use_emojis", True)
                )
                _emit("status", {"phase": "streaming", "message": "Generating response…"})
                chunks: list[str] = []
                for piece in gen_stream(prompt, *a, **kw):
                    chunks.append(piece)
                    emit_piece = piece if allow_stream_emojis else _ANY_EMOJI_RE.sub("", piece)
                    if emit_piece:
                        streamed_parts.append(emit_piece)
                        _emit("delta", {"text": emit_piece})
                return "".join(chunks).strip()
            assert prev_llm_gen is not None
            return prev_llm_gen(prompt, *a, **kw)

        def _coding_hook(prompt_text: str, *a: Any, **kw: Any) -> Any:
            _emit("status", {"phase": "agent", "message": "Running autonomous coding agent (planning & editing)…"})
            assert prev_coding_fn is not None
            return prev_coding_fn(prompt_text, *a, **kw)

        turn_tel: dict[str, Any] = {}
        try:
            _emit("status", {"phase": "routing", "message": "Analyzing prompt & tools…"})
            app.baxx.quiet_telemetry = True
            app.baxx._in_web_ui = True
            app.baxx._suppress_chat_store = True
            app.baxx._approved_tools_once = set(approved_once)
            app.baxx._turn_attached_docs = [str(x).strip() for x in (attached_docs or []) if str(x).strip()]
            try:
                _ac_meta = app.chats.get_active_chat()
                app.baxx._web_chat_meta = {
                    "chat_id": str(_ac_meta.get("id") or ""),
                    "chat_title": str(_ac_meta.get("title") or "New Chat"),
                }
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
                app.baxx._web_chat_meta = None
            if pol is not None and prev_confirm is not None:
                pol.confirm_interactive = _web_confirm
            if emit is not None and prev_rt_start is not None:
                rt.start = _rt_start_hook
            if emit is not None and prev_mcp_call is not None:
                mcp_obj.call_tool = _mcp_call_hook
            if emit is not None and prev_llm_gen is not None:
                llm_obj.generate = _llm_gen_hook
            if emit is not None and prev_coding_fn is not None:
                app.baxx._handle_coding_task = _coding_hook

            from core.turn_telemetry import capture_turn_telemetry
            with capture_turn_telemetry() as turn_tel, contextlib.redirect_stdout(buf):
                app.baxx.handle(msg)
        finally:
            app.baxx.quiet_telemetry = prev_quiet
            app.baxx._in_web_ui = prev_web_ui
            app.baxx._suppress_chat_store = prev_suppress_chat
            app.baxx._approved_tools_once = None
            app.baxx._turn_attached_docs = None
            if pol is not None and prev_confirm is not None:
                pol.confirm_interactive = prev_confirm
            if rt is not None and prev_rt_start is not None:
                rt.start = prev_rt_start
            if mcp_obj is not None and prev_mcp_call is not None:
                mcp_obj.call_tool = prev_mcp_call
            if llm_obj is not None and prev_llm_gen is not None:
                llm_obj.generate = prev_llm_gen
            if prev_coding_fn is not None:
                app.baxx._handle_coding_task = prev_coding_fn
            app._chat_lock.release()

    raw_reply = _extract_baxx_reply(buf.getvalue())
    if not raw_reply and streamed_parts:
        raw_reply = "".join(streamed_parts).strip()
    active = app.accounts.get_active()
    last_trace = getattr(app.baxx, "_last_turn_trace", None)
    tel_summary = last_trace.get("telemetry") if isinstance(last_trace, dict) else None
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    meta_text = f"{int(round(duration_ms))} ms"
    saved_chat = None
    exported_attachments: list[dict[str, Any]] = []
    if pending_approval is None:
        try:
            exported_attachments = app.attachments.maybe_export_from_reply(
                raw_reply or "",
                user_prompt=msg,
            )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            exported_attachments = []
        try:
            saved_chat = app.chats.append_turn(
                msg,
                raw_reply or "(done)",
                meta_text=meta_text,
                attachments=exported_attachments,
                user_attachments=[str(x).strip() for x in (attached_docs or []) if str(x).strip()] or None,
            )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            saved_chat = None
    pop_browser_ap = getattr(app.baxx, "_pending_browser_approval", None)
    if pop_browser_ap is not None:
        app.baxx._pending_browser_approval = None
        if pending_approval is None and isinstance(pop_browser_ap, dict):
            pending_approval = pop_browser_ap
    saved_trace_id = None
    fin_turn = getattr(app.baxx, "_last_finished_trace", None)
    if isinstance(fin_turn, dict):
        try:
            target_chat = saved_chat or app.chats.get_active_chat()
            chat_id_key = str(target_chat.get("id") or fin_turn.get("chat_id") or "")
            fin_turn["chat_id"] = chat_id_key
            fin_turn["chat_title"] = str(target_chat.get("title") or fin_turn.get("chat_title") or "New Chat")
            if pending_approval is not None:
                fin_turn["approval_stage"] = "awaiting_approval"
            elif approved_once and chat_id_key in app._pending_approval_traces:
                fin_turn["parent_trace_id"] = app._pending_approval_traces.pop(chat_id_key)
                fin_turn["approval_stage"] = "approved_execution"
            if turn_tel and not fin_turn.get("telemetry_ext"):
                fin_turn["telemetry_ext"] = dict(turn_tel)
            saved_doc = app.trace_store.save_turn(fin_turn)
            saved_trace_id = saved_doc.get("trace_id")
            if pending_approval is not None and saved_trace_id and chat_id_key:
                app._pending_approval_traces[chat_id_key] = str(saved_trace_id)
            app.trace_bus.notify_saved(saved_trace_id)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            saved_trace_id = None
    pop_curiosity = getattr(app.baxx, "_pending_curiosity_popup", None)
    if pop_curiosity is not None:
        app.baxx._pending_curiosity_popup = None
    pop_captcha = getattr(app.baxx, "_pending_captcha_challenge", None)
    if pop_captcha is not None:
        app.baxx._pending_captcha_challenge = None
    pop_api_recovery = getattr(app.baxx, "_pending_api_recovery_popup", None)
    if pop_api_recovery is not None:
        app.baxx._pending_api_recovery_popup = None
    app.notify_change()
    return {
        "ok": True, "reply": raw_reply or "(done)", "continuation_pending": bool(getattr(app.baxx, "_pending_continuation", None)),
        "attachments": exported_attachments,
        "approval_needed": pending_approval,
        "curiosity_prompt": pop_curiosity,
        "captcha_challenge": pop_captcha,
        "api_recovery_prompt": pop_api_recovery,
        "active_account": app._serialize_account(active),
        "active_chat_id": saved_chat["id"] if saved_chat else app.chats.get_active_chat()["id"],
        "active_chat_title": saved_chat.get("title", "New Chat") if saved_chat else None,
        "chats_view": app.chats.list_view(),
        "telemetry": tel_summary,
        "telemetry_ext": dict(turn_tel) if turn_tel else None,
        "duration_ms": duration_ms,
        "trace_id": saved_trace_id,
    }
