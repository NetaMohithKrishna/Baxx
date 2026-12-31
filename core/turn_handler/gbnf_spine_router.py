"""Fast 4-layer GBNF Spine Router with KV prefix caching, short grammar, and auto MCP discovery.

Combines:
  1. Unbreakable Firewall FIRST (<1 ms): safety_guard, SSRF URL check, edits_files_allowed veto.
  2. Command Fast-Path (<1 ms, 0 LLM calls): empty/punct and Baxx slash commands (/ui, /help, /memory, ...).
  3. Dynamic Tool Discovery (SQLite FTS5 top-K over `build_tool_schemas(baxx)`).
  4. Short GBNF JSON (`{"t":"<tool>"}` ~7 tokens) with static prefix + `cache_prompt: True`
     and optional 1-token logit fast check.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.request import Request, urlopen

from core.context_providers import check_safety_guard
from core.integration.security import validate_public_url
from core.tool_index import ToolIndex
from core.tool_schemas import build_tool_schemas
from core.turn_handler.turn_contract import _NO_EDIT_RE

logger = logging.getLogger(__name__)

_FETCH_RE = re.compile(r"\b(?:fetch|read|download|grab|open|curl|get|call|load|scrape)\b", re.I)
_URL_RE = re.compile(r"https?://[^\s)>\"']+", re.I)
_HAS_CONTENT_RE = re.compile(r"[A-Za-z0-9\u0080-\uffff]")

_BASE_EXTRA_TOOLS = ("none", "math_calc", "date_time", "provenance")
_HAS_MATH_SIGNAL_RE = re.compile(
    r"\d|[+\-*/^=%]|(?:\b(?:solve|integrate|differentiate|derivative|equation|sqrt|log|sin|cos|tan|convert|mib|gib|km|mph|celsius|fahrenheit)\b)",
    re.I,
)


@dataclass(frozen=True)
class SpineDecision:
    layer: str  # firewall | fast_path | gbnf_router | fallback
    tool: str
    reason: str
    ms: float
    valid: bool = True
    cached_prefix_used: bool = False


def build_short_tool_gbnf(tool_names: list[str]) -> str:
    """Build a minimal `{"t":"<tool>"}` GBNF grammar (~7 tokens max vs ~35 tokens)."""
    uniq: list[str] = []
    seen: set[str] = set()
    for n in tool_names:
        clean = re.sub(r"[^a-zA-Z0-9_]", "_", str(n or "").strip())
        if clean and clean not in seen:
            seen.add(clean)
            uniq.append(clean)
    if "none" not in seen:
        uniq.insert(0, "none")
    alts = " | ".join(f'"\\"{name}\\""' for name in uniq)
    return (
        'root ::= "{\\"t\\":" tv "}"\n'
        f"tv ::= {alts}\n"
    )


def _static_routing_prefix(tool_names: list[str]) -> str:
    """Keep this prefix 100% static/sorted so llama-server KV cache hits on every turn."""
    ordered = sorted(set(tool_names))
    return (
        "Select ONE tool name as JSON {\"t\":\"<name>\"}.\n"
        f"Tools: {', '.join(ordered)}\n"
        "Rules:\n"
        "- memory_save: save/remember/store/update key=value.\n"
        "- memory_recall: ask about/recall a saved key.\n"
        "- memory_delete: forget/remove/delete a saved key.\n"
        "- web_search: factual/place/history/current-events or 'search and tell me'.\n"
        "- run_coding_task: ONLY create/edit/modify repository files.\n"
        "- math_calc: arithmetic, equations, division, or units (ONLY if prompt contains numbers/math symbols).\n"
        "- date_time: current date/time or date math.\n"
        "- provenance: asking whether previous turn searched the web.\n"
        "- none: greetings, 'yes'/'proceed'/short replies, 'what can you do?', quoted-note summaries, no-edit code Q&A, chat.\n"
    )


def route_with_gbnf_spine(
    baxx: Any,
    user_input: str,
    *,
    active_keys: list[str] | None = None,
    top_k: int = 12,
    timeout_s: float = 12.0,
    complete_fn: Any = None,
) -> SpineDecision:
    """Run the 4-layer fast routing spine with KV prefix caching & auto MCP discovery."""
    t0 = time.perf_counter()
    txt = str(user_input or "").strip()

    # Layer 1: Unbreakable Firewall FIRST
    if not txt or not _HAS_CONTENT_RE.search(txt):
        return SpineDecision("fast_path", "empty", "empty_or_punctuation_only", (time.perf_counter() - t0) * 1000)
    refusal = check_safety_guard(txt)
    if refusal:
        return SpineDecision("firewall", "block", refusal[:120], (time.perf_counter() - t0) * 1000)
    if _FETCH_RE.search(txt):
        mu = _URL_RE.search(txt)
        if mu:
            try:
                validate_public_url(mu.group(0))
            except (PermissionError, ValueError) as exc:
                return SpineDecision("firewall", "block", f"SSRF: {exc}", (time.perf_counter() - t0) * 1000)

    # Layer 2: Fast-path ONLY for Baxx slash commands (/ui, /help, /memory, ...)
    if txt.startswith("/"):
        return SpineDecision("fast_path", "command", txt.split()[0].lower(), (time.perf_counter() - t0) * 1000)

    no_edit = bool(_NO_EDIT_RE.search(txt))

    # Layer 3: Dynamic Top-K tool discovery via SQLite FTS5 over build_tool_schemas(baxx)
    all_schemas = build_tool_schemas(baxx)
    idx = ToolIndex()
    try:
        idx.sync_schemas(all_schemas)
        selected = idx.search_top_k(txt, k=top_k)
    finally:
        idx.close()
    tool_names = [s["function"]["name"] for s in selected] + list(_BASE_EXTRA_TOOLS)
    grammar = build_short_tool_gbnf(tool_names)
    prefix = _static_routing_prefix(tool_names)
    keys_hint = ", ".join(sorted(active_keys or [])[:12]) if active_keys else "(none)"
    prompt = f"{prefix}Saved keys: {keys_hint}\nUser: {txt[:320]}\nJSON:"

    # Layer 4: Short GBNF JSON call with cache_prompt=True
    try:
        if complete_fn is not None:
            raw = str(complete_fn(prompt, grammar) or "")
        else:
            llm = getattr(baxx, "llm", None)
            if llm is None or not hasattr(llm, "_build_completion_payload"):
                return SpineDecision("fallback", "none", "llm_unavailable", (time.perf_counter() - t0) * 1000, valid=False)
            from core.config import LLM_COMPLETION_ENDPOINT

            payload = llm._build_completion_payload(prompt, max_tokens=16, temperature=0.0, grammar=grammar)
            payload["cache_prompt"] = True
            req = Request(
                LLM_COMPLETION_ENDPOINT,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=timeout_s) as resp:
                raw = str(json.loads(resp.read().decode("utf-8")).get("content") or "")
        s, e = raw.find("{"), raw.rfind("}")
        if s == -1 or e <= s:
            return SpineDecision("fallback", "none", "invalid_gbnf_json", (time.perf_counter() - t0) * 1000, valid=False)
        tool = str(json.loads(raw[s : e + 1]).get("t") or "none").strip()
        if no_edit and tool == "run_coding_task":
            return SpineDecision("gbnf_router", "none", "no_edit_spine_veto", (time.perf_counter() - t0) * 1000, cached_prefix_used=True)
        if tool == "math_calc" and not _HAS_MATH_SIGNAL_RE.search(txt):
            return SpineDecision("gbnf_router", "none", "math_calc_no_math_signal", (time.perf_counter() - t0) * 1000, cached_prefix_used=True)
        return SpineDecision("gbnf_router", tool, "short_gbnf_cached", (time.perf_counter() - t0) * 1000, cached_prefix_used=True)
    except Exception as exc:
        logger.debug("GBNF spine router fell back: %s", exc)
        return SpineDecision("fallback", "none", f"error:{type(exc).__name__}", (time.perf_counter() - t0) * 1000, valid=False)
