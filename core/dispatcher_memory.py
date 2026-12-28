"""Memory recall helper for CapabilityDispatcher."""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_RECALL_FILLER = frozenset({
    "recall", "remember", "remembered", "exact", "value", "earlier",
    "before", "saved", "stored", "memory", "memories", "from", "session",
    "previous", "previously", "told", "about", "what", "which", "please",
    "use", "used", "using", "current", "currently",
})


def recall_memory_entries(baxx: Any, user_input: str) -> str:
    """Shared memory recall helper supporting both topic search and full memory dump."""
    data = baxx.memory.current()
    entries = (
        data.get("long")
        or data.get("long_memory")
        or data.get("long_term")
        or []
    )
    if re.search(r"^\s*(?:list|show|print|display)\s+(?:all|everything)\b", user_input or "", re.IGNORECASE):
        query_words = set()
    else:
        query_words = {
            word.lower()
            for word in re.findall(r"[A-Za-z0-9_]+", user_input)
            if len(word) >= 3 or any(ch.isdigit() for ch in word)
        }
        from core.dispatcher import _STOPWORDS
        query_words -= _STOPWORDS
        query_words -= _RECALL_FILLER

    if not query_words:
        lines: list[str] = []
        seen_all: set[str] = set()
        for item in entries:
            if isinstance(item, dict):
                text = str(item.get("text") or item.get("content") or item.get("memory") or item.get("value") or "").strip()
                category = item.get("category") or "general"
            else:
                text = str(item).strip()
                category = "general"
            if text and text.lower() not in seen_all:
                seen_all.add(text.lower())
                lines.append(f"Memory ({category}): {text}")
        persona_mgr = getattr(baxx, "persona", None)
        if persona_mgr is not None:
            st = persona_mgr.state
            if getattr(st, "user_name", ""):
                lines.append(f"Profile (name): {st.user_name}")
            if getattr(st, "location", ""):
                lines.append(f"Profile (location): {st.location}")
        if lines:
            return "I remember:\n" + "\n".join(lines[:25])
        return "My long-term memory is currently empty (nothing has been saved yet)."

    id_tokens = {w for w in query_words if "_" in w or any(ch.isdigit() for ch in w)}
    required_matches = 2 if len(query_words) >= 2 else 1
    matches: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for item in entries:
        if isinstance(item, dict):
            text = (
                item.get("text")
                or item.get("content")
                or item.get("memory")
                or item.get("value")
                or ""
            )
            category = item.get("category") or "general"
        else:
            text = str(item)
            category = "general"
        text = str(text).strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        text_words = {word.lower() for word in re.findall(r"[A-Za-z0-9_]+", text)}
        overlap = query_words & text_words
        score = len(overlap)
        has_exact_id = bool(id_tokens & overlap)
        if has_exact_id or score >= required_matches:
            # Prioritize exact identifier hits above generic word overlap
            rank_score = score + (10 if has_exact_id else 0)
            matches.append((rank_score, str(category), text))

    matches.sort(key=lambda item: item[0], reverse=True)
    from core.turn_telemetry import record_memory_hits
    if matches:
        record_memory_hits([txt[:48] for _, _, txt in matches[:5]])
        lines = [f"Memory ({cat}): {txt}" for _, cat, txt in matches[:5]]
        return "I remember:\n" + "\n".join(lines)
    record_memory_hits([])
    return "I don't have any saved memory matching that."



def dispatch_plan_on(
    self,
    plan: dict[str, Any],
    user_input: str,
) -> tuple[bool, str | None]:
    """Execute a validated schema plan sequentially across its capabilities."""
    capabilities = plan.get("capabilities") or []
    if not capabilities:
        return False, None

    results: list[str] = []
    last_result: str | None = None

    for cap in capabilities:
        hub = getattr(self, "tool_hub", None)
        hub_providers = hub.providers(cap) if hub is not None else []
        if hub_providers:
            tool_name = hub_providers[0].name
        else:
            providers = self.capability_registry.providers(cap)
            if not providers:
                logger.warning("No provider for planned capability %s", cap)
                continue
            tool_name = providers[0].tool_name
        allowed, reason = self.tool_gate.check(tool_name)
        if not allowed:
            self.integration_manager.record_usage(
                name=tool_name,
                capability=cap,
                workflow="plan",
                success=False,
            )
            results.append(f"[{cap}] blocked: {reason}")
            continue

        try:
            sub_input = user_input
            calc_expr = None
            if cap == "calculation":
                if hasattr(self.baxx, "canonicalizer") and self.baxx.canonicalizer:
                    calc_expr = self.baxx.canonicalizer._canonical_calculation(user_input)
                if not calc_expr:
                    entities = plan.get("entities") or []
                    calc_expr = " * ".join(entities) if len(entities) == 2 else (entities[0] if entities else None)

            if cap == "memory_write" and last_result is not None:
                mem_note = re.sub(
                    r"^(?:calculate|compute|what is|tell me)\s+.*?\s+(?:and\s+)?(?:remember|save|store)\s+(?:that\s+as\s+)?",
                    "",
                    user_input,
                    flags=re.I,
                ).strip()
                if mem_note:
                    sub_input = f"remember {mem_note}: {last_result}"
                else:
                    sub_input = f"remember result is {last_result}"

            res = self._execute_capability(
                capability=cap,
                tool_name=tool_name,
                data={"expression": calc_expr} if cap == "calculation" else {},
                user_input=sub_input,
            )
            if res is not None:
                last_result = res
                self.integration_manager.record_usage(
                    name=tool_name,
                    capability=cap,
                    workflow="plan",
                    success=True,
                )
                results.append(f"[{cap}] {res}")
        except Exception as exc:
            self.integration_manager.record_usage(
                name=tool_name,
                capability=cap,
                workflow="plan",
                success=False,
            )
            results.append(f"[{cap}] error: {exc}")

    if results:
        return True, "\n".join(results)
    return False, None

