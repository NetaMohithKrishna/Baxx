"""Confined SQLite database MCP server (strictly scoped to BAXX_DB_DIR or data/databases)."""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

try:
    from ._rpc import StdioMCPServer
except ImportError:  # pragma: no cover - direct script launch inside sandbox
    from _rpc import StdioMCPServer

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_DB_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,60}(\.db)?$")
_ALLOWED_COL_TYPES = {"INTEGER", "TEXT", "REAL", "BLOB", "NUMERIC"}
_ALLOWED_CONSTRAINTS = {"PRIMARY KEY", "NOT NULL", "UNIQUE", "AUTOINCREMENT"}
_BLOCKED_SQL_RE = re.compile(
    r"\b(ATTACH|DETACH|PRAGMA|VACUUM|LOAD_EXTENSION|SQLITE_MASTER|SQLITE_TEMP_MASTER)\b",
    re.IGNORECASE,
)


def get_db_root() -> Path:
    env_dir = os.environ.get("BAXX_DB_DIR", "").strip()
    root = Path(env_dir) if env_dir else (Path(__file__).resolve().parents[2] / "data" / "databases")
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root.resolve()


def _resolve_db_path(db_name: str, *, must_exist: bool = False) -> Path:
    clean = (db_name or "").strip()
    if not _DB_NAME_RE.match(clean):
        raise ValueError("Invalid database name. Use letters, digits, '_' or '-' (optional .db suffix).")
    if not clean.endswith(".db"):
        clean = f"{clean}.db"
    root = get_db_root()
    target = (root / clean).resolve()
    if not target.is_relative_to(root) or target.parent != root:
        raise ValueError("Database path escapes confined databases directory.")
    if must_exist and not target.exists():
        raise ValueError(f"Database '{clean}' does not exist.")
    return target


def _validate_ident(name: str, kind: str = "identifier") -> str:
    clean = (name or "").strip()
    if not _IDENT_RE.match(clean):
        raise ValueError(f"Invalid SQL {kind}: {clean!r}")
    return clean


def _open_conn(db_path: Path) -> sqlite3.Connection:
    is_new = not db_path.exists()
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    if is_new:
        try:
            db_path.chmod(0o600)
        except OSError:
            pass
    return conn


def tool_list_databases(_args: dict[str, Any]) -> dict[str, Any]:
    root = get_db_root()
    dbs: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.db")):
        if not path.is_file():
            continue
        tables = 0
        with _open_conn(path) as conn:
            rows = conn.execute(
                "SELECT count(*) AS cnt FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()
            tables = int(rows["cnt"]) if rows else 0
        dbs.append({"name": path.name, "size_bytes": path.stat().st_size, "tables": tables})
    return {"database_dir": str(root), "databases": dbs}


def tool_create_table(args: dict[str, Any]) -> dict[str, Any]:
    db_path = _resolve_db_path(str(args.get("db_name") or ""))
    table = _validate_ident(str(args.get("table") or ""), "table")
    cols_raw = args.get("columns")
    if not isinstance(cols_raw, list) or not cols_raw:
        raise ValueError("'columns' must be a non-empty list of {name, type, constraints}.")
    if len(cols_raw) > 40:
        raise ValueError("Maximum 40 columns supported per table.")

    col_defs: list[str] = []
    for item in cols_raw:
        if not isinstance(item, dict):
            raise ValueError("Each column definition must be an object.")
        cname = _validate_ident(str(item.get("name") or ""), "column")
        ctype = str(item.get("type") or "TEXT").strip().upper()
        if ctype not in _ALLOWED_COL_TYPES:
            raise ValueError(f"Unsupported column type {ctype!r}. Allowed: {sorted(_ALLOWED_COL_TYPES)}")
        parts = [f'"{cname}"', ctype]
        raw_cons = item.get("constraints") or []
        if isinstance(raw_cons, str):
            raw_cons = [raw_cons]
        for c in raw_cons:
            cu = str(c).strip().upper()
            if cu not in _ALLOWED_CONSTRAINTS:
                raise ValueError(f"Unsupported constraint {cu!r}.")
            parts.append(cu)
        col_defs.append(" ".join(parts))

    if_not_exists = bool(args.get("if_not_exists", True))
    clause = "IF NOT EXISTS " if if_not_exists else ""
    sql = f'CREATE TABLE {clause}"{table}" ({", ".join(col_defs)})'
    with _open_conn(db_path) as conn:
        conn.execute(sql)
        conn.commit()
    return {"db_name": db_path.name, "table": table, "created": True}


def tool_list_tables(args: dict[str, Any]) -> dict[str, Any]:
    db_path = _resolve_db_path(str(args.get("db_name") or ""), must_exist=True)
    with _open_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    return {"db_name": db_path.name, "tables": [r["name"] for r in rows]}


def tool_describe_table(args: dict[str, Any]) -> dict[str, Any]:
    db_path = _resolve_db_path(str(args.get("db_name") or ""), must_exist=True)
    table = _validate_ident(str(args.get("table") or ""), "table")
    with _open_conn(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            raise ValueError(f"Table '{table}' not found in '{db_path.name}'.")
        cols = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        cnt_row = conn.execute(f'SELECT count(*) AS cnt FROM "{table}"').fetchone()
    return {
        "db_name": db_path.name,
        "table": table,
        "row_count": int(cnt_row["cnt"]) if cnt_row else 0,
        "columns": [
            {
                "name": c["name"],
                "type": c["type"],
                "notnull": bool(c["notnull"]),
                "pk": bool(c["pk"]),
                "default": c["dflt_value"],
            }
            for c in cols
        ],
    }


def tool_insert_rows(args: dict[str, Any]) -> dict[str, Any]:
    db_path = _resolve_db_path(str(args.get("db_name") or ""), must_exist=True)
    table = _validate_ident(str(args.get("table") or ""), "table")
    rows = args.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("'rows' must be a non-empty list of JSON objects.")
    if len(rows) > 500:
        raise ValueError("Maximum 500 rows per insert_rows call.")

    first = rows[0]
    if not isinstance(first, dict) or not first:
        raise ValueError("Each row must be a non-empty object mapping column -> value.")
    columns = [_validate_ident(str(k), "column") for k in first.keys()]

    with _open_conn(db_path) as conn:
        info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        if not info:
            raise ValueError(f"Table '{table}' does not exist in '{db_path.name}'.")
        known_cols = {c["name"] for c in info}
        unknown = [c for c in columns if c not in known_cols]
        if unknown:
            raise ValueError(f"Unknown column(s) for '{table}': {', '.join(unknown)}")

        col_list = ", ".join(f'"{c}"' for c in columns)
        placeholders = ", ".join("?" for _ in columns)
        sql = f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders})'

        values_batch: list[tuple[Any, ...]] = []
        for idx, row in enumerate(rows):
            if not isinstance(row, dict) or set(row.keys()) != set(first.keys()):
                raise ValueError(f"Row {idx} keys do not match first row columns {columns}.")
            values_batch.append(tuple(row[c] for c in columns))

        cur = conn.executemany(sql, values_batch)
        conn.commit()
        last_id = cur.lastrowid

    return {
        "db_name": db_path.name,
        "table": table,
        "inserted_count": len(values_batch),
        "lastrowid": last_id,
    }


def _validate_single_sql(raw: str) -> str:
    sql = (raw or "").strip()
    if not sql:
        raise ValueError("SQL query cannot be empty.")
    if sql.endswith(";"):
        sql = sql[:-1].strip()
    if ";" in sql:
        raise ValueError("Multiple SQL statements are not allowed.")
    if "--" in sql or "/*" in sql:
        raise ValueError("SQL comments are not allowed.")
    if _BLOCKED_SQL_RE.search(sql):
        raise ValueError("Statement uses a restricted SQL keyword (ATTACH/PRAGMA/etc.).")
    first_word = sql.split(None, 1)[0].upper()
    if first_word not in {"SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "CREATE", "EXPLAIN"}:
        raise ValueError(f"Unsupported SQL statement type: {first_word!r}")
    return sql


def tool_query_sql(args: dict[str, Any]) -> dict[str, Any]:
    db_path = _resolve_db_path(str(args.get("db_name") or ""), must_exist=True)
    sql = _validate_single_sql(str(args.get("sql") or ""))
    params = args.get("params") or []
    if not isinstance(params, list):
        raise ValueError("'params' must be a list of positional values.")
    max_rows = min(max(int(args.get("max_rows", 100)), 1), 500)

    with _open_conn(db_path) as conn:
        cur = conn.execute(sql, tuple(params))
        if cur.description is not None:
            columns = [col[0] for col in cur.description]
            fetched = cur.fetchmany(max_rows + 1)
            truncated = len(fetched) > max_rows
            rows = [dict(zip(columns, tuple(r))) for r in fetched[:max_rows]]
            return {
                "db_name": db_path.name,
                "columns": columns,
                "rows": rows,
                "count": len(rows),
                "truncated": truncated,
            }
        conn.commit()
        return {
            "db_name": db_path.name,
            "rowcount": cur.rowcount,
            "lastrowid": cur.lastrowid,
        }


def build_server() -> StdioMCPServer:
    server = StdioMCPServer("baxx-sqlite-db", "1.0.0")
    server.register(
        name="list_databases",
        description="List SQLite databases stored inside Baxx's confined data/databases directory.",
        input_schema={"type": "object", "properties": {}},
        handler=tool_list_databases,
    )
    server.register(
        name="create_table",
        description="Create a SQLite table with validated columns and types inside a database.",
        input_schema={
            "type": "object",
            "properties": {
                "db_name": {"type": "string"},
                "table": {"type": "string"},
                "columns": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": ["INTEGER", "TEXT", "REAL", "BLOB", "NUMERIC"]},
                            "constraints": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["name", "type"],
                    },
                },
                "if_not_exists": {"type": "boolean", "default": True},
            },
            "required": ["db_name", "table", "columns"],
        },
        handler=tool_create_table,
    )
    server.register(
        name="list_tables",
        description="List tables inside a confined SQLite database.",
        input_schema={
            "type": "object",
            "properties": {"db_name": {"type": "string"}},
            "required": ["db_name"],
        },
        handler=tool_list_tables,
    )
    server.register(
        name="describe_table",
        description="Show column schema and row count for a table.",
        input_schema={
            "type": "object",
            "properties": {
                "db_name": {"type": "string"},
                "table": {"type": "string"},
            },
            "required": ["db_name", "table"],
        },
        handler=tool_describe_table,
    )
    server.register(
        name="insert_rows",
        description="Safely insert rows into a SQLite table using parameterized queries.",
        input_schema={
            "type": "object",
            "properties": {
                "db_name": {"type": "string"},
                "table": {"type": "string"},
                "rows": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["db_name", "table", "rows"],
        },
        handler=tool_insert_rows,
    )
    server.register(
        name="query_sql",
        description="Execute one parameterized SQL query (SELECT, WITH, INSERT, UPDATE, DELETE, CREATE).",
        input_schema={
            "type": "object",
            "properties": {
                "db_name": {"type": "string"},
                "sql": {"type": "string"},
                "params": {"type": "array", "default": []},
                "max_rows": {"type": "integer", "default": 100, "maximum": 500},
            },
            "required": ["db_name", "sql"],
        },
        handler=tool_query_sql,
    )
    return server


if __name__ == "__main__":
    sys.exit(build_server().serve_forever())
