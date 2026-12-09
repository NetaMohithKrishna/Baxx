from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .types import SearchResult


class ResearchCache:
    def __init__(
        self,
        path: str | Path,
    ):
        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._initialize()

    def _connect(self):
        return sqlite3.connect(
            self.path
        )

    def _initialize(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    snippet TEXT NOT NULL,
                    source TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_search_query
                ON search_results(query)
                """
            )

            conn.commit()

    def save(
        self,
        query: str,
        results: list[SearchResult],
    ):
        with self._connect() as conn:
            for result in results:
                conn.execute(
                    """
                    INSERT INTO search_results (
                        query,
                        title,
                        url,
                        snippet,
                        source,
                        fetched_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        query,
                        result.title,
                        result.url,
                        result.snippet,
                        result.source,
                        result.fetched_at,
                    ),
                )

            conn.commit()

    def get(
        self,
        query: str,
        limit: int = 5,
        max_age_seconds: float | None = 86400.0,
    ) -> list[SearchResult]:

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    title,
                    url,
                    snippet,
                    source,
                    fetched_at
                FROM search_results
                WHERE query = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (query, limit),
            ).fetchall()

        now = datetime.now(timezone.utc)
        fresh: list[SearchResult] = []
        for row in rows:
            fetched_raw = str(row[4] or "").strip()
            if max_age_seconds is not None and max_age_seconds >= 0 and fetched_raw:
                try:
                    dt = datetime.fromisoformat(fetched_raw.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if (now - dt).total_seconds() > max_age_seconds:
                        continue
                except ValueError:
                    pass
            fresh.append(
                SearchResult(
                    title=row[0],
                    url=row[1],
                    snippet=row[2],
                    source=row[3],
                    fetched_at=row[4],
                )
            )
        return fresh
