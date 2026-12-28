"""MCP tool routing & deterministic fast-path matching for Baxx."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json as _json
import re
from pathlib import Path
from typing import Any


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """Extract the first valid JSON dict from raw LLM output (supports markdown fences)."""
    txt = str(raw or "").strip()
    if not txt:
        return None
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", txt, flags=re.IGNORECASE | re.DOTALL)
    if fence:
        try:
            obj = _json.loads(fence.group(1))
            if isinstance(obj, dict):
                return obj
        except _json.JSONDecodeError:
            pass
    start = txt.find("{")
    end = txt.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = _json.loads(txt[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except _json.JSONDecodeError:
        return None


def validate_tool_arguments(
    input_schema: dict[str, Any] | None,
    arguments: dict[str, Any] | None,
) -> tuple[bool, dict[str, Any], str]:
    """Validate and coerce tool call arguments against an MCP JSON schema."""
    args = {k: v for k, v in (arguments or {}).items() if v is not None and v != ""}
    schema = input_schema if isinstance(input_schema, dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = [str(r) for r in (schema.get("required") or []) if str(r).strip()]

    for req_key in required:
        if req_key not in args:
            return False, {}, f"Missing required argument '{req_key}'."

    if not props:
        return True, args, ""

    cleaned: dict[str, Any] = {}
    for k, v in args.items():
        if k not in props:
            if schema.get("additionalProperties", True) is False:
                continue
            cleaned[k] = v
            continue
        pspec = props.get(k) if isinstance(props.get(k), dict) else {}
        expected = pspec.get("type")
        if expected == "integer" and isinstance(v, str) and re.fullmatch(r"-?\d+", v.strip()):
            cleaned[k] = int(v.strip())
        elif expected == "number" and isinstance(v, str):
            try:
                cleaned[k] = float(v.strip())
            except ValueError:
                return False, {}, f"Argument '{k}' must be a number."
        elif expected == "boolean" and isinstance(v, str):
            low = v.strip().lower()
            if low in ("true", "1", "yes"):
                cleaned[k] = True
            elif low in ("false", "0", "no"):
                cleaned[k] = False
            else:
                return False, {}, f"Argument '{k}' must be a boolean."
        elif expected == "string" and not isinstance(v, str):
            cleaned[k] = str(v)
        else:
            cleaned[k] = v

    return True, cleaned, ""


def try_explicit_mcp(baxx: Any, user_input: str) -> tuple[bool, str, str]:
    """Handle explicit 'use mcp <server> <tool> [json]' or 'call mcp ...' prompts."""
    mgr = getattr(baxx, "mcp_manager", None)
    if not mgr:
        return False, "", ""

    m = re.match(
        r"^\s*(?:use|call|run)\s+mcp(?:\s+tool)?\s+([A-Za-z0-9_.:-]+)(?:\s+([A-Za-z0-9_.-]+))?(?:\s+(\{.*\}))?\s*$",
        user_input or "",
        flags=re.IGNORECASE,
    )
    if not m:
        return False, "", ""

    first, second, raw_json = m.group(1), m.group(2), m.group(3)
    if second:
        server_name, tool_name = first, second
    else:
        spec = mgr.resolve_tool(first)
        if spec is None:
            return True, f"MCP tool {first!r} not found. Run '/mcp tools' to list available tools.", "mcp"
        server_name, tool_name = spec.server_name, spec.name

    args_dict: dict[str, Any] = {}
    if raw_json:
        try:
            parsed = _json.loads(raw_json)
            if isinstance(parsed, dict):
                args_dict = parsed
        except _json.JSONDecodeError as exc:
            return True, f"Invalid JSON arguments for MCP tool: {exc}", f"mcp:{server_name}"

    if callable(getattr(mgr, "call_tool_result", None)):
        tres = mgr.call_tool_result(
            server_name,
            tool_name,
            args_dict,
            tool_gate=getattr(baxx, "tool_gate", None),
            integration_manager=getattr(baxx, "integration_manager", None),
        )
        if tres.ok:
            res_data = tres.data
            out = getattr(res_data, "text", str(res_data or ""))
        else:
            out = f"MCP tool error ({tres.code}, gate={tres.gate_decision or 'n/a'}, retryable={tres.retryable}): {tres.error}"
    else:
        res = mgr.call_tool(
            server_name,
            tool_name,
            args_dict,
            tool_gate=getattr(baxx, "tool_gate", None),
            integration_manager=getattr(baxx, "integration_manager", None),
        )
        out = res.text if res.ok else f"MCP tool error: {res.error}"
    return True, out or "(done)", f"mcp:{server_name}"


def match_builtin_mcp_intent(
    user_input: str,
    mgr: Any,
    im: Any,
    cr: Any,
    pol: Any,
) -> Any:
    """Fast deterministic matching for clear math_solver / sqlite_db / code_intel prompts.

    Skips an extra 7B selector call on local SLMs for common structured requests.
    """
    q = (user_input or "").strip()
    if not q or len(q) > 260:
        return None

    def _can(srv: str, tool: str) -> bool:
        if not mgr._is_server_in_cycle(srv, integration_manager=im, capability_registry=cr, permission_policy=pol):
            return False
        if mgr.resolve_tool(f"{srv}:{tool}") is None:
            return False
        return True

    from core.mcp.math_format import is_clean_math_arg as _clean_m
    m_eq = re.match(
        r"^(?:solve|find\s+roots?\s+of)\s+(?:(?:the\s+)?equations?(?:\s+for\s+[A-Za-z_]\w*)?(?:\s*:)?\s+)?(.+=.+)$",
        q, flags=re.IGNORECASE,
    )
    if m_eq and _can("math_solver", "solve_equation") and _clean_m(m_eq.group(1)):
        return ("math_solver", "solve_equation", {"equation": m_eq.group(1).strip()})

    m_diff = re.match(r"^(?:differentiate|find\s+(?:the\s+)?derivative\s+of|derivative\s+of)\s+(.+)$", q, flags=re.IGNORECASE)
    if m_diff and _can("math_solver", "differentiate") and _clean_m(m_diff.group(1)):
        return ("math_solver", "differentiate", {"expression": m_diff.group(1).strip()})

    m_int_b = re.match(r"^(?:integrate|find\s+(?:the\s+)?integral\s+of|integral\s+of)\s+(.+?)\s+from\s+([^\s]+)\s+to\s+([^\s]+)$", q, flags=re.IGNORECASE)
    if m_int_b and _can("math_solver", "integrate_expr"):
        return ("math_solver", "integrate_expr", {"expression": m_int_b.group(1).strip(), "lower": m_int_b.group(2).strip(), "upper": m_int_b.group(3).strip()})

    m_int = re.match(r"^(?:integrate|find\s+(?:the\s+)?integral\s+of|integral\s+of)\s+(.+)$", q, flags=re.IGNORECASE)
    if m_int and _can("math_solver", "integrate_expr") and _clean_m(m_int.group(1)):
        return ("math_solver", "integrate_expr", {"expression": m_int.group(1).strip()})

    m_simp = re.match(r"^(simplify|expand|factor)\s+(.+)$", q, flags=re.IGNORECASE)
    if m_simp and _can("math_solver", "simplify_expr") and _clean_m(m_simp.group(2)):
        return ("math_solver", "simplify_expr", {"expression": m_simp.group(2).strip(), "mode": m_simp.group(1).lower()})

    if re.match(r"^(?:list|show)\s+(?:all\s+)?(?:databases|dbs)(?:\s+in\s+.+)?$", q, flags=re.IGNORECASE) and _can("sqlite_db", "list_databases"):
        return ("sqlite_db", "list_databases", {})

    m_tbl = re.match(r"^(?:list|show)\s+tables\s+(?:in|of|from)\s+([A-Za-z0-9_-]+(?:\.db)?)$", q, flags=re.IGNORECASE)
    if m_tbl and _can("sqlite_db", "list_tables"):
        return ("sqlite_db", "list_tables", {"db_name": m_tbl.group(1)})

    m_desc = re.match(r"^describe\s+table\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:in|of|from)\s+([A-Za-z0-9_-]+(?:\.db)?)$", q, flags=re.IGNORECASE)
    if m_desc and _can("sqlite_db", "describe_table"):
        return ("sqlite_db", "describe_table", {"db_name": m_desc.group(2), "table": m_desc.group(1)})

    m_qall = re.match(
        r"^(?:query|show|select|get|fetch)\s+(?:all\s+rows\s+|\*\s+)?from\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:in|of|from)\s+([A-Za-z0-9_-]+(?:\.db)?)$",
        q,
        flags=re.IGNORECASE,
    )
    if m_qall and _can("sqlite_db", "query_sql"):
        tbl_name, db_name = m_qall.group(1), m_qall.group(2)
        return ("sqlite_db", "query_sql", {"db_name": db_name, "sql": f'SELECT * FROM "{tbl_name}"'})

    def _parse_sql_cols(cols_str: str) -> list[dict]:
        cols_spec_out: list[dict] = []
        for part in cols_str.split(","):
            tokens = part.strip().split()
            if not tokens or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", tokens[0]):
                continue
            cname = tokens[0]
            rest_up = " ".join(tokens[1:]).upper()
            ctype = "TEXT"
            for cand_t in ("INTEGER", "INT", "TEXT", "REAL", "FLOAT", "BLOB", "NUMERIC"):
                if re.search(rf"\b{cand_t}\b", rest_up):
                    ctype = "INTEGER" if cand_t == "INT" else ("REAL" if cand_t == "FLOAT" else cand_t)
                    break
            cons: list[str] = []
            if "PRIMARY KEY" in rest_up:
                cons.append("PRIMARY KEY")
            if "NOT NULL" in rest_up:
                cons.append("NOT NULL")
            if "UNIQUE" in rest_up:
                cons.append("UNIQUE")
            cols_spec_out.append({"name": cname, "type": ctype, "constraints": cons})
        return cols_spec_out

    def _build_sample_rows(cols_spec: list[dict], n_rows: int) -> list[dict]:
        n_rows = min(max(n_rows, 1), 10)
        has_non_pk = any("PRIMARY KEY" not in c["constraints"] for c in cols_spec)
        rows_payload: list[dict] = []
        for idx in range(1, n_rows + 1):
            row_obj: dict = {}
            for col in cols_spec:
                if col["type"] == "INTEGER" and "PRIMARY KEY" in col["constraints"] and has_non_pk:
                    continue
                if col["type"] == "INTEGER":
                    row_obj[col["name"]] = idx if col["name"].lower() == "id" else (idx % 2)
                elif col["type"] in ("REAL", "NUMERIC"):
                    row_obj[col["name"]] = float(idx)
                else:
                    row_obj[col["name"]] = f"{col['name'].title()} {idx}"
            rows_payload.append(row_obj)
        return rows_payload

    # Pattern A: SQL DDL + optional insert + optional chained select (`create table metrics(id INTEGER, name TEXT) in qa.db and insert 2 rows -> select all from metrics in qa.db`)
    m_ct_sql = re.match(
        r"^create\s+(?:a\s+)?table\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^()]+)\)\s+(?:in|of|into)\s+([A-Za-z0-9_-]+(?:\.db)?)"
        r"(?:\s+and\s+insert\s+(\d+)\s+(?:sample\s+)?rows?)?"
        r"(?:\s*(?:->|;|and\s+then)\s*(select|query|show|get|fetch)\s+(?:all\s+(?:rows\s+)?|\*\s+)?from\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(?:in|of|from)\s+([A-Za-z0-9_-]+(?:\.db)?))?)?$",
        q,
        flags=re.IGNORECASE,
    )
    if m_ct_sql and _can("sqlite_db", "create_table"):
        tbl_name, cols_raw, db_name = m_ct_sql.group(1), m_ct_sql.group(2), m_ct_sql.group(3)
        ins_cnt_raw = m_ct_sql.group(4)
        sel_kw, sel_tbl, sel_db = m_ct_sql.group(5), m_ct_sql.group(6), m_ct_sql.group(7)
        cols_spec = _parse_sql_cols(cols_raw)
        if cols_spec:
            actions: list[tuple] = [
                ("sqlite_db", "create_table", {"db_name": db_name, "table": tbl_name, "columns": cols_spec})
            ]
            if ins_cnt_raw and _can("sqlite_db", "insert_rows"):
                actions.append(("sqlite_db", "insert_rows", {"db_name": db_name, "table": tbl_name, "rows": _build_sample_rows(cols_spec, int(ins_cnt_raw))}))
            if sel_kw and _can("sqlite_db", "query_sql"):
                target_tbl = sel_tbl or tbl_name
                target_db = sel_db or db_name
                actions.append(("sqlite_db", "query_sql", {"db_name": target_db, "sql": f'SELECT * FROM "{target_tbl}"'}))
            return actions if len(actions) > 1 else actions[0]

    m_ct = re.match(
        r"^create\s+(?:a\s+)?table\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+([A-Za-z0-9_-]+(?:\.db)?)\s+with\s+(.+?)(?:\s+and\s+insert\s+(\d+)\s+(?:sample\s+)?rows?)?$",
        q,
        flags=re.IGNORECASE,
    )
    if m_ct and _can("sqlite_db", "create_table"):
        tbl_name, db_name, cols_raw, ins_cnt_raw = m_ct.group(1), m_ct.group(2), m_ct.group(3), m_ct.group(4)
        cols_spec = _parse_sql_cols(cols_raw)
        if cols_spec:
            actions = [
                ("sqlite_db", "create_table", {"db_name": db_name, "table": tbl_name, "columns": cols_spec})
            ]
            if ins_cnt_raw and _can("sqlite_db", "insert_rows"):
                actions.append(("sqlite_db", "insert_rows", {"db_name": db_name, "table": tbl_name, "rows": _build_sample_rows(cols_spec, int(ins_cnt_raw))}))
            return actions if len(actions) > 1 else actions[0]

    m_art = re.match(
        r"^(?:draw|make|create|generate|render|print)\s+(?:an?\s+)?ascii(?:\s+art)?\s+(?:banner|text|art|logo|title)\s+(?:for|of|saying)\s+(?:(?:the\s+)?(?:word|text|string|phrase)\s+)?[\"']?([A-Za-z0-9 _.-]{1,40})[\"']?$",
        q,
        flags=re.IGNORECASE,
    )
    if m_art and _can("ascii_art", "text2art"):
        return ("ascii_art", "text2art", {"text": m_art.group(1).strip()})

    m_git_sym = re.match(
        r"^(?:show\s+)?git\s+(?:summary|status|log)\s+and\s+(?:inspect\s+)?symbols\s+in\s+([A-Za-z0-9_./-]+)$",
        q,
        flags=re.IGNORECASE,
    )
    if m_git_sym and _can("code_intel", "git_summary") and _can("code_intel", "inspect_symbols"):
        return [
            ("code_intel", "git_summary", {"limit": 10}),
            ("code_intel", "inspect_symbols", {"path": m_git_sym.group(1)}),
        ]

    m_db_tbl = re.match(
        r"^(?:list|show)\s+(?:all\s+)?(?:databases|dbs)\s+and\s+(?:list\s+)?tables(?:\s+(?:in|of|from)\s+([A-Za-z0-9_./-]+))?$",
        q,
        flags=re.IGNORECASE,
    )
    if m_db_tbl and _can("sqlite_db", "list_databases"):
        raw_target = (m_db_tbl.group(1) or "").strip()
        db_cand = Path(raw_target).name if raw_target.lower().endswith(".db") else "workspace.db"
        actions_db: list[tuple] = [("sqlite_db", "list_databases", {})]
        if _can("sqlite_db", "list_tables"):
            sql_cfg = mgr.get_server("sqlite_db") if hasattr(mgr, "get_server") else None
            db_dir_cfg = ((getattr(sql_cfg, "env", None) or {}).get("BAXX_DB_DIR") or "").strip()
            from core.paths import DATABASES_DIR

            db_root = Path(db_dir_cfg) if db_dir_cfg else DATABASES_DIR
            if raw_target.lower().endswith(".db") or (db_root / db_cand).is_file():
                actions_db.append(("sqlite_db", "list_tables", {"db_name": db_cand}))
        return actions_db if len(actions_db) > 1 else actions_db[0]

    if re.match(r"^(?:show\s+)?git\s+(?:summary|status|log)$", q, flags=re.IGNORECASE) and _can("code_intel", "git_summary"):
        return ("code_intel", "git_summary", {"limit": 10})

    if re.match(r"^(?:repo\s+map|list\s+repo(?:\s+files)?)$", q, flags=re.IGNORECASE) and _can("code_intel", "repo_map"):
        return ("code_intel", "repo_map", {})

    m_sym = re.match(r"^(?:inspect\s+symbols\s+in|symbols\s+in)\s+([A-Za-z0-9_./-]+)$", q, flags=re.IGNORECASE)
    if m_sym and _can("code_intel", "inspect_symbols"):
        return ("code_intel", "inspect_symbols", {"path": m_sym.group(1)})

    m_srch = re.match(r"^search\s+code\s+(?:for\s+)?[\"']?([^\"']+)[\"']?$", q, flags=re.IGNORECASE)
    if m_srch and _can("code_intel", "search_code"):
        return ("code_intel", "search_code", {"pattern": m_srch.group(1).strip()})

    return None


from core.mcp.intent_tool_call import try_mcp_tool_call  # noqa: E402, F401
