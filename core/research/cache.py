from __future__ import annotations

import sqlite3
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

        return [
            SearchResult(
                title=row[0],
                url=row[1],
                snippet=row[2],
                source=row[3],
                fetched_at=row[4],
            )
            for row in rows
        ]
