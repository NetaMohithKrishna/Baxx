"""Mem0-style structured memory engine (SQLite + ADD/UPDATE/DELETE/NOOP + history).

Replaces fragile prose-string memory entries with normalized `(entity, field, value)`
facts and optional idle background GBNF extraction on the existing local 7B LLM
(0 extra VRAM, 0 ms perceived chat latency).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core.config import BASE_DIR

logger = logging.getLogger(__name__)

DEFAULT_GRAPH_DB = BASE_DIR / "data" / "memory" / "structured_facts.db"
_JUNK_IDENTITY_VALUES = frozenset({"user", "admin", "test", "tester", "guest", "assistant", "nobody", "unknown"})
_ALLOWED_OPS = frozenset({"ADD", "UPDATE", "DELETE", "NOOP"})

MEM_OPS_GBNF = (
    'root ::= "[" (ws op-obj (ws "," ws op-obj){0,5})? ws "]"\n'
    'op-obj ::= "{" ws "\\"op\\":" ws op-val "," ws "\\"entity\\":" ws str-val "," '
    'ws "\\"field\\":" ws str-val "," ws "\\"value\\":" ws str-val ws "}"\n'
    'op-val ::= "\\"ADD\\"" | "\\"UPDATE\\"" | "\\"DELETE\\"" | "\\"NOOP\\""\n'
    'str-val ::= "\\"" [^"\\\\\\n\\r]{0,120} "\\""\n'
    'ws ::= [ \\t\\n\\r]*\n'
)


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip())


class StructuredMemoryStore:
    """SQLite-backed `(entity, field, value)` store with superseded history."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path or DEFAULT_GRAPH_DB)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity TEXT NOT NULL,
                    field TEXT NOT NULL,
                    value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    updated_at REAL NOT NULL,
                    superseded_at REAL,
                    superseded_by TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_facts_active ON memory_facts(entity, field, superseded_at)"
            )
            conn.commit()

    def apply_ops(self, ops: list[dict[str, Any]]) -> dict[str, int]:
        """Atomically apply ADD / UPDATE / DELETE / NOOP structured operations."""
        counts = {"added": 0, "updated": 0, "deleted": 0, "skipped": 0}
        now = time.time()
        with self._lock, sqlite3.connect(self.db_path) as conn:
            for raw in ops or []:
                if not isinstance(raw, dict):
                    counts["skipped"] += 1
                    continue
                op = _norm(raw.get("op")).upper()
                entity = _norm(raw.get("entity")).lower()
                field = _norm(raw.get("field")).lower()
                value = _norm(raw.get("value"))
                category = _norm(raw.get("category") or ("identity" if entity == "identity" else "project")).lower()

                if op not in _ALLOWED_OPS or op == "NOOP" or not entity or not field:
                    counts["skipped"] += 1
                    continue
                if entity == "identity" and field in ("name", "user_name") and value.lower() in _JUNK_IDENTITY_VALUES:
                    counts["skipped"] += 1
                    continue

                active = conn.execute(
                    "SELECT id, value FROM memory_facts WHERE entity = ? AND field = ? AND superseded_at IS NULL",
                    (entity, field),
                ).fetchall()

                if op == "DELETE":
                    if not active:
                        counts["skipped"] += 1
                        continue
                    conn.execute(
                        "UPDATE memory_facts SET superseded_at = ?, superseded_by = '__deleted__' "
                        "WHERE entity = ? AND field = ? AND superseded_at IS NULL",
                        (now, entity, field),
                    )
                    counts["deleted"] += 1
                    continue

                if not value:
                    counts["skipped"] += 1
                    continue

                if active and all(str(v) == value for _, v in active):
                    counts["skipped"] += 1
                    continue

                if active:
                    conn.execute(
                        "UPDATE memory_facts SET superseded_at = ?, superseded_by = ? "
                        "WHERE entity = ? AND field = ? AND superseded_at IS NULL",
                        (now, value, entity, field),
                    )
                    counts["updated"] += 1
                else:
                    counts["added"] += 1

                conn.execute(
                    "INSERT INTO memory_facts (entity, field, value, category, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (entity, field, value, category, now),
                )
            conn.commit()
        return counts

    def query(
        self,
        *,
        entity: str | None = None,
        field: str | None = None,
        include_history: bool = False,
    ) -> list[dict[str, Any]]:
        """Return active structured facts (or full timeline when include_history=True)."""
        clauses: list[str] = []
        params: list[Any] = []
        if entity:
            clauses.append("entity = ?")
            params.append(_norm(entity).lower())
        if field:
            clauses.append("field = ?")
            params.append(_norm(field).lower())
        if not include_history:
            clauses.append("superseded_at IS NULL")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT entity, field, value, category, updated_at, superseded_at, superseded_by "
                f"FROM memory_facts {where} ORDER BY id ASC",
                tuple(params),
            ).fetchall()
        return [
            {
                "entity": r[0],
                "field": r[1],
                "value": r[2],
                "category": r[3],
                "updated_at": r[4],
                "superseded_at": r[5],
                "superseded_by": r[6],
            }
            for r in rows
        ]

    def format_entity(self, entity: str) -> str:
        """Render an entity's current facts concisely with zero robot dumps."""
        rows = self.query(entity=entity)
        if not rows:
            return f"I don't have any saved facts for {entity}."
        pairs = ", ".join(f"{r['field']}={r['value']}" for r in rows)
        return f"{entity}: {pairs}."


def extract_ops_with_gbnf(
    llm: Any,
    user_input: str,
    *,
    assistant_reply: str = "",
    complete_fn: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """Extract structured ADD/UPDATE/DELETE/NOOP memory ops from a completed turn."""
    text = _norm(user_input)
    if not text:
        return []
    prompt = (
        "Extract durable personal or project facts to remember/update/delete as a JSON array.\n"
        "Use entity='identity' for user name/location/timezone. Use the project name for project facts.\n"
        "Return [] if the message contains no fact to store, update, or forget.\n"
        f"User: {text[:320]}\n"
        f"Assistant: {_norm(assistant_reply)[:200]}\n"
        "JSON:"
    )
    try:
        if complete_fn is not None:
            raw = complete_fn(prompt)
        else:
            if llm is None or not hasattr(llm, "_build_completion_payload"):
                return []
            from urllib.request import Request, urlopen
            from core.config import LLM_COMPLETION_ENDPOINT

            payload = llm._build_completion_payload(prompt, max_tokens=160, temperature=0.0, grammar=MEM_OPS_GBNF)
            req = Request(
                LLM_COMPLETION_ENDPOINT,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=15) as resp:
                raw = str(json.loads(resp.read().decode("utf-8")).get("content") or "")
        s, e = raw.find("["), raw.rfind("]")
        if s == -1 or e <= s:
            return []
        parsed = json.loads(raw[s : e + 1])
        return parsed if isinstance(parsed, list) else []
    except Exception as exc:
        logger.debug("Background memory op extraction skipped: %s", exc)
        return []


def schedule_background_extract(
    baxx: Any,
    user_input: str,
    assistant_reply: str = "",
    *,
    delay_s: float = 1.5,
    store: StructuredMemoryStore | None = None,
) -> threading.Timer:
    """Run Mem0-style fact extraction on an idle daemon timer (0 ms foreground wait)."""
    def _worker() -> None:
        if getattr(baxx, "_in_turn", False):
            return
        ops = extract_ops_with_gbnf(getattr(baxx, "llm", None), user_input, assistant_reply=assistant_reply)
        if ops:
            (store or StructuredMemoryStore()).apply_ops(ops)

    timer = threading.Timer(max(0.1, float(delay_s)), _worker)
    timer.daemon = True
    timer.start()
    return timer
