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

    def delete_by_query(self, query: str) -> int:
        """Mark active facts matching a key/field or `entity.field` as deleted."""
        raw = _norm(query).strip(".,!?\"'").lower()
        raw = re.sub(r"^(?:only|the|my|your|our|a|an)\s+", "", raw).strip()
        if not raw:
            return 0
        now = time.time()
        with self._lock, sqlite3.connect(self.db_path) as conn:
            if "." in raw:
                ent, fld = raw.split(".", 1)
                cur = conn.execute(
                    "UPDATE memory_facts SET superseded_at = ?, superseded_by = '__deleted__' "
                    "WHERE entity = ? AND field = ? AND superseded_at IS NULL",
                    (now, ent.strip(), fld.strip()),
                )
            else:
                cur = conn.execute(
                    "UPDATE memory_facts SET superseded_at = ?, superseded_by = '__deleted__' "
                    "WHERE (field = ? OR entity = ?) AND superseded_at IS NULL",
                    (now, raw, raw),
                )
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_all(self) -> int:
        """Delete all facts from this structured store (used by /clear-memory)."""
        with self._lock, sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("DELETE FROM memory_facts")
            conn.commit()
            return int(cur.rowcount or 0)

    def format_entity(self, entity: str) -> str:
        """Render an entity's current facts concisely with zero robot dumps."""
        rows = self.query(entity=entity)
        if not rows:
            return f"I don't have any saved facts for {entity}."
        pairs = ", ".join(f"{r['field']}={r['value']}" for r in rows)
        return f"{entity}: {pairs}."

    def format_compact_context(self, *, max_chars: int = 400) -> str:
        """Render active facts compactly for LLM prompt injection (account-isolated)."""
        rows = self.query()
        if not rows:
            return ""
        grouped: dict[str, list[str]] = {}
        for r in rows:
            grouped.setdefault(r["entity"], []).append(f"{r['field']}={r['value']}")
        lines = [f"{ent}: {', '.join(vals)}" for ent, vals in grouped.items()]
        blob = "; ".join(lines)
        return blob[:max_chars]


def store_for_baxx(baxx: Any) -> StructuredMemoryStore:
    """Return an account-isolated StructuredMemoryStore beside baxx.memory's storage path."""
    mem = getattr(baxx, "memory", None)
    storage_fn = getattr(mem, "_storage_path", None)
    if callable(storage_fn):
        try:
            mem_path = Path(storage_fn()).resolve()
            if mem_path.parent == BASE_DIR.resolve():
                return StructuredMemoryStore(db_path=DEFAULT_GRAPH_DB)
            return StructuredMemoryStore(db_path=mem_path.parent / "structured_facts.db")
        except (OSError, TypeError, ValueError):
            pass
    long_path = getattr(mem, "long_path", None)
    if long_path is not None:
        lp = Path(long_path).resolve()
        if lp.parent == BASE_DIR.resolve():
            return StructuredMemoryStore(db_path=DEFAULT_GRAPH_DB)
        return StructuredMemoryStore(db_path=lp.parent / "structured_facts.db")
    return StructuredMemoryStore()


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
        "Use entity='identity' for user name/location/timezone. Use entity='kv' for standalone key-value variables. Use the project name for named project facts.\n"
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


def parse_structured_kv_ops(text: str) -> list[dict[str, Any]]:
    """Deterministically parse explicit Save/Store/Update/Set/Forget key-value directives (<0.1 ms).

    Handles multi-item saves ('Save: a is 1, b is 2, and c is off.'),
    updates ('Actually, release_tag is now v4.0.0-rc2; also set rollback_enabled = false.'),
    scoped updates ('Update billing_v2 port to 19401.'), and deletes ('Forget the owner of billing_v2.').
    """
    raw = _norm(text)
    if not raw:
        return []
    ops: list[dict[str, Any]] = []

    # 1. Explicit delete: "Forget [the] <field> of <entity>" or "Remove [only] <key>"
    m_del_of = re.match(
        r"^(?:forget|delete|remove)\s+(?:the\s+)?([a-z][a-z0-9_]*)\s+(?:of|for)\s+([a-z][a-z0-9_]*)\b",
        raw,
        flags=re.I,
    )
    if m_del_of:
        return [{"op": "DELETE", "entity": m_del_of.group(2).lower(), "field": m_del_of.group(1).lower(), "value": ""}]

    m_del_key = re.match(
        r"^(?:forget|delete|remove)\s+(?:only\s+|the\s+|my\s+)?([a-z][a-z0-9_]{1,40})\s*[.!?]*$",
        raw,
        flags=re.I,
    )
    if m_del_key:
        k = m_del_key.group(1).lower()
        if k not in ("it", "this", "that", "everything", "all", "memory", "memories"):
            return [{"op": "DELETE", "entity": "kv", "field": k, "value": ""}]

    # 2. Explicit scoped update: "Update <entity> <field> to <value>"
    m_upd_scoped = re.match(
        r"^(?:update|change|set)\s+([a-z][a-z0-9_]*)\s+([a-z][a-z0-9_]*)\s+(?:to|=)\s+([^\s,;]+)",
        raw,
        flags=re.I,
    )
    if m_upd_scoped:
        return [{
            "op": "UPDATE",
            "entity": m_upd_scoped.group(1).lower(),
            "field": m_upd_scoped.group(2).lower(),
            "value": m_upd_scoped.group(3).strip("."),
        }]

    # Only run general KV extraction when the message clearly signals storage/update intent.
    if not re.search(
        r"^\s*(?:save|store|remember|keep|update|set|actually)\b|\b(?:also\s+set|is\s+now|now\s+set)\b",
        raw,
        flags=re.I,
    ):
        return []

    body = re.sub(
        r"^\s*(?:save|store|remember|keep|actually)\s*(?:a\s+note\s*[:,-]?\s*|this\s*[:,-]?\s*|that\s+|[:,-]?\s*)",
        "",
        raw,
        flags=re.I,
    )
    clauses = re.split(r"[;,]\s*(?:and\s+|also\s+)?|\s+\band\b\s+|(?<=[.!?])\s+", body, flags=re.I)
    for cl in clauses:
        cl = re.sub(r"^\s*(?:also\s+)?(?:set|update|store|save)\s+", "", cl.strip(), flags=re.I)
        m_kv = re.match(
            r"^([a-z][a-z0-9_]{1,40})\s*(?:=|\bis\s+now\b|\bis\b|\bto\b)\s*([A-Za-z0-9._:/+\-]+)\s*[.!?]*$",
            cl,
            flags=re.I,
        )
        if not m_kv:
            continue
        key, val = m_kv.group(1).lower(), m_kv.group(2).strip(".")
        if key in ("it", "this", "that", "they", "my", "your", "the", "a", "an", "what", "which", "who"):
            continue
        op = "UPDATE" if re.search(r"\b(?:is\s+now|actually|update)\b", raw, re.I) else "ADD"
        ops.append({"op": op, "entity": "kv", "field": key, "value": val, "category": "project"})
    return ops


def coalesce_ops(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Last-write-wins compaction: for duplicate `(entity, field)` ops, keep ONLY the latest."""
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for raw in ops or []:
        if not isinstance(raw, dict):
            continue
        op = _norm(raw.get("op")).upper()
        entity = _norm(raw.get("entity")).lower()
        field = _norm(raw.get("field")).lower()
        if op not in _ALLOWED_OPS or op == "NOOP" or not entity or not field:
            continue
        key = (entity, field)
        if key in latest:
            order.remove(key)
        latest[key] = raw
        order.append(key)
    return [latest[k] for k in order]


class _MemoryExtractQueue:
    """Single FIFO background worker with idle gating and last-write-wins coalescing."""

    def __init__(self, *, idle_delay_s: float = 8.0) -> None:
        self._lock = threading.Lock()
        self._pending: list[tuple[Any, str, str, StructuredMemoryStore | None]] = []
        self._last_enqueue = 0.0
        self._idle_delay_s = float(idle_delay_s)
        self._worker_running = False

    def enqueue(
        self,
        baxx: Any,
        user_input: str,
        assistant_reply: str = "",
        *,
        store: StructuredMemoryStore | None = None,
    ) -> None:
        with self._lock:
            self._pending.append((baxx, str(user_input or ""), str(assistant_reply or ""), store))
            self._last_enqueue = time.monotonic()
            if self._worker_running:
                return
            self._worker_running = True
        t = threading.Thread(target=self._drain_loop, name="baxx-mem-queue", daemon=True)
        t.start()

    def _drain_loop(self) -> None:
        while True:
            time.sleep(0.25)
            with self._lock:
                if not self._pending:
                    self._worker_running = False
                    return
                last_baxx = self._pending[-1][0]
                if getattr(last_baxx, "_in_turn", False):
                    continue
                if (time.monotonic() - self._last_enqueue) < self._idle_delay_s:
                    continue
                batch = list(self._pending)
                self._pending.clear()
            all_ops: list[dict[str, Any]] = []
            target_store: StructuredMemoryStore | None = None
            for baxx_obj, u_txt, a_txt, st in batch:
                if getattr(baxx_obj, "_in_turn", False):
                    # Re-queue remaining turns cleanly if user started a new prompt mid-drain.
                    with self._lock:
                        self._pending = [(baxx_obj, u_txt, a_txt, st)] + self._pending
                        self._last_enqueue = time.monotonic()
                    break
                ops = extract_ops_with_gbnf(getattr(baxx_obj, "llm", None), u_txt, assistant_reply=a_txt)
                if ops:
                    all_ops.extend(ops)
                target_store = st or target_store
            coalesced = coalesce_ops(all_ops)
            if coalesced:
                (target_store or StructuredMemoryStore()).apply_ops(coalesced)


_EXTRACT_QUEUE = _MemoryExtractQueue()
_SKIP_ROUTES = frozenset({"safety_guard", "calculation", "command", "greeting", "thanks", "captcha_challenge"})
_STRICT_JSON_RE = re.compile(r"\breturn\s+only\s+valid\s+json\b|\boutput\s+only\s+json\b", re.I)


def enqueue_background_extract(
    baxx: Any,
    route: str,
    user_input: str,
    assistant_reply: str = "",
    *,
    store: StructuredMemoryStore | None = None,
) -> bool:
    """Queue eligible finished turns for idle, coalesced background extraction."""
    rt = str(route or "").strip().lower()
    txt = str(user_input or "").strip()
    if rt in _SKIP_ROUTES or len(txt) < 8 or _STRICT_JSON_RE.search(txt):
        return False
    _EXTRACT_QUEUE.enqueue(baxx, txt, assistant_reply, store=store)
    return True


def schedule_background_extract(
    baxx: Any,
    user_input: str,
    assistant_reply: str = "",
    *,
    delay_s: float = 1.5,
    store: StructuredMemoryStore | None = None,
) -> bool:
    """Back-compat alias queuing through the single coalescing FIFO worker."""
    return enqueue_background_extract(baxx, "llm", user_input, assistant_reply, store=store)
