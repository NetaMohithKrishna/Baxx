"""Lightweight SQLite FTS5 tool schema index for fast top-K & category-filtered discovery.

Keeps LLM routing prompts tiny even when dozens or hundreds of MCP tools are installed.
Zero external dependencies (stdlib sqlite3 + FTS5 with LIKE fallback).
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

_TOKEN_RE = re.compile(r"[a-z0-9_]+")

_CATEGORY_MAP = {
    "memory_save": "memory",
    "memory_recall": "memory",
    "memory_delete": "memory",
    "web_search": "search",
    "run_coding_task": "coding",
    "math_calc": "math",
    "date_time": "date",
    "provenance": "meta",
}


def infer_tool_category(name: str, description: str = "") -> str:
    low = str(name or "").lower()
    if low in _CATEGORY_MAP:
        return _CATEGORY_MAP[low]
    if low.startswith("mcp__"):
        parts = low.split("__")
        if len(parts) >= 2 and parts[1]:
            return parts[1]
    dlow = str(description or "").lower()
    for cat, kw in (("math", "math"), ("search", "search"), ("coding", "file"), ("memory", "memory")):
        if kw in dlow:
            return cat
    return "general"


class ToolIndex:
    """In-memory SQLite FTS5 index over OpenAI/MCP tool schema dicts."""

    def __init__(self) -> None:
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._has_fts = False
        self._conn.execute(
            """
            CREATE TABLE tool_index (
                name TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                schema_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        try:
            self._conn.execute(
                "CREATE VIRTUAL TABLE tool_fts USING fts5(name, category, description)"
            )
            self._has_fts = True
        except sqlite3.OperationalError:
            self._has_fts = False
        self._conn.commit()

    def sync_schemas(self, schemas: list[dict[str, Any]]) -> int:
        """Replace indexed tools with the latest list from `build_tool_schemas(baxx)`."""
        self._conn.execute("DELETE FROM tool_index")
        if self._has_fts:
            self._conn.execute("DELETE FROM tool_fts")
        count = 0
        for s in schemas or []:
            fn = (s or {}).get("function") or {}
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            desc = str(fn.get("description") or "").strip()
            cat = infer_tool_category(name, desc)
            self._conn.execute(
                "INSERT OR REPLACE INTO tool_index(name, category, description, schema_json, enabled) VALUES (?, ?, ?, ?, 1)",
                (name, cat, desc, json.dumps(s)),
            )
            if self._has_fts:
                self._conn.execute(
                    "INSERT INTO tool_fts(name, category, description) VALUES (?, ?, ?)",
                    (name, cat, desc),
                )
            count += 1
        self._conn.commit()
        return count

    def search_top_k(self, query: str, *, k: int = 8, category: str | None = None) -> list[dict[str, Any]]:
        """Return up to `k` matching tool schemas ranked by FTS5 relevance (falling back to all enabled)."""
        k = max(1, int(k))
        tokens = [t for t in _TOKEN_RE.findall(str(query or "").lower()) if len(t) >= 2]
        selected: list[str] = []

        if self._has_fts and tokens:
            match_expr = " OR ".join(f"{t}*" for t in tokens[:8])
            if category:
                rows = self._conn.execute(
                    "SELECT t.schema_json FROM tool_fts f JOIN tool_index t ON f.name = t.name "
                    "WHERE tool_fts MATCH ? AND t.category = ? AND t.enabled = 1 ORDER BY bm25(tool_fts) LIMIT ?",
                    (match_expr, category, k),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT t.schema_json FROM tool_fts f JOIN tool_index t ON f.name = t.name "
                    "WHERE tool_fts MATCH ? AND t.enabled = 1 ORDER BY bm25(tool_fts) LIMIT ?",
                    (match_expr, k),
                ).fetchall()
            selected = [r[0] for r in rows]

        if len(selected) < k:
            existing_names = {json.loads(s)["function"]["name"] for s in selected}
            if category:
                fallback = self._conn.execute(
                    "SELECT name, schema_json FROM tool_index WHERE category = ? AND enabled = 1 LIMIT ?",
                    (category, k),
                ).fetchall()
            else:
                fallback = self._conn.execute(
                    "SELECT name, schema_json FROM tool_index WHERE enabled = 1 LIMIT ?",
                    (k * 2,),
                ).fetchall()
            for name, sj in fallback:
                if name not in existing_names:
                    selected.append(sj)
                    existing_names.add(name)
                if len(selected) >= k:
                    break

        return [json.loads(s) for s in selected[:k]]

    def close(self) -> None:
        self._conn.close()
