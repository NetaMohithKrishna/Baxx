"""LLM generation, synthesis guard, and continuation helpers for Baxx."""

from __future__ import annotations

import logging
import os
import re

from core.config import MAX_TOKENS, MEMORY_ENABLED
from core.output import emit

logger = logging.getLogger(__name__)


_BULK_COUNT_RE = re.compile(
    r"\b(?:give|list|write|generate|show|provide)\s+(?:me\s+)?(?:at\s+least\s+)?(\d{2,4})\b",
    re.IGNORECASE,
)


def _extract_requested_total(user_input: str) -> int | None:
    """Extract requested list size (e.g. 50, 100) from a bulk-list prompt, if present."""
    m = _BULK_COUNT_RE.search(user_input or "")
    if not m:
        return None
    val = int(m.group(1))
    return val if val >= 10 else None


def _compute_paging_cursor(reply: str, requested_total: int | None) -> dict[str, int | None]:
    """Compute exact Python-owned paging cursor from emitted numbered items."""
    nums = [int(n) for n in re.findall(r"(?m)^\s*(\d+)[.)]\s+", reply or "")]
    if nums:
        items_shown = nums[-1]
        next_start = items_shown + 1
    else:
        items_shown = 0
        next_start = 1
    return {
        "items_shown": items_shown,
        "next_start_index": next_start,
        "requested_total": requested_total,
    }


def ask_llm(
    self,
    user_input,
    telemetry_request,
    intent=None,
):

    memory_context = ""

    if MEMORY_ENABLED:
        lowered = user_input.lower().strip()

        memory_markers = (
            "my ",
            "our ",
            "remember",
            "memory",
            "who am i",
            "what is my name",
            "what's my name",
            "whats my name",
            "my name",
            "about me",
            "where do i live",
            "my city",
            "my location",
            "prefer",
            "preference",
            "what did i tell you",
            "what do you remember",
            "what do you know about my",
            "my swarm robot",
            "my robot",
            "my project",
            "my setup",
            "my system",
            "how did you know",
            "how do you know",
            "how do u know",
            "how do u get",
            "details u have",
            "details you have",
        )

        needs_memory = any(
            marker in lowered
            for marker in memory_markers
        )

        if intent == "memory_recall" or needs_memory:
            memory_context = self.memory.build_context(
                user_input,
                limit=3,
                long_only=True,
            ).strip()

    prompt = self._build_llm_prompt(
        user_input,
        memory_context,
        intent=intent,
    )

    emit("Thinking...")

    # Runtime is lazy:
    # it starts only for a real LLM request.
    self.runtime.start()

    # Intent-scaled token budgets: keep everyday chat snappy while preserving
    # generous headroom for long/complex coding, analysis, and multi-step prompts.
    _intent = (intent or "").lower()
    _INTENT_MAX_TOKENS = {
        "coding": 2048,
        "explanation": 1024,
        "comparison": 1024,
    }
    _looks_long_task = bool(re.search(
        r"\b(?:full|complete|detailed|comprehensive|step[- ]by[- ]step|end[- ]to[- ]end|entire|all\s+\d+)\b",
        user_input or "",
        re.IGNORECASE,
    ))
    if _intent in _INTENT_MAX_TOKENS:
        _mt = _INTENT_MAX_TOKENS[_intent]
    elif _looks_long_task or len(user_input or "") > 320:
        _mt = 1536
    else:
        _mt = max(MAX_TOKENS, 512)

    _is_creative = (
        _intent in ("general_chat", "unknown", "feedback", "greeting", "")
        or bool(re.search(
            r"\b(poem|haiku|sonnet|limerick|story|rap|song|joke|riddle|brainstorm|invent|dialogue|monologue)\b",
            user_input,
            re.IGNORECASE,
        ))
    )
    _temp = 0.6 if _is_creative else None

    _gen_before = int(getattr(telemetry_request, "generated_tokens", 0) or 0)
    reply = self.llm.generate(
        prompt,
        telemetry_request=telemetry_request,
        max_tokens=_mt,
        temperature=_temp,
    )
    _gen_after = int(getattr(telemetry_request, "generated_tokens", 0) or 0)
    _gen_delta = _gen_after - _gen_before
    from core.prompt_builder import is_bulk_list_request as _is_bulk_list

    _hit_cap = _mt > 0 and _gen_delta >= _mt
    _bulk_paged = _is_bulk_list(user_input)
    if _hit_cap or _bulk_paged:
        _req_total = _extract_requested_total(user_input) if _bulk_paged else None
        _cursor = _compute_paging_cursor(reply, _req_total)
        self._pending_continuation = {
            "user_input": user_input,
            "reply": reply,
            "max_tokens": _mt,
            "temperature": _temp,
            "intent": _intent,
            **_cursor,
        }
        from core.cli_theme import render_continuation_cue
        from core.output import emit as _emit_cue
        _emit_cue(f"\n{render_continuation_cue('cap' if _hit_cap else 'batch')}")
    else:
        self._pending_continuation = None
    # Approach 7: fast post-generation grounding guard against hallucinated
    # side effects, contradicted privacy_level, and bogus MCP acronyms.
    from core.synthesis_guard import FactsBundle, enforce_synthesis_guard, strip_json_fences_if_strict

    reply = strip_json_fences_if_strict(user_input, reply)
    _trace = getattr(self, "_current_trace", None) or {}
    _exec_tools = tuple(str(t) for t in (_trace.get("mcp_calls") or []))
    _mcp_mgr = getattr(self, "mcp_manager", None)
    _mcp_connected = 0
    _mcp_total = 0
    if _mcp_mgr is not None and callable(getattr(_mcp_mgr, "list_servers", None)):
        _srvs = _mcp_mgr.list_servers()
        _mcp_total = len(_srvs)
        _mcp_connected = sum(1 for _s in _srvs if _mcp_mgr.is_connected(getattr(_s, "name", "")))
    _bundle = FactsBundle(
        source="runtime_state",
        source_kind="runtime_state",
        facts={
            "privacy_level": os.environ.get("BAXX_PRIVACY_LEVEL", "local_only"),
            "mcp_connected": _mcp_connected,
            "mcp_total": _mcp_total,
            "tool_gate_mode": str(getattr(getattr(self, "tool_gate", None), "mode", "enforce")),
            "fetched_urls_count": len(_trace.get("fetched_urls") or []),
        },
        tool_calls=_exec_tools,
    )
    reply, _guard_violations = enforce_synthesis_guard(reply, _bundle)
    if _guard_violations:
        self._trace_step(
            "synthesis_guard",
            "core/synthesis_guard.py:enforce_synthesis_guard",
            f"Replaced ungrounded LLM reply ({', '.join(_guard_violations)})",
            why="Post-generation check blocked hallucinated state/side effect",
            details={"violations": _guard_violations},
        )
    pm = getattr(self, "persona", None)
    if pm is not None:
        from core.persona import clean_reply_style
        prev_reply = ""
        try:
            for m in reversed(self.conversation.get_messages()):
                r = m.get("role") if isinstance(m, dict) else getattr(m, "role", "")
                if r == "assistant":
                    prev_reply = m.get("content", "") if isinstance(m, dict) else getattr(m, "content", "")
                    break
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            prev_reply = ""
        reply = clean_reply_style(
            reply,
            allow_emojis=bool(getattr(pm.state, "use_emojis", True)),
            previous_reply=prev_reply,
        )
    return reply

def continue_pending_response(self, telemetry_request=None) -> tuple[bool, str, bool]:
    """Resume the last token-capped response in-place without starting a new prompt turn.

    Returns `(handled, addition_text, paused_again)`.
    """
    state = getattr(self, "_pending_continuation", None)
    if not isinstance(state, dict):
        return False, "", False
    prev_reply = str(state.get("reply") or "")
    mt = int(state.get("max_tokens") or max(MAX_TOKENS, 512))
    temp = state.get("temperature")
    anchor = prev_reply[-300:]
    _req_total = state.get("requested_total")
    _next_idx = state.get("next_start_index")
    if isinstance(_next_idx, int) and _next_idx >= 1 and int(state.get("items_shown") or 0) > 0:
        _next_start = _next_idx
    else:
        _nums = re.findall(r"(?m)^\s*(\d+)[.)]\s+", prev_reply)
        _next_start = (int(_nums[-1]) + 1) if _nums else 0
    _is_bullet = bool(re.search(r"(?m)^\s*[-*]\s+", prev_reply))
    if _next_start >= 1:
        if isinstance(_req_total, int) and _next_start <= _req_total:
            _end = min(_req_total, _next_start + 19)
            _fmt_hint = (
                f"Continue numbering at {_next_start}. (do NOT restart at 1). "
                f"Output items {_next_start}-{_end} of {_req_total} total.\n"
            )
        else:
            _fmt_hint = f"Continue numbering at {_next_start}. (do NOT restart at 1).\n"
    elif _is_bullet:
        _fmt_hint = "Continue using only '- ' bullets.\n"
    else:
        _fmt_hint = ""
    cont_prompt = f"Continue cleanly from the exact end below. No greetings, no prose recap, do not echo these instructions.\n{_fmt_hint}---\n{anchor}\n---"
    self.runtime.start()
    gen_before = int(getattr(telemetry_request, "generated_tokens", 0) or 0)
    addition = self.llm.generate(
        cont_prompt,
        telemetry_request=telemetry_request,
        max_tokens=mt,
        temperature=temp,
    )
    gen_after = int(getattr(telemetry_request, "generated_tokens", 0) or 0)
    gen_delta = gen_after - gen_before
    addition = re.split(r"(?:\n|^)\s*(?:---|TAIL:|CONTINUATION:|Stay strictly in bullet-list|Continue using only '- ' bullets)", str(addition or ""), maxsplit=1)[0].strip()

    from core.continuation import stitch_without_overlap

    combined = stitch_without_overlap(prev_reply, addition or "")
    # Update the last assistant turn in place so history stays one unified response.
    conv = getattr(self, "conversation", None)
    if conv is not None and callable(getattr(conv, "replace_last_assistant", None)):
        conv.replace_last_assistant(combined)
    elif conv is not None and callable(getattr(conv, "get_messages", None)):
        msgs = conv.get_messages()
        if msgs:
            last_msg = msgs[-1]
            if isinstance(last_msg, dict) and last_msg.get("role") == "assistant":
                last_msg["content"] = combined
            elif getattr(last_msg, "role", None) == "assistant":
                last_msg.content = combined

    if isinstance(getattr(self, "_current_trace", None), dict):
        self._current_trace["output"] = combined

    _new_cursor = _compute_paging_cursor(combined, _req_total if isinstance(_req_total, int) else None)
    _more_remaining = bool(
        isinstance(_req_total, int)
        and int(_new_cursor["items_shown"] or 0) > int(state.get("items_shown") or 0)
        and int(_new_cursor["items_shown"] or 0) < _req_total
    )
    paused_again = bool((mt > 0 and gen_delta >= mt) or _more_remaining)
    if paused_again:
        self._pending_continuation = dict(state, reply=combined, **_new_cursor)
    else:
        self._pending_continuation = None
    return True, str(addition or ""), paused_again
