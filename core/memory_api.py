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


def active_structured_facts(baxx: Any) -> list[dict[str, Any]]:
    """Return all active structured facts for this account."""
    try:
        return store_for_baxx(baxx).query()
    except Exception as exc:
        logger.debug("StructuredMemoryStore query skipped: %s", exc)
        return []
