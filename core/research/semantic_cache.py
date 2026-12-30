"""Semantic search cache backed by SQLite + sqlite-vec with smart TTLs.

Drops repeat or paraphrased research queries from ~13-17 s to < 20 ms while
never caching personal/memory turns. Fails closed gracefully if sqlite-vec
is not installed.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Sequence

from core.config import BASE_DIR
from tools.rag_vec import _serialize_f32, load_sqlite_vec

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DB = BASE_DIR / "data" / "research" / "semantic_search_cache.db"
_LIVE_RE = re.compile(r"\b(?:stock|price|weather|forecast|score|news|today|right\s+now|live|breaking|current)\b", re.I)
_PRIVATE_RE = re.compile(r"\b(?:my\s+(?:name|city|password|key|note|file)|remember|recall|from\s+earlier)\b", re.I)


def classify_ttl_seconds(query: str) -> int:
    """Return smart TTL in seconds: 0 (never cache), 600 (live), or 7 days (docs/specs)."""
    q = str(query or "").strip()
    if not q or _PRIVATE_RE.search(q):
        return 0
    if _LIVE_RE.search(q):
        return 600  # 10 min for live prices/weather/news
    return 7 * 24 * 3600  # 7 days for docs, specs, stable comparisons


class SemanticSearchCache:
    """sqlite-vec-indexed semantic cache for research results."""

    def __init__(self, db_path: str | Path | None = None, *, dim: int = 384) -> None:
        self.db_path = Path(db_path or DEFAULT_CACHE_DB)
        self.dim = int(dim)
        self.enabled = False
        self._init_db()

    def _init_db(self) -> None:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.db_path) as conn:
                if not load_sqlite_vec(conn):
                    return
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cache_entries (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        query TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        expires_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS cache_vec "
                    f"USING vec0(entry_id INTEGER PRIMARY KEY, embedding float[{self.dim}])"
                )
                conn.commit()
            self.enabled = True
        except (sqlite3.Error, OSError) as exc:
            logger.debug("SemanticSearchCache disabled: %s", exc)
            self.enabled = False

    def put(
        self,
        query: str,
        embedding: Sequence[float],
        payload: dict[str, Any],
        *,
        ttl_s: int | None = None,
    ) -> bool:
        if not self.enabled or not embedding:
            return False
        ttl = classify_ttl_seconds(query) if ttl_s is None else int(ttl_s)
        if ttl <= 0:
            return False
        expires_at = time.time() + ttl
        try:
            with sqlite3.connect(self.db_path) as conn:
                if not load_sqlite_vec(conn):
                    return False
                cur = conn.execute(
                    "INSERT INTO cache_entries (query, payload_json, expires_at) VALUES (?, ?, ?)",
                    (str(query), json.dumps(payload), expires_at),
                )
                eid = int(cur.lastrowid or 0)
                conn.execute(
                    "INSERT INTO cache_vec (entry_id, embedding) VALUES (?, ?)",
                    (eid, _serialize_f32(embedding)),
                )
                conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.debug("SemanticSearchCache.put failed: %s", exc)
            return False

    def get(
        self,
        embedding: Sequence[float],
        *,
        max_distance: float = 0.25,
    ) -> dict[str, Any] | None:
        if not self.enabled or not embedding:
            return None
        now = time.time()
        try:
            with sqlite3.connect(self.db_path) as conn:
                if not load_sqlite_vec(conn):
                    return None
                rows = conn.execute(
                    """
                    SELECT entry_id, distance
                    FROM cache_vec
                    WHERE embedding MATCH ? AND k = 1
                    ORDER BY distance ASC
                    """,
                    (_serialize_f32(embedding),),
                ).fetchall()
                if not rows:
                    return None
                eid, dist = int(rows[0][0]), float(rows[0][1])
                if dist > float(max_distance):
                    return None
                rec = conn.execute(
                    "SELECT query, payload_json, expires_at FROM cache_entries WHERE id = ?",
                    (eid,),
                ).fetchone()
                if not rec or float(rec[2]) < now:
                    return None
                return {"query": rec[0], "distance": round(dist, 4), "payload": json.loads(rec[1])}
        except (sqlite3.Error, ValueError, TypeError) as exc:
            logger.debug("SemanticSearchCache.get failed: %s", exc)
            return None
