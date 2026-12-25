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

from core.handler_registry import ESCAPE_HATCH_ROUTES, HandlerSpec, get_registry

logger = logging.getLogger(__name__)

MAX_GRAMMAR_ROUTES = 15
PRUNED_TOP_K = 8

_ESCAPE_DESCRIPTIONS: dict[str, str] = {
    "clarify": "ambiguous request missing target/action (e.g. 'do the thing')",
    "llm_synthesis": "open-ended conversation, writing, poems, or explanations",
}


def build_gbnf_grammar(routes: tuple[str, ...] | list[str]) -> str:
    """Build a strict llama.cpp GBNF grammar for the given route enum."""
    ordered: list[str] = []
    for r in (*routes, *ESCAPE_HATCH_ROUTES):
        if r not in ordered:
            ordered.append(r)
    return (
        'root ::= "{" "\\"route\\":" route-val "," '
        '"\\"needs_clarification\\":" bool-val "," '
        '"\\"needs_llm_synthesis\\":" bool-val "}"\n'
        "route-val ::= "
        + " | ".join(f'"\\"{r}\\""' for r in ordered)
        + "\n"
        'bool-val ::= "true" | "false"\n'
    )


def select_grammar_specs(
    user_input: str = "",
    *,
    registry: Any = None,
    max_routes: int = MAX_GRAMMAR_ROUTES,
    top_k: int = PRUNED_TOP_K,
    candidate_names: list[str] | tuple[str, ...] | None = None,
) -> tuple[HandlerSpec, ...]:
    """Select specs for Tier 3 GBNF, pruning to top-K only when > max_routes."""
    reg = registry or get_registry()
    specs = reg.grammar_specs()
    if len(specs) <= max_routes:
        return specs

    by_name = {s.name: s for s in specs}
    chosen: list[HandlerSpec] = []
    names = list(candidate_names) if candidate_names is not None else []
    if not names and user_input:
        from core.semantic_router import get_semantic_router

        ranked = get_semantic_router().rank_categories(user_input, top_k=top_k)
        names = [cat for cat, _ in ranked]
    for name in names:
        sp = by_name.get(name)
        if sp is not None and sp not in chosen:
            chosen.append(sp)
        if len(chosen) >= top_k:
            break
    # Deterministic prefix fallback if embeddings are unavailable.
    if not chosen:
        chosen = list(specs[:top_k])
    return tuple(chosen)


def get_router_routes(registry: Any = None) -> tuple[str, ...]:
    reg = registry or get_registry()
    names = [s.name for s in reg.grammar_specs()]
    for esc in ESCAPE_HATCH_ROUTES:
        if esc not in names:
            names.append(esc)
    return tuple(names)


# Module-level snapshots kept for backwards compatibility with existing callers/tests.
ROUTER_ROUTES: tuple[str, ...] = get_router_routes()
ROUTER_GBNF_GRAMMAR: str = build_gbnf_grammar(ROUTER_ROUTES)

CompleteFn = Callable[[str, str], str]


@dataclass(frozen=True)
class GrammarRouteDecision:
    route: str
    needs_clarification: bool
    needs_llm_synthesis: bool
    valid: bool = True
    raw: str = ""


def build_router_prompt(
    user_input: str,
    *,
    specs: tuple[HandlerSpec, ...] | list[HandlerSpec] | None = None,
    registry: Any = None,
) -> str:
    active_specs = (
        tuple(specs)
        if specs is not None
        else (registry or get_registry()).grammar_specs()
    )
    lines = [
        "Classify the user request into exactly one route JSON object.",
        "Routes:",
    ]
    for sp in active_specs:
        desc = sp.description or sp.name.replace("_", " ")
        lines.append(f"- {sp.name}: {desc}")
    for esc in ESCAPE_HATCH_ROUTES:
        lines.append(f"- {esc}: {_ESCAPE_DESCRIPTIONS[esc]}")
    lines.append(f"User request: {user_input.strip()}")
    lines.append("JSON:")
    return "\n".join(lines)


def parse_grammar_decision(
    raw: str,
    *,
    allowed_routes: tuple[str, ...] | list[str] | None = None,
) -> GrammarRouteDecision:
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
    valid_routes = tuple(allowed_routes) if allowed_routes is not None else get_router_routes()
    if route not in valid_routes:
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

    def __init__(
        self,
        llm: Any = None,
        *,
        complete_fn: CompleteFn | None = None,
        registry: Any = None,
    ) -> None:
        self.llm = llm
        self._complete_fn = complete_fn
        self._registry = registry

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
        specs = select_grammar_specs(q, registry=self._registry)
        allowed = tuple([*(s.name for s in specs), *ESCAPE_HATCH_ROUTES])
        prompt = build_router_prompt(q, specs=specs)
        grammar = build_gbnf_grammar([s.name for s in specs])
        try:
            raw = self._call_llm(prompt, grammar)
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            logger.debug("GrammarRouter unavailable (graceful fallback): %s", exc)
            return GrammarRouteDecision("llm_synthesis", False, True, valid=False, raw="")
        dec = parse_grammar_decision(raw, allowed_routes=allowed)
        if not dec.valid and self._complete_fn is not None:
            # Bounded 1-retry fallback on invalid/corrupt output from injected client.
            try:
                raw2 = self._complete_fn(prompt, "")
            except (OSError, RuntimeError, ValueError) as exc:
                logger.debug("GrammarRouter retry failed: %s", exc)
                return dec
            return parse_grammar_decision(raw2, allowed_routes=allowed)
        return dec
