"""1-Token Logit Router for Baxx: calibrated P(direct | search | clarify) in 1 forward pass.

Calls llama-server with `max_tokens=1, n_probs=6, temperature=0.0` so we get
a real probability distribution over single-token labels:
  D = answer directly (concepts, explanations, memory, lists, coding, chat)
  S = live web search (today's prices, news, latest versions, ratings, URLs)
  C = clarify (genuinely ambiguous)

Controlled by BAXX_LOGIT_ROUTER (default "1"; set "0" to bypass).
"""

from __future__ import annotations

import json
import logging
import math
import os
from typing import Any, Callable

logger = logging.getLogger(__name__)

_LABEL_MAP = {"D": "answer_direct", "S": "web_search", "C": "clarify"}


def logit_router_enabled() -> bool:
    return os.environ.get("BAXX_LOGIT_ROUTER", "1").strip().lower() not in ("0", "false", "off", "no")


def build_logit_prompt(user_input: str, context: str = "") -> str:
    ctx = f"Context:\n{context}\n\n" if context else ""
    return (
        "Classify this user message with ONE letter ONLY:\n"
        "D = answer directly (definitions, concepts, tutorials, lists, coding, memory, local files, follow-ups)\n"
        "S = live web search (today's prices, news, latest releases, movie ratings/reviews, URLs, credible sources)\n"
        "C = ask to clarify\n\n"
        f"{ctx}Message: {str(user_input or '').strip()[:280]}\n"
        "Label:"
    )


def parse_logit_probs(response_data: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized `{D, S, C}` probabilities from a llama-server completion JSON."""
    raw_tok = str(response_data.get("content") or "").strip().upper()[:1]
    logits: dict[str, float] = {"D": 0.0, "S": 0.0, "C": 0.0}
    comp_probs = response_data.get("completion_probabilities") or []
    found_probs = False
    if isinstance(comp_probs, list) and comp_probs:
        first = comp_probs[0] if isinstance(comp_probs[0], dict) else {}
        entries = first.get("probs") or first.get("top_logprobs") or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            tok = str(entry.get("tok_str") or entry.get("token") or "").strip().upper()[:1]
            if tok not in logits:
                continue
            if "prob" in entry:
                logits[tok] += max(0.0, float(entry["prob"]))
                found_probs = True
            elif "logprob" in entry:
                logits[tok] += math.exp(float(entry["logprob"]))
                found_probs = True
    if not found_probs:
        chosen = raw_tok if raw_tok in logits else "D"
        logits[chosen] = 1.0
    total = sum(logits.values()) or 1.0
    probs = {k: round(v / total, 4) for k, v in logits.items()}
    best = max(probs, key=lambda k: probs[k])
    return {
        "label": best,
        "action": _LABEL_MAP[best],
        "probs": probs,
        "p_search": probs["S"],
        "raw": raw_tok,
    }


def _call_single_token(llm: Any, prompt: str) -> dict[str, Any]:
    from urllib.request import Request, urlopen
    from core.config import LLM_COMPLETION_ENDPOINT

    payload = llm._build_completion_payload(prompt, max_tokens=1, temperature=0.0)
    payload["n_probs"] = 6
    req = Request(
        LLM_COMPLETION_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def classify_with_logits(
    baxx: Any,
    user_input: str,
    *,
    context: str = "",
    call_fn: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return calibrated 1-token routing probabilities, or None if unavailable."""
    if not logit_router_enabled():
        return None
    llm = getattr(baxx, "llm", None)
    if call_fn is None and (llm is None or not hasattr(llm, "_build_completion_payload")):
        return None
    prompt = build_logit_prompt(user_input, context=context)
    try:
        data = call_fn(prompt) if call_fn is not None else _call_single_token(llm, prompt)
        return parse_logit_probs(data)
    except Exception as exc:
        logger.debug("1-token logit router skipped: %s", exc)
        return None
