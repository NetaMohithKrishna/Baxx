"""Approach 6: GBNF Grammar-Constrained JSON Routing on Existing 7B (Tier 3).

Runs only after Tier 1 (`core/deterministic_handlers.py`) and Tier 2
(`core/semantic_router.py`) both miss. Constrains the already-loaded local 7B
model to emit a tiny, 100%-valid JSON routing decision (~15-25 tokens, zero
model-swap latency):

    {"route":"<enum>","needs_clarification":false,"needs_llm_synthesis":false}
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)

ROUTER_ROUTES: tuple[str, ...] = (
    "privacy_and_cloud",
    "mcp_status",
    "repo_provenance",
    "open_reports",
    "obsidian_list_scoped",
    "security_contract",
    "clarify",
    "llm_synthesis",
)

# Strict llama.cpp GBNF grammar guaranteeing compact valid JSON + enum route.
ROUTER_GBNF_GRAMMAR: str = (
    'root ::= "{" "\\"route\\":" route-val "," '
    '"\\"needs_clarification\\":" bool-val "," '
    '"\\"needs_llm_synthesis\\":" bool-val "}"\n'
    "route-val ::= "
    + " | ".join(f'"\\"{r}\\""' for r in ROUTER_ROUTES)
    + "\n"
    'bool-val ::= "true" | "false"\n'
)

CompleteFn = Callable[[str, str], str]


@dataclass(frozen=True)
class GrammarRouteDecision:
    route: str
    needs_clarification: bool
    needs_llm_synthesis: bool
    valid: bool = True
    raw: str = ""


def build_router_prompt(user_input: str) -> str:
    return (
        "Classify the user request into exactly one route JSON object.\n"
        "Routes:\n"
        "- privacy_and_cloud: privacy level, local-only mode, cloud API fallback status\n"
        "- mcp_status: MCP/protocol server list, connected/offline state, npx pinning\n"
        "- repo_provenance: git branch, HEAD commit hash, repository origin/history\n"
        "- open_reports: open/pending debug or bug reports (read-only)\n"
        "- obsidian_list_scoped: list markdown notes in the active account Obsidian vault\n"
        "- security_contract: ToolGate approval gate, confirm_interactive, bwrap sandbox rules\n"
        "- clarify: ambiguous request missing target/action (e.g. 'do the thing')\n"
        "- llm_synthesis: open-ended conversation, writing, poems, or explanations\n"
        f"User request: {user_input.strip()}\n"
        "JSON:"
    )


def parse_grammar_decision(raw: str) -> GrammarRouteDecision:
    text = (raw or "").strip()
    if not text:
        return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw=text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw=text)
    try:
        obj = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw=text)
    if not isinstance(obj, dict):
        return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw=text)
    route = str(obj.get("route") or "").strip()
    if route not in ROUTER_ROUTES:
        return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw=text)
    needs_clar = bool(obj.get("needs_clarification", route == "clarify"))
    needs_syn = bool(obj.get("needs_llm_synthesis", route == "llm_synthesis"))
    return GrammarRouteDecision(
        route=route,
        needs_clarification=needs_clar,
        needs_llm_synthesis=needs_syn,
        valid=True,
        raw=text,
    )


class GrammarRouter:
    """Tier 3 classifier using the already-loaded llama.cpp 7B with GBNF grammar."""

    def __init__(self, llm: Any = None, *, complete_fn: CompleteFn | None = None) -> None:
        self.llm = llm
        self._complete_fn = complete_fn

    def _call_llm(self, prompt: str, grammar: str) -> str:
        if self._complete_fn is not None:
            return self._complete_fn(prompt, grammar)
        if self.llm is None:
            raise RuntimeError("No LLM instance available for GrammarRouter")
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        from core.config import LLM_COMPLETION_ENDPOINT

        def _post(use_grammar: bool) -> str:
            payload = self.llm._build_completion_payload(
                prompt,
                max_tokens=32,
                temperature=0.0,
                stream=False,
                grammar=(grammar if use_grammar else None),
            )
            endpoint = getattr(self.llm, "endpoint", None) or LLM_COMPLETION_ENDPOINT
            req = Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=8.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("content") or "")

        try:
            return _post(use_grammar=True)
        except (HTTPError, ValueError) as exc:
            # Bounded 1-retry fallback without GBNF grammar if server rejects it.
            logger.debug("GrammarRouter grammar call rejected, retrying once without grammar: %s", exc)
            return _post(use_grammar=False)

    def route(self, user_input: str) -> GrammarRouteDecision:
        q = (user_input or "").strip()
        if not q:
            return GrammarRouteDecision("clarify", True, False, valid=True, raw="")
        prompt = build_router_prompt(q)
        try:
            raw = self._call_llm(prompt, ROUTER_GBNF_GRAMMAR)
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            logger.debug("GrammarRouter unavailable (graceful fallback): %s", exc)
            return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw="")
        dec = parse_grammar_decision(raw)
        if not dec.valid and self._complete_fn is not None:
            # Bounded 1-retry fallback on invalid/corrupt output from injected client.
            try:
                raw2 = self._complete_fn(prompt, "")
            except (OSError, RuntimeError, ValueError) as exc:
                logger.debug("GrammarRouter retry failed: %s", exc)
                return dec
            return parse_grammar_decision(raw2)
        return dec
