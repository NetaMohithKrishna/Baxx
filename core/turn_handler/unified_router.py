"""Unified, pure, concurrency-safe routing level for Baxx (`TurnInput → UnifiedRouteDecision → TurnOutput`).

Designed for both single-turn CLI/UI and future always-on multi-worker execution:
- Zero side effects during routing (no printing, no DB writes, no tool launches).
- Immutable per-turn dataclasses keyed by `turn_id` and `account_id` so parallel
  turns never overwrite each other's state or traces.
- Bounded `TurnPipeline` executor for running multiple turns concurrently.
"""

from __future__ import annotations

import re
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from core.agents.intake import looks_like_coding_task
from core.context_providers import check_safety_guard
from core.memory_graph import parse_structured_kv_ops
from core.turn_handler.turn_contract import _NO_EDIT_RE, _QUOTED_TASK_RE

_GREET_RE = re.compile(r"^\s*(?:hi+|hlo|helo|hello|hey+|hai)(?:\s+baxx)?[!.?,]*\s*$", re.I)
_THANKS_RE = re.compile(r"^\s*(?:thanks|thank you|much appreciated|i appreciate(?:\s+it)?)(?:\s+baxx)?[!.?,]*\s*$", re.I)
_RECALL_RE = re.compile(r"^\s*(?:what|which|read\s+back|recall|tell\s+me|show|list)\b|\?", re.I)
_TRAILING_TASK_RE = re.compile(r"(?<=[.!?])\s+(?:convert|calculate|compute|translate|search|find|summarize|explain|list|write|tell|what|how|why)\b", re.I)
_FETCH_VERB_RE = re.compile(r"\b(?:fetch|read|download|grab|open|curl|get|follow|request|call|load|scrape)\b", re.I)
_URL_RE = re.compile(r"https?://[^\s)>\"']+", re.I)
_HAS_CONTENT_RE = re.compile(r"[A-Za-z0-9\u0080-\uffff]")


@dataclass(frozen=True)
class TurnInput:
    """Unified immutable input envelope passed into the routing level."""

    text: str
    turn_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    account_id: str = "default"
    previous_user: str = ""
    previous_intent: str | None = None
    active_fact_keys: tuple[str, ...] = ()
    quoted_payload: bool = False
    edits_files_allowed: bool = True

    @classmethod
    def from_raw(
        cls,
        text: str,
        *,
        account_id: str = "default",
        previous_user: str = "",
        previous_intent: str | None = None,
        active_fact_keys: tuple[str, ...] = (),
        turn_id: str | None = None,
    ) -> "TurnInput":
        raw = str(text or "").strip()
        return cls(
            text=raw,
            turn_id=turn_id or uuid.uuid4().hex[:12],
            account_id=str(account_id or "default"),
            previous_user=str(previous_user or ""),
            previous_intent=previous_intent,
            active_fact_keys=tuple(active_fact_keys),
            quoted_payload=bool(_QUOTED_TASK_RE.search(raw)),
            edits_files_allowed=not bool(_NO_EDIT_RE.search(raw)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class UnifiedRouteDecision:
    """Pure, side-effect-free routing decision returned for every TurnInput."""

    turn_id: str
    action: str  # empty|block|command|greeting|thanks|memory_write|memory_delete|memory_recall|coding_edit|code_qa|llm
    target: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    source: str = "unified_router"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TurnOutput:
    """Unified immutable output envelope emitted by any executor."""

    turn_id: str
    account_id: str
    decision: UnifiedRouteDecision
    text: str
    duration_ms: float
    guards: tuple[str, ...] = ()
    memory_ops: tuple[dict[str, Any], ...] = ()
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "account_id": self.account_id,
            "decision": self.decision.to_dict(),
            "text": self.text,
            "duration_ms": round(self.duration_ms, 2),
            "guards": list(self.guards),
            "memory_ops": list(self.memory_ops),
            "error": self.error,
        }


def route_turn(
    turn: TurnInput,
    *,
    extra_classifier: Callable[[TurnInput], UnifiedRouteDecision | None] | None = None,
) -> UnifiedRouteDecision:
    """Single pure routing function: TurnInput → UnifiedRouteDecision (zero side effects, thread-safe)."""
    text = (turn.text or "").strip()
    if not text or not _HAS_CONTENT_RE.search(text):
        return UnifiedRouteDecision(turn.turn_id, "empty", reason="empty_or_punctuation_only", source="input_guard")

    # 1. Safety gate (honors quoted_payload inside check_safety_guard)
    refusal = check_safety_guard(text)
    if refusal:
        return UnifiedRouteDecision(
            turn.turn_id,
            "block",
            target="safety_guard",
            args={"refusal": refusal},
            reason="safety_policy",
            source="safety_guard",
        )

    # 1b. Early URL SSRF gate (pure check reusing core.integration.security.validate_public_url)
    if _FETCH_VERB_RE.search(text):
        m_url = _URL_RE.search(text)
        if m_url:
            from core.integration.security import validate_public_url
            try:
                validate_public_url(m_url.group(0))
            except (PermissionError, ValueError) as exc:
                return UnifiedRouteDecision(
                    turn.turn_id,
                    "block",
                    target="ssrf_guard",
                    args={"url": m_url.group(0), "refusal": f"Blocked by security/SSRF guard: {exc}"},
                    reason="early_url_ssrf_block",
                    source="ssrf_guard",
                )

    # 2. Slash commands
    if text.startswith("/"):
        cmd = text.split()[0].lower()
        return UnifiedRouteDecision(turn.turn_id, "command", target=cmd, reason="slash_command", source="command_router")

    # 3. Conversational fast-paths
    if _GREET_RE.fullmatch(text):
        return UnifiedRouteDecision(turn.turn_id, "greeting", reason="greeting_pattern", source="fast_path")
    if _THANKS_RE.fullmatch(text):
        return UnifiedRouteDecision(turn.turn_id, "thanks", reason="thanks_pattern", source="fast_path")

    # 4. Structured memory ops (write / update / delete)
    kv_ops = parse_structured_kv_ops(text)
    if kv_ops:
        action = "memory_delete" if all(op.get("op") == "DELETE" for op in kv_ops) else "memory_write"
        is_compound = (action == "memory_write") and bool(_TRAILING_TASK_RE.search(text))
        return UnifiedRouteDecision(
            turn.turn_id,
            action,
            target="memory_api",
            args={"ops": kv_ops, "compound": is_compound},
            reason="structured_memory_directive",
            source="memory_router",
        )

    # 5. Structured memory recall (only when prompt asks about an active fact key)
    if turn.active_fact_keys and _RECALL_RE.search(text):
        low = text.lower()
        matched_keys = [
            k for k in turn.active_fact_keys
            if len(k) >= 3 and re.search(rf"\b{re.escape(k.lower())}\b", low)
        ]
        if matched_keys:
            return UnifiedRouteDecision(
                turn.turn_id,
                "memory_recall",
                target="memory_api",
                args={"keys": matched_keys},
                reason="matched_active_fact_keys",
                source="memory_router",
            )

    # 6. Coding gate (pure, respects edits_files_allowed)
    if looks_like_coding_task(text):
        if turn.edits_files_allowed:
            return UnifiedRouteDecision(
                turn.turn_id,
                "coding_edit",
                target="coding_agent",
                reason="coding_task_with_edits",
                source="coding_gate",
            )
        return UnifiedRouteDecision(
            turn.turn_id,
            "code_qa",
            target="llm",
            reason="explicit_no_file_edits",
            source="coding_gate",
        )

    # 7. Pluggable downstream classifier (search / logit / intent_engine / GBNF)
    if extra_classifier is not None:
        custom = extra_classifier(turn)
        if custom is not None:
            return custom

    # 8. Default fallback
    return UnifiedRouteDecision(turn.turn_id, "llm", target="llm", reason="default_fallback", source="fallback")


def finalize_unified_decision(baxx: Any, route: str, *, source: str = "executor", reason: str = "") -> None:
    """Keep `unified_decision` in the active trace aligned with the resolved execution route."""
    trace = getattr(baxx, "_current_trace", None)
    if not isinstance(trace, dict):
        return
    prev = trace.get("unified_decision") if isinstance(trace.get("unified_decision"), dict) else {}
    turn_id = str(prev.get("turn_id") or (trace.get("unified_input") or {}).get("turn_id") or "")
    norm_route = str(route or "").strip().lower()
    if not norm_route:
        return
    if prev.get("action") == norm_route:
        return
    updated = UnifiedRouteDecision(
        turn_id=turn_id,
        action=norm_route,
        target=str(prev.get("target") or norm_route),
        args=dict(prev.get("args") or {}),
        reason=reason or f"resolved_to={norm_route}",
        source=source,
    )
    trace["unified_decision"] = updated.to_dict()


def _split_sentences_outside_quotes(text: str) -> list[str]:
    """Split text into sentences on `. ` / `! ` / `? ` without breaking quoted spans."""
    parts: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "“", "”"):
            if in_quote is None:
                in_quote = ch
            elif (in_quote == '"' and ch == '"') or (in_quote in ("“", "”") and ch in ("“", "”")):
                in_quote = None
        buf.append(ch)
        if in_quote is None and ch in ".!?" and i + 1 < n and text[i + 1].isspace():
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            while i + 1 < n and text[i + 1].isspace():
                i += 1
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def plan_prompt_tasks(
    turn: TurnInput,
    *,
    extra_classifier: Callable[[TurnInput], UnifiedRouteDecision | None] | None = None,
) -> list[tuple[TurnInput, UnifiedRouteDecision]]:
    """Split multi-sentence prompts outside quotes, merge related consecutive actions, queue distinct tasks."""
    sents = _split_sentences_outside_quotes(turn.text)
    if len(sents) <= 1 or turn.quoted_payload:
        return [(turn, route_turn(turn, extra_classifier=extra_classifier))]

    grouped: list[list[str]] = []
    grouped_actions: list[str] = []
    for seg in sents:
        sub_in = TurnInput.from_raw(
            seg,
            account_id=turn.account_id,
            previous_user=turn.previous_user,
            previous_intent=turn.previous_intent,
            active_fact_keys=turn.active_fact_keys,
        )
        sub_dec = route_turn(sub_in, extra_classifier=extra_classifier)
        if grouped and grouped_actions[-1] == sub_dec.action:
            grouped[-1].append(seg)
        else:
            grouped.append([seg])
            grouped_actions.append(sub_dec.action)

    plan: list[tuple[TurnInput, UnifiedRouteDecision]] = []
    for idx, segs in enumerate(grouped):
        merged = " ".join(segs)
        sub_in = TurnInput.from_raw(
            merged,
            account_id=turn.account_id,
            previous_user=turn.previous_user,
            previous_intent=turn.previous_intent,
            active_fact_keys=turn.active_fact_keys,
            turn_id=f"{turn.turn_id}-{idx + 1}",
        )
        plan.append((sub_in, route_turn(sub_in, extra_classifier=extra_classifier)))
    return plan


class TurnPipeline:
    """Always-on friendly concurrent turn pipeline using bounded parallel workers."""

    def __init__(
        self,
        executor: Callable[[TurnInput, UnifiedRouteDecision], str | TurnOutput],
        *,
        max_workers: int = 4,
        classifier: Callable[[TurnInput], UnifiedRouteDecision | None] | None = None,
    ) -> None:
        self._executor = executor
        self._classifier = classifier
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="baxx-turn")

    def run_one(self, turn: TurnInput) -> TurnOutput:
        """Route and execute a single TurnInput, returning a unified TurnOutput."""
        t0 = time.perf_counter()
        decision = route_turn(turn, extra_classifier=self._classifier)
        try:
            res = self._executor(turn, decision)
            if isinstance(res, TurnOutput):
                return res
            return TurnOutput(
                turn_id=turn.turn_id,
                account_id=turn.account_id,
                decision=decision,
                text=str(res or ""),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except Exception as exc:
            return TurnOutput(
                turn_id=turn.turn_id,
                account_id=turn.account_id,
                decision=decision,
                text="",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                error=str(exc),
            )

    def submit(self, turn: TurnInput) -> Future[TurnOutput]:
        """Submit a TurnInput for non-blocking parallel execution."""
        return self._pool.submit(self.run_one, turn)

    def run_batch(self, turns: list[TurnInput]) -> list[TurnOutput]:
        """Execute multiple TurnInputs concurrently while preserving input order."""
        futures = [self.submit(t) for t in turns]
        return [f.result() for f in futures]

    def close(self) -> None:
        self._pool.shutdown(wait=True)

    def __enter__(self) -> "TurnPipeline":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> bool:
        self.close()
        return False
