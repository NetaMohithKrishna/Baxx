"""Optional sqlite-vec KNN helper for Baxx's local SQLite RAG store.

All functions fail closed gracefully (returning False / empty list) when
`sqlite_vec` is not installed or cannot be loaded into SQLite.
"""

from __future__ import annotations

import logging
import sqlite3
import struct
from typing import Sequence

logger = logging.getLogger(__name__)

DEFAULT_VEC_DIM = 384  # all-MiniLM-L6-v2
VEC_TABLE = "chunks_vec"


def sqlite_vec_available() -> bool:
    """Return True if the `sqlite_vec` Python package is importable."""
    try:
        import sqlite_vec  # type: ignore # noqa: F401
        return True
    except ImportError:
        return False


def _serialize_f32(vector: Sequence[float]) -> bytes:
    return struct.pack(f"{len(vector)}f", *vector)


def load_sqlite_vec(conn: sqlite3.Connection) -> bool:
    """Load the sqlite-vec extension onto `conn`. Returns True on success."""
    try:
        import sqlite_vec  # type: ignore
        conn.enable_load_extension(True)
        try:
            sqlite_vec.load(conn)
        finally:
            try:
                conn.enable_load_extension(False)
            except (sqlite3.Error, AttributeError):
                pass
        return True
    except (ImportError, sqlite3.Error, AttributeError, OSError) as exc:
        logger.debug("sqlite-vec unavailable on connection: %s", exc)
        return False


def ensure_vec_table(conn: sqlite3.Connection, dim: int = DEFAULT_VEC_DIM) -> bool:
    """Create the `chunks_vec` vec0 virtual table if sqlite-vec is loaded."""
    if not load_sqlite_vec(conn):
        return False
    try:
        conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {VEC_TABLE} "
            f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding float[{int(dim)}])"
        )
        return True
    except sqlite3.Error as exc:
        logger.debug("Could not initialize %s: %s", VEC_TABLE, exc)
        return False


def upsert_chunk_vec(conn: sqlite3.Connection, chunk_id: int, embedding: Sequence[float]) -> bool:
    """Insert or replace a chunk embedding in `chunks_vec`."""
    try:
        blob = _serialize_f32(embedding)
        conn.execute(f"DELETE FROM {VEC_TABLE} WHERE chunk_id = ?", (int(chunk_id),))
        conn.execute(
            f"INSERT INTO {VEC_TABLE} (chunk_id, embedding) VALUES (?, ?)",
            (int(chunk_id), blob),
        )
        return True
    except sqlite3.Error as exc:
        logger.debug("sqlite-vec upsert skipped for chunk %s: %s", chunk_id, exc)
        return False


def delete_chunk_vecs(conn: sqlite3.Connection, chunk_ids: Sequence[int]) -> int:
    """Delete vector rows for the given chunk IDs."""
    ids = [int(cid) for cid in chunk_ids]
    if not ids:
        return 0
    try:
        conn.executemany(
            f"DELETE FROM {VEC_TABLE} WHERE chunk_id = ?",
            [(cid,) for cid in ids],
        )
        return len(ids)
    except sqlite3.Error as exc:
        logger.debug("sqlite-vec delete skipped: %s", exc)
        return 0


def query_vec_knn(
    conn: sqlite3.Connection,
    query_embedding: Sequence[float],
    k: int = 8,
) -> list[tuple[int, float]]:
    """Return up to `k` `(chunk_id, distance)` pairs ordered closest-first."""
    if not query_embedding or k <= 0:
        return []
    try:
        blob = _serialize_f32(query_embedding)
        rows = conn.execute(
            f"""
            SELECT chunk_id, distance
            FROM {VEC_TABLE}
            WHERE embedding MATCH ? AND k = ?
            ORDER BY distance ASC
            """,
            (blob, int(k)),
        ).fetchall()
        return [(int(cid), float(dist)) for cid, dist in rows]
    except sqlite3.Error as exc:
        logger.debug("sqlite-vec KNN query skipped: %s", exc)
        return []
