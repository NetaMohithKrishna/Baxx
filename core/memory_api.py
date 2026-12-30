"""Unified memory API facade over legacy `Memory` and `StructuredMemoryStore`.

Ensures writes, deletes, and recalls hit a single consistent contract so
no caller can accidentally update one store and forget the other.
"""

from __future__ import annotations

import logging
from typing import Any

from core.memory_graph import parse_structured_kv_ops, store_for_baxx

logger = logging.getLogger(__name__)


def _record_op(baxx: Any, op: str, detail: Any) -> None:
    """Append a structured memory mutation into the active turn trace (single debug ledger)."""
    trace = getattr(baxx, "_current_trace", None)
    if isinstance(trace, dict):
        ops_log = trace.setdefault("memory_ops", [])
        if isinstance(ops_log, list):
            ops_log.append({"op": op, "detail": detail})


def sync_structured_write(baxx: Any, text: str) -> dict[str, int] | None:
    """Apply any explicit KV ops in `text` to the account's StructuredMemoryStore."""
    ops = parse_structured_kv_ops(text)
    if not ops:
        return None
    try:
        res = store_for_baxx(baxx).apply_ops(ops)
        _record_op(baxx, "sync_write", {"ops": ops, "counts": res})
        return res
    except Exception as exc:
        logger.debug("StructuredMemoryStore write sync skipped: %s", exc)
        return None


def delete_memory(baxx: Any, query: str) -> bool:
    """Delete matching entries from both legacy `Memory` and `StructuredMemoryStore`."""
    deleted_legacy = bool(baxx.memory.forget(query))
    deleted_graph = 0
    try:
        deleted_graph = store_for_baxx(baxx).delete_by_query(query)
    except Exception as exc:
        logger.debug("StructuredMemoryStore delete skipped: %s", exc)
    ok = deleted_legacy or (deleted_graph > 0)
    _record_op(baxx, "delete", {"query": query, "legacy": deleted_legacy, "graph_rows": deleted_graph})
    return ok


def clear_memory(baxx: Any) -> int:
    """Clear both legacy `Memory` long-term entries and `StructuredMemoryStore`."""
    baxx.memory.clear_long()
    cleared_graph = 0
    try:
        cleared_graph = store_for_baxx(baxx).clear_all()
    except Exception as exc:
        logger.debug("StructuredMemoryStore clear skipped: %s", exc)
    _record_op(baxx, "clear_all", {"graph_rows": cleared_graph})
    return cleared_graph


def get_store(baxx: Any):
    """Single canonical accessor for this account's StructuredMemoryStore."""
    return store_for_baxx(baxx)


def apply_memory_ops(baxx: Any, ops: list[dict[str, Any]]) -> dict[str, int] | None:
    """Apply pre-parsed ADD/UPDATE/DELETE/NOOP ops and log them into the active turn trace."""
    if not ops:
        return None
    try:
        res = store_for_baxx(baxx).apply_ops(ops)
        _record_op(baxx, "apply_ops", {"ops": ops, "counts": res})
        return res
    except Exception as exc:
        logger.debug("StructuredMemoryStore apply_ops skipped: %s", exc)
        return None


def compact_facts_context(baxx: Any, *, max_chars: int = 400) -> str:
    """Render active structured facts compactly for LLM prompt injection."""
    try:
        return store_for_baxx(baxx).format_compact_context(max_chars=max_chars)
    except Exception as exc:
        logger.debug("Structured facts context skipped: %s", exc)
        return ""


def enqueue_turn_extract(baxx: Any, route: str, user_input: str, assistant_reply: str = "") -> bool:
    """Queue a finished turn for idle coalesced background extraction via the unified store."""
    try:
        from core.memory_graph import enqueue_background_extract

        return enqueue_background_extract(
            baxx,
            route,
            user_input,
            assistant_reply,
            store=store_for_baxx(baxx),
        )
    except Exception as exc:
        logger.debug("Background memory queue hook skipped: %s", exc)
        return False


def sync_identity_slot(baxx_or_memory: Any, field: str, value: str) -> dict[str, int] | None:
    """Mirror singular identity slots (`name`, `location`, `timezone`) into StructuredMemoryStore."""
    val = str(value or "").strip()
    fld = str(field or "").strip().lower()
    if not val or not fld:
        return None
    target = baxx_or_memory if hasattr(baxx_or_memory, "memory") else type("_MemWrap", (), {"memory": baxx_or_memory})()
    ops = [{"op": "UPDATE", "entity": "identity", "field": fld, "value": val, "category": "identity"}]
    return apply_memory_ops(target, ops)


def upsert_curiosity_note(memory: Any, topic: str, summary: str) -> None:
    """Replace a curiosity summary in legacy Memory and mirror it into StructuredMemoryStore."""
    if memory is None:
        return
    if hasattr(memory, "forget"):
        memory.forget(f"[{topic}]")
    if hasattr(memory, "remember"):
        memory.remember(f"[{topic}] {summary}", category="curiosity")
    target = memory if hasattr(memory, "memory") else type("_MemWrap", (), {"memory": memory})()
    apply_memory_ops(target, [{"op": "UPDATE", "entity": "curiosity", "field": topic, "value": summary, "category": "curiosity"}])


def save_takeaway(baxx: Any, takeaway: str) -> None:
    """Store a chat takeaway via the unified memory API."""
    mem = getattr(baxx, "memory", None)
    if mem is None or not takeaway:
        return
    try:
        mem.remember(takeaway, category="chat_takeaway")
    except PermissionError:
        return
    _record_op(baxx, "takeaway", {"text": str(takeaway)[:120]})


def active_structured_facts(baxx: Any) -> list[dict[str, Any]]:
    """Return all active structured facts for this account."""
    try:
        return store_for_baxx(baxx).query()
    except Exception as exc:
        logger.debug("StructuredMemoryStore query skipped: %s", exc)
        return []
