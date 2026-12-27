"""Extracted turn orchestration and memory command helpers for Baxx.handle()."""

from __future__ import annotations

from core.telemetry import telemetry

from .browser_blocked import (
    _DROP_TASK_RE,
    _RETRY_TASK_RE,
    _handle_pending_blocked_task,
    _strip_leaked_prompt_directives,
    _try_comet_lite_route,
    _try_open_browser_route,
    build_blocked_search_prompt,
    drop_blocked_task,
)
from .coordinator import handle_turn, run_turn
from .memory_ops import (
    _execute_compound_memory_sequence,
    _format_active_memory_list,
    _wants_memory_list_after_write,
    extract_forget_query,
    extract_memory_payload,
    forget_entry,
    remember_entry,
)
from .pre_router import _CommandTee, _handle_builtin_slash_command, _resolve_route_and_prechecks
from .search_llm import _clean_plain_math_latex, _handle_llm_route, _handle_search_intent
from .trace_hooks import _build_trace_tool_audit_block, _finalize_turn_trace, _init_turn_trace

__all__ = [
    "_CommandTee",
    "_DROP_TASK_RE",
    "_RETRY_TASK_RE",
    "_build_trace_tool_audit_block",
    "_clean_plain_math_latex",
    "_execute_compound_memory_sequence",
    "_finalize_turn_trace",
    "_format_active_memory_list",
    "_handle_builtin_slash_command",
    "_handle_llm_route",
    "_handle_pending_blocked_task",
    "_handle_search_intent",
    "_init_turn_trace",
    "_resolve_route_and_prechecks",
    "_strip_leaked_prompt_directives",
    "_try_comet_lite_route",
    "_try_open_browser_route",
    "_wants_memory_list_after_write",
    "build_blocked_search_prompt",
    "drop_blocked_task",
    "extract_forget_query",
    "extract_memory_payload",
    "forget_entry",
    "handle_turn",
    "remember_entry",
    "run_turn",
    "telemetry",
]
