"""Standard OpenAI/MCP-style JSON tool schemas and boring single-function executor.

Lets ONE capable model (local llama-server or any OpenAI-compatible cloud API)
choose tools directly using standard `tool_calls` instead of fragile custom regex glue.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from core.memory_api import active_structured_facts, apply_memory_ops, delete_memory

logger = logging.getLogger(__name__)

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


def build_tool_schemas(baxx: Any = None, *, include_core: bool = True) -> list[dict[str, Any]]:
    """Return core schemas plus auto-discovered OpenAI-valid schemas for active MCP tools."""
    schemas = list(STANDARD_TOOL_SCHEMAS) if include_core else []
    seen = {s["function"]["name"] for s in schemas}
    mgr = getattr(baxx, "mcp_manager", None) if baxx is not None else None
    tools_cache = getattr(mgr, "_tools_cache", None) if mgr is not None else None
    servers = getattr(mgr, "_servers", {}) if mgr is not None else {}
    if isinstance(tools_cache, dict):
        for sname, tool_list in sorted(tools_cache.items()):
            cfg = servers.get(sname) if isinstance(servers, dict) else None
            if cfg is not None and not getattr(cfg, "enabled", True):
                continue
            for t in tool_list or []:
                t_name = str(getattr(t, "name", "") or "").strip()
                srv = str(getattr(t, "server_name", sname) or sname).strip()
                if not t_name or not srv:
                    continue
                fn_name = f"mcp__{srv}__{t_name}".replace("-", "_").replace(":", "_")
                if fn_name in seen:
                    continue
                seen.add(fn_name)
                raw_schema = getattr(t, "input_schema", None)
                params = dict(raw_schema) if isinstance(raw_schema, dict) and raw_schema else {"type": "object", "properties": {}}
                params.setdefault("type", "object")
                params.setdefault("properties", {})
                schemas.append({
                    "type": "function",
                    "function": {
                        "name": fn_name,
                        "description": str(getattr(t, "description", "") or f"MCP tool {srv}:{t_name}"),
                        "parameters": params,
                    },
                })
    return schemas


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

    if tool.startswith("mcp__"):
        parts = tool.split("__", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            return f"error: invalid MCP tool name '{tool}'"
        srv, t_name = parts[1], parts[2]
        mgr = getattr(baxx, "mcp_manager", None)
        if mgr is None or not callable(getattr(mgr, "call_tool_result", None)):
            return "error: mcp_manager unavailable"
        gate = getattr(baxx, "tool_gate", None)
        res = mgr.call_tool_result(srv, t_name, args, tool_gate=gate)
        if getattr(res, "ok", False):
            return str(getattr(res, "data", "") or "ok")
        return f"error: {getattr(res, 'error', 'MCP call failed')}"

    return f"error: unknown tool '{tool}'"


def run_one_hop_tool_call(
    baxx: Any,
    user_input: str,
    *,
    chat_fn: Any = None,
    endpoint: str | None = None,
    timeout_s: float = 30.0,
    messages: list[dict[str, Any]] | None = None,
    summarize_result: bool = False,
) -> tuple[bool, str, str]:
    """Offer auto-discovered tool schemas to an OpenAI-compatible chat endpoint (1-hop or 2-hop).

    When `summarize_result=True`, feeds the tool output back as a standard `role: "tool"`
    message for a natural final answer (falling back to raw tool output if the 2nd hop fails).
    Returns `(handled, tool_name, result_text)`. Always fails open to `(False, "", "")`.
    """
    import os
    from urllib.request import Request, urlopen

    text = str(user_input or "").strip()
    if not text:
        return False, "", ""
    if chat_fn is None and os.environ.get("BAXX_NATIVE_TOOLS", "0") != "1":
        return False, "", ""

    def _post(body: dict[str, Any]) -> Any:
        if chat_fn is not None:
            return chat_fn(body)
        from core.config import LLM_SERVER_URL

        url = str(endpoint or f"{LLM_SERVER_URL}/v1/chat/completions")
        req = Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    convo = list(messages) if messages else [{"role": "user", "content": text}]
    tools = build_tool_schemas(baxx)
    payload = {
        "messages": convo,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0.0,
        "cache_prompt": True,
    }
    try:
        resp_data = _post(payload)
        choices = resp_data.get("choices") if isinstance(resp_data, dict) else None
        msg = (choices[0] or {}).get("message") if isinstance(choices, list) and choices else None
        parsed = parse_tool_call_response(msg)
        if parsed is None:
            return False, "", ""
        name, args = parsed
        out = execute_tool_call(baxx, name, args)
        if summarize_result:
            try:
                call_id = str(((msg or {}).get("tool_calls") or [{}])[0].get("id") or "call_1")
                followup = convo + [
                    msg,
                    {"role": "tool", "tool_call_id": call_id, "name": name, "content": out},
                ]
                resp2 = _post({"messages": followup, "temperature": 0.2})
                ch2 = resp2.get("choices") if isinstance(resp2, dict) else None
                msg2 = (ch2[0] or {}).get("message") if isinstance(ch2, list) and ch2 else None
                final_txt = str((msg2 or {}).get("content") or "").strip()
                if final_txt:
                    out = final_txt
            except Exception as exc:
                logger.debug("2-hop tool summary skipped; returning raw tool output: %s", exc)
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
    except Exception as exc:
        logger.debug("Native tool call loop failed open: %s", exc)
        return False, "", ""
