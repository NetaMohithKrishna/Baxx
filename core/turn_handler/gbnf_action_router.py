"""Tier 3 GBNF Main Open-Ended Action Router for Baxx.

Runs after Tier 0 (safety/SSRF) and Tier 1 (deterministic built-ins) to route
open-ended prompts with a single strict-JSON GBNF call on the already-loaded 7B:

    {"action":"web_search"|"answer_direct"|"clarify","query":"<standalone query>"}

Eliminates regex whack-a-mole, raw-prompt SearXNG collisions (like "now" -> NOW),
and fake/deferred search prose. Fails closed cleanly to normal LLM synthesis.
Controlled via BAXX_GBNF_MAIN_ROUTER (default "1"; set "0" to disable).
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Callable

from core.turn_telemetry import record_guard_event, record_route_decision

logger = logging.getLogger(__name__)

ACTION_GBNF = (
    'root ::= "{" "\\"action\\":" action-val "," "\\"query\\":" str-val "}"\n'
    'action-val ::= "\\"answer_direct\\"" | "\\"web_search\\"" | "\\"clarify\\""\n'
    'str-val ::= "\\"" [^"\\\\\\n\\r]{0,140} "\\""\n'
)

_SKIP_RE = re.compile(
    r"(?:\breturn\s+only\s+valid\s+json\b|\boutput\s+only\s+json\b|\bjson\s+only\b"
    r"|\b(?:recall|remembered?)\b|\bfrom\s+earlier\b|\bearlier\s+in\s+this\s+(?:chat|session)\b"
    r"|\b[\w./-]+\.(?:py|js|ts|md|txt|json|ya?ml|toml|csv|log|sh)\b"
    r"|\b(?:give|list|write)\s+me\s+\d+\s+\w+)",
    re.IGNORECASE,
)


def gbnf_main_router_enabled() -> bool:
    return os.environ.get("BAXX_GBNF_MAIN_ROUTER", "1").strip().lower() not in ("0", "false", "off", "no")


def _recent_context(baxx: Any, current: str) -> str:
    conv = getattr(baxx, "conversation", None)
    msgs = getattr(conv, "messages", None)
    if not isinstance(msgs, list):
        return ""
    cur_low = current.strip().lower()
    picked: list[str] = []
    for m in reversed(msgs):
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or m.get("who") or "").lower()
        txt = str(m.get("content") or m.get("text") or "").strip()
        if not txt or (role == "user" and txt.lower() == cur_low):
            continue
        if role == "user":
            picked.append(f"User: {txt[:120]}")
        if len(picked) >= 2:
            break
    return "\n".join(reversed(picked))


def _build_router_prompt(user_input: str, context: str) -> str:
    ctx_block = f"Recent user context:\n{context}\n\n" if context else ""
    return (
        "Choose answer_direct by DEFAULT for definitions/concepts ('What is a CVE?'), "
        "general explanations, tutorials, lists/tips, coding, follow-up clarifications, "
        "and conversation memory.\n"
        "Choose web_search ONLY when the message clearly requires LIVE, CURRENT, or "
        "EXTERNAL sources (today's stock prices, latest releases, movie ratings/reviews, "
        "explicit requests for credible sources or URLs).\n"
        "If action is web_search, write a clean standalone search query resolving pronouns "
        "from context.\n"
        "Output ONLY JSON matching {\"action\":\"...\",\"query\":\"...\"}.\n\n"
        f"{ctx_block}Message: {user_input.strip()[:280]}\nJSON:"
    )


def _call_gbnf_completion(llm: Any, prompt: str) -> str:
    from urllib.request import Request, urlopen
    from core.config import LLM_COMPLETION_ENDPOINT

    payload = llm._build_completion_payload(prompt, max_tokens=64, temperature=0.0, grammar=ACTION_GBNF)
    req = Request(
        LLM_COMPLETION_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data.get("content") or "").strip()


def decide_open_ended_action(
    baxx: Any,
    user_input: str,
    *,
    complete_fn: Callable[[str], str] | None = None,
) -> dict[str, str] | None:
    """Return `{'action': ..., 'query': ...}` from Tier 3 GBNF, or None to skip."""
    if not gbnf_main_router_enabled():
        return None
    q = str(user_input or "").strip()
    if len(q) <= 4 or _SKIP_RE.search(q):
        return None
    llm = getattr(baxx, "llm", None)
    if complete_fn is None and (llm is None or not hasattr(llm, "_build_completion_payload")):
        return None
    ctx = _recent_context(baxx, q)
    # Fast 1-token logit pre-gate (~20-50 ms): skip 20-token GBNF JSON generation when confident direct.
    if complete_fn is None:
        from core.turn_handler.logit_router import classify_with_logits

        logit_res = classify_with_logits(baxx, q, context=ctx)
        if logit_res is not None:
            record_guard_event(f"logit_router:{logit_res['label']}:{logit_res['p_search']:.2f}")
            if logit_res["p_search"] < 0.60:
                return {"action": logit_res["action"] if logit_res["label"] != "S" else "answer_direct", "query": q}
    prompt = _build_router_prompt(q, ctx)
    try:
        raw = complete_fn(prompt) if complete_fn is not None else _call_gbnf_completion(llm, prompt)
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            return None
        obj = json.loads(raw[start : end + 1])
        action = str(obj.get("action") or "").strip()
        if action not in ("web_search", "answer_direct", "clarify"):
            return None
        rewritten = str(obj.get("query") or "").strip() or q
        return {"action": action, "query": rewritten}
    except Exception as exc:
        logger.debug("GBNF main action router skipped: %s", exc)
        return None


def maybe_route_open_ended_with_gbnf(
    baxx: Any,
    user_input: str,
    *,
    complete_fn: Callable[[str], str] | None = None,
    max_sources: int = 5,
) -> tuple[bool, str, str]:
    """Handle deterministic structured KV ops/recalls first, then GBNF/logit open-ended routing.

    Returns `(handled, route_name, output_text)`.
    """
    # Fast structural memory path (<1 ms): only active in legacy router mode.
    # In default `gbnf_spine` mode, fast-paths are restricted to slash commands so regexes
    # never hijack natural-language questions (e.g. "what is ur name?").
    import os as _os_gar
    if complete_fn is None and _os_gar.environ.get("BAXX_ROUTER_MODE", "gbnf_spine").strip().lower() == "legacy":
        try:
            from core.memory_api import active_structured_facts, apply_memory_ops
            from core.memory_graph import parse_structured_kv_ops

            _kv_ops = parse_structured_kv_ops(user_input)
            if _kv_ops:
                apply_memory_ops(baxx, _kv_ops)
                record_route_decision("tier1", "structured_memory_op")
                parts = []
                for op in _kv_ops:
                    if op["op"] == "DELETE":
                        parts.append(f"forgot {op['entity']}.{op['field']}")
                    elif op["entity"] == "kv":
                        parts.append(f"{op['field']}={op['value']}")
                    else:
                        parts.append(f"{op['entity']}.{op['field']}={op['value']}")
                return True, "memory_write", "Saved: " + ", ".join(parts) + "."
            # Check if the user is asking about any known structured key/entity.
            _q_low = str(user_input or "").lower()
            _is_q = "?" in _q_low or bool(re.search(r"^\s*(?:what|which|read\s+back|tell\s+me|show|list)\b", _q_low))
            if _is_q:
                _all_facts = active_structured_facts(baxx)
                _matched = [
                    f for f in _all_facts
                    if (f["field"] and len(f["field"]) >= 3 and re.search(rf"\b{re.escape(f['field'])}\b", _q_low))
                    or (f["entity"] not in ("kv", "identity") and len(f["entity"]) >= 3 and re.search(rf"\b{re.escape(f['entity'])}\b", _q_low))
                ]
                if _matched:
                    record_route_decision("tier1", "structured_memory_recall")
                    if len(_matched) == 1:
                        f0 = _matched[0]
                        prefix = f"{f0['entity']}.{f0['field']}" if f0["entity"] not in ("kv", "identity") else f0["field"]
                        return True, "memory_recall", f"{prefix} is {f0['value']}."
                    lines = [
                        f"- {f['entity'] + '.' if f['entity'] not in ('kv', 'identity') else ''}{f['field']}: {f['value']}"
                        for f in _matched
                    ]
                    return True, "memory_recall", "Here's what I have saved:\n" + "\n".join(lines)
        except Exception as exc:
            logger.debug("Structured memory fast-path skipped: %s", exc)

    decision = decide_open_ended_action(baxx, user_input, complete_fn=complete_fn)
    if not decision:
        return False, "", ""
    action = decision["action"]
    if action != "web_search":
        record_route_decision("tier3_gbnf", f"gbnf_{action}")
        return False, "", ""

    query = decision["query"]
    get_rm = getattr(baxx, "_get_research_manager", None)
    if not callable(get_rm):
        return False, "", ""
    try:
        rm = get_rm()
        if rm is None:
            return False, "", ""
        record_route_decision("tier3_gbnf", "gbnf_web_search")
        record_guard_event("gbnf_routed:web_search")
        res = rm.research(query, max_sources=max_sources)
        if res is None:
            return False, "", ""
        if isinstance(res, dict):
            text = res.get("answer") or res.get("text") or ""
        else:
            text = getattr(res, "answer", None) or getattr(res, "text", None) or str(res)
        clean = str(text or "").strip()
        if not clean:
            return False, "", ""
        return True, "research", clean
    except PermissionError as exc:
        record_route_decision("tier3_gbnf", "gbnf_web_search_denied")
        record_guard_event("gbnf_gate_denied")
        return True, "safety_guard", f"Web search blocked by ToolGate: {exc}"
    except Exception as exc:
        logger.debug("GBNF web_search execution skipped: %s", exc)
        return False, "", ""
