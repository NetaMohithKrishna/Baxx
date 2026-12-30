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


_SINGULAR_SLOT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("identity:user_name", re.compile(r"^user'?s\s+name\s+is\s+(.+)$", re.I)),
    ("identity:location", re.compile(r"^user\s+lives\s+in\s+(.+)$", re.I)),
)
_JUNK_NAMES = {"user", "admin", "test", "tester", "guest", "assistant", "nobody", "unknown"}


def _infer_slot(item: Any, text: str) -> str:
    if isinstance(item, dict) and item.get("slot"):
        return str(item["slot"]).strip().lower()
    for slot_key, pat in _SINGULAR_SLOT_PATTERNS:
        if pat.match(text):
            return slot_key
    return ""


def _dedupe_active_entries(entries: list[Any]) -> list[tuple[str, str]]:
    """Return active `(category, text)` pairs keeping ONLY the latest value per singular slot."""
    last_for_slot: dict[str, tuple[str, str]] = {}
    ordered: list[tuple[str, str, str]] = []
    seen_texts: set[str] = set()
    for item in entries:
        if isinstance(item, dict):
            if item.get("superseded_at"):
                continue
            text = str(item.get("text") or item.get("content") or item.get("memory") or item.get("value") or "").strip()
            category = str(item.get("category") or "general").strip()
        else:
            text = str(item).strip()
            category = "general"
        if not text:
            continue
        slot = _infer_slot(item, text)
        if slot == "identity:user_name":
            m = _SINGULAR_SLOT_PATTERNS[0][1].match(text)
            if m and m.group(1).strip().strip(".").lower() in _JUNK_NAMES:
                continue
        if slot:
            last_for_slot[slot] = (category, text)
            ordered.append((slot, category, text))
            continue
        key = text.lower()
        if key not in seen_texts:
            seen_texts.add(key)
            ordered.append(("", category, text))

    emitted_slots: set[str] = set()
    out: list[tuple[str, str]] = []
    for slot, category, text in ordered:
        if slot:
            if slot in emitted_slots:
                continue
            emitted_slots.add(slot)
            out.append(last_for_slot[slot])
        else:
            out.append((category, text))
    return out


def _humanize_memory_text(text: str) -> str:
    """Turn internal memory phrasing into natural, human phrasing (<0.1 ms)."""
    m_name = _SINGULAR_SLOT_PATTERNS[0][1].match(text)
    if m_name:
        val = m_name.group(1).strip().rstrip(".")
        return f"Your name is {val[:1].upper() + val[1:] if val and val.islower() else val}."
    m_loc = _SINGULAR_SLOT_PATTERNS[1][1].match(text)
    if m_loc:
        val = m_loc.group(1).strip().rstrip(".")
        return f"You live in {val}."
    if text.lower().startswith("user preference:"):
        pref = text.split(":", 1)[1].strip().rstrip(".")
        return f"You prefer {pref}."
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _format_natural_recall(items: list[tuple[str, str]]) -> str:
    if not items:
        return "I don't have any saved memory matching that."
    human = [_humanize_memory_text(txt) for _, txt in items]
    if len(human) == 1:
        return human[0]
    return "Here's what I have saved:\n" + "\n".join(f"- {h}" for h in human)


def recall_memory_entries(baxx: Any, user_input: str) -> str:
    """Shared memory recall helper supporting deduplicated singular slots and natural phrasing."""
    data = baxx.memory.current()
    raw_entries = (
        data.get("long")
        or data.get("long_memory")
        or data.get("long_term")
        or []
    )
    entries = _dedupe_active_entries(list(raw_entries))
    try:
        from core.memory_api import active_structured_facts
        for fact in active_structured_facts(baxx):
            ent = str(fact.get("entity") or "").strip()
            fld = str(fact.get("field") or "").strip()
            val = str(fact.get("value") or "").strip()
            if ent and fld and val:
                label = f"User's name is {val}" if (ent == "identity" and fld in ("name", "user_name")) else (
                    f"User lives in {val}" if (ent == "identity" and fld == "location") else f"{ent} {fld} is {val}"
                )
                entries.append((str(fact.get("category") or "general"), label))
    except Exception as exc:
        logger.debug("StructuredMemoryStore recall skipped: %s", exc)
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
        combined = list(entries)
        existing_low = {txt.lower() for _, txt in combined}
        persona_mgr = getattr(baxx, "persona", None)
        if persona_mgr is not None:
            st = persona_mgr.state
            uname = str(getattr(st, "user_name", "") or "").strip()
            if uname and uname.lower() not in _JUNK_NAMES and not any("name is " in t for t in existing_low):
                combined.append(("identity", f"User's name is {uname}"))
            uloc = str(getattr(st, "location", "") or "").strip()
            if uloc and not any("lives in " in t for t in existing_low):
                combined.append(("identity", f"User lives in {uloc}"))
        if combined:
            return _format_natural_recall(combined[:25])
        return "I don't have anything saved — memory is currently empty."

    id_tokens = {w for w in query_words if "_" in w or any(ch.isdigit() for ch in w)}
    required_matches = 2 if len(query_words) >= 2 else 1
    matches: list[tuple[int, str, str]] = []
    for category, text in entries:
        text_words = {word.lower() for word in re.findall(r"[A-Za-z0-9_]+", text)}
        overlap = query_words & text_words
        score = len(overlap)
        has_exact_id = bool(id_tokens & overlap)
        if has_exact_id or score >= required_matches:
            rank_score = score + (10 if has_exact_id else 0)
            matches.append((rank_score, str(category), text))

    matches.sort(key=lambda item: item[0], reverse=True)
    from core.turn_telemetry import record_memory_hits
    if matches:
        top = [(cat, txt) for _, cat, txt in matches[:5]]
        record_memory_hits([txt[:48] for _, txt in top])
        return _format_natural_recall(top)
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

