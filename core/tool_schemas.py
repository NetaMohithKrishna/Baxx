"""Standard OpenAI/MCP-style JSON tool schemas and boring single-function executor.

Lets ONE capable model (local llama-server or any OpenAI-compatible cloud API)
choose tools directly using standard `tool_calls` instead of fragile custom regex glue.
"""

from __future__ import annotations

import json
from typing import Any

from core.memory_api import active_structured_facts, apply_memory_ops, delete_memory

STANDARD_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "memory_save",
            "description": "Save or update a durable key-value fact for the current account.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Short key name, e.g. release_tag or backup_primary."},
                    "value": {"type": "string", "description": "Value to store."},
                    "entity": {"type": "string", "description": "Namespace/entity (default: 'kv')."},
                },
                "required": ["key", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_delete",
            "description": "Delete a saved memory key (or entity.key) for the current account.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Key name or entity.key to delete."},
                },
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_recall",
            "description": "Read active saved facts for the current account, optionally filtered by query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional substring/key filter."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the live web for current, factual, or verifiable information.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Standalone search query."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_coding_task",
            "description": "Create, edit, or test files in the workspace (ONLY when file modifications are requested).",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "Clear coding task to execute."},
                },
                "required": ["task"],
            },
        },
    },
]


def parse_tool_call_response(message: dict[str, Any] | None) -> tuple[str, dict[str, Any]] | None:
    """Extract `(tool_name, arguments_dict)` from a standard OpenAI chat `message` dict."""
    if not isinstance(message, dict):
        return None
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or not calls:
        return None
    fn = (calls[0] or {}).get("function") or {}
    name = str(fn.get("name") or "").strip()
    if not name:
        return None
    raw_args = fn.get("arguments")
    if isinstance(raw_args, dict):
        return name, raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            return (name, parsed) if isinstance(parsed, dict) else (name, {})
        except json.JSONDecodeError:
            return name, {}
    return name, {}


def execute_tool_call(baxx: Any, name: str, arguments: dict[str, Any] | None = None) -> str:
    """Execute one standard tool call directly against Baxx's real APIs (fail-closed)."""
    args = arguments if isinstance(arguments, dict) else {}
    tool = str(name or "").strip()

    if tool == "memory_save":
        key = str(args.get("key") or "").strip()
        val = str(args.get("value") or "").strip()
        entity = str(args.get("entity") or "kv").strip() or "kv"
        if not key or not val:
            return "error: memory_save requires 'key' and 'value'"
        apply_memory_ops(baxx, [{"op": "UPDATE", "entity": entity, "field": key, "value": val}])
        label = key if entity == "kv" else f"{entity}.{key}"
        return f"Saved: {label}={val}."

    if tool == "memory_delete":
        key = str(args.get("key") or "").strip()
        if not key:
            return "error: memory_delete requires 'key'"
        return "Forgotten." if delete_memory(baxx, key) else "No matching memory found."

    if tool == "memory_recall":
        q = str(args.get("query") or "").strip().lower()
        facts = active_structured_facts(baxx)
        if q:
            facts = [f for f in facts if q in f["field"].lower() or q in f["entity"].lower() or q in f["value"].lower()]
        if not facts:
            return "No matching saved facts."
        return "; ".join(
            (f"{f['field']}={f['value']}" if f["entity"] == "kv" else f"{f['entity']}.{f['field']}={f['value']}")
            for f in facts
        )

    if tool == "web_search":
        q = str(args.get("query") or "").strip()
        if not q:
            return "error: web_search requires 'query'"
        rm = baxx._get_research_manager() if hasattr(baxx, "_get_research_manager") else None
        if rm is None:
            return "error: web_search unavailable"
        ans = rm.research(q)
        return str(getattr(ans, "answer", ans) or "")

    if tool == "run_coding_task":
        task = str(args.get("task") or "").strip()
        if not task:
            return "error: run_coding_task requires 'task'"
        handler = getattr(baxx, "_handle_coding_task", None)
        if not callable(handler):
            return "error: coding_agent unavailable"
        return str(handler(task) or "done")

    return f"error: unknown tool '{tool}'"


def run_one_hop_tool_call(
    baxx: Any,
    user_input: str,
    *,
    chat_fn: Any = None,
    endpoint: str | None = None,
    timeout_s: float = 12.0,
) -> tuple[bool, str, str]:
    """Offer STANDARD_TOOL_SCHEMAS to an OpenAI-compatible chat endpoint for 1-hop tool execution.

    Returns `(handled, tool_name, result_text)`. Always fails open to `(False, "", "")`
    on plain-text answers, unsupported endpoints, or errors so normal chat never breaks.
    """
    import os
    from urllib.request import Request, urlopen

    text = str(user_input or "").strip()
    if not text:
        return False, "", ""
    if chat_fn is None and os.environ.get("BAXX_NATIVE_TOOLS", "0") != "1":
        return False, "", ""

    payload = {
        "messages": [{"role": "user", "content": text}],
        "tools": STANDARD_TOOL_SCHEMAS,
        "tool_choice": "auto",
        "temperature": 0.0,
    }
    try:
        if chat_fn is not None:
            resp_data = chat_fn(payload)
        else:
            from core.config import LLM_SERVER_URL

            url = str(endpoint or f"{LLM_SERVER_URL}/v1/chat/completions")
            req = Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=timeout_s) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
        choices = resp_data.get("choices") if isinstance(resp_data, dict) else None
        msg = (choices[0] or {}).get("message") if isinstance(choices, list) and choices else None
        parsed = parse_tool_call_response(msg)
        if parsed is None:
            return False, "", ""
        name, args = parsed
        out = execute_tool_call(baxx, name, args)
        trace = getattr(baxx, "_current_trace", None)
        if isinstance(trace, dict):
            calls = trace.setdefault("mcp_calls", [])
            if isinstance(calls, list):
                calls.append({"tool": f"native:{name}", "args": args})
        try:
            from core.turn_telemetry import record_guard_event

            record_guard_event(f"native_tool_call:{name}")
        except ImportError:
            pass
        return True, name, out
    except Exception:
        return False, "", ""
