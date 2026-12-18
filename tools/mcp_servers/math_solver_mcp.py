"""Symbolic mathematics MCP server powered by SymPy (zero eval/exec, offline stdio)."""

from __future__ import annotations

import re
import sys
from typing import Any

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)

try:
    from ._rpc import StdioMCPServer
except ImportError:  # pragma: no cover - direct script launch inside sandbox
    from _rpc import StdioMCPServer

_MAX_EXPR_LEN = 400
_ALLOWED_EXPR_RE = re.compile(r"^[A-Za-z0-9_+\-*/^().,=<> \t]+$")
_FORBIDDEN_WORDS = {"import", "lambda", "eval", "exec", "open", "getattr", "setattr", "globals", "locals"}
_TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)

_SAFE_SYMPY_LOCALS: dict[str, Any] = {
    "pi": sp.pi,
    "e": sp.E,
    "E": sp.E,
    "I": sp.I,
    "i": sp.I,
    "oo": sp.oo,
    "inf": sp.oo,
    "sin": sp.sin,
    "cos": sp.cos,
    "tan": sp.tan,
    "cot": sp.cot,
    "sec": sp.sec,
    "csc": sp.csc,
    "asin": sp.asin,
    "acos": sp.acos,
    "atan": sp.atan,
    "sinh": sp.sinh,
    "cosh": sp.cosh,
    "tanh": sp.tanh,
    "exp": sp.exp,
    "log": sp.log,
    "ln": sp.log,
    "sqrt": sp.sqrt,
    "abs": sp.Abs,
    "Abs": sp.Abs,
    "factorial": sp.factorial,
    "binomial": sp.binomial,
    "gamma": sp.gamma,
    "floor": sp.floor,
    "ceiling": sp.ceiling,
    "Mod": sp.Mod,
    "gcd": sp.gcd,
    "lcm": sp.lcm,
    "Sum": sp.Sum,
    "Product": sp.Product,
}


def _validate_text_expr(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise ValueError("Expression cannot be empty.")
    if len(text) > _MAX_EXPR_LEN:
        raise ValueError(f"Expression exceeds {_MAX_EXPR_LEN} character limit.")
    if "__" in text or not _ALLOWED_EXPR_RE.match(text):
        raise ValueError("Expression contains disallowed characters.")
    tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
    blocked = {t.lower() for t in tokens} & _FORBIDDEN_WORDS
    if blocked:
        raise ValueError(f"Disallowed keyword in expression: {', '.join(sorted(blocked))}")
    return text


def _build_local_dict(text: str) -> dict[str, Any]:
    local_dict = dict(_SAFE_SYMPY_LOCALS)
    for ident in set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)):
        if ident not in local_dict:
            local_dict[ident] = sp.Symbol(ident)
    return local_dict


def _parse_sympy_expr(raw: str) -> sp.Basic:
    text = _validate_text_expr(raw)
    local_dict = _build_local_dict(text)
    return parse_expr(text, local_dict=local_dict, transformations=_TRANSFORMS, evaluate=True)


def _strip_nl_equation_prefix(raw: str) -> str:
    txt = str(raw or "").strip()
    txt = re.sub(
        r"^(?:please\s+)?(?:(?:solve|find\s+roots?\s+of)\s+)?(?:(?:the\s+)?equations?(?:\s+for\s+[A-Za-z_]\w*)?(?:\s*:)?\s+)",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip()
    return txt


def _parse_equation_or_expr(raw: str) -> Any:
    text = _validate_text_expr(_strip_nl_equation_prefix(raw))
    if "=" in text and not any(op in text for op in ("<=", ">=", "==")):
        parts = text.split("=")
        if len(parts) != 2:
            raise ValueError("Equation must contain at most one '='.")
        lhs = _parse_sympy_expr(parts[0])
        rhs = _parse_sympy_expr(parts[1])
        return sp.Eq(lhs, rhs)
    if "==" in text:
        parts = text.split("==")
        if len(parts) != 2:
            raise ValueError("Equality must contain at most one '=='.")
        return sp.Eq(_parse_sympy_expr(parts[0]), _parse_sympy_expr(parts[1]))
    return _parse_sympy_expr(text)


def _parse_symbol(name: str, default: str = "x") -> sp.Symbol:
    clean = (name or default).strip()
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]{0,15}$", clean):
        raise ValueError(f"Invalid variable name: {clean!r}")
    return sp.Symbol(clean)


def _format_sympy(obj: Any) -> dict[str, Any]:
    return {"text": str(obj), "latex": sp.latex(obj)}


def _numeric_preview(obj: Any) -> Any:
    try:
        val = sp.N(obj, 12)
        return str(val)
    except (TypeError, ValueError, ArithmeticError):
        return None


def tool_solve_equation(args: dict[str, Any]) -> dict[str, Any]:
    equations_raw = args.get("equations")
    equation_raw = args.get("equation") or args.get("expression")
    raw_list: list[str]
    if isinstance(equations_raw, list) and equations_raw:
        raw_list = [str(item) for item in equations_raw]
    elif equation_raw is not None:
        raw_list = [str(equation_raw)]
    else:
        raise ValueError("Provide 'equation' (string) or 'equations' (list of strings).")

    parsed = [_parse_equation_or_expr(item) for item in raw_list]
    vars_raw = args.get("variables")
    if isinstance(vars_raw, list) and vars_raw:
        symbols = [_parse_symbol(str(v)) for v in vars_raw]
    elif args.get("variable"):
        symbols = [_parse_symbol(str(args["variable"]))]
    else:
        free = sorted(
            {sym for eq in parsed for sym in eq.free_symbols},
            key=lambda s: s.name,
        )
        symbols = free or [sp.Symbol("x")]

    if len(parsed) == 1 and len(symbols) == 1:
        sols = sp.solve(parsed[0], symbols[0], dict=True)
        if not sols:
            raw_sols = sp.solve(parsed[0], symbols[0])
            sol_items = [{"value": _format_sympy(s), "numeric": _numeric_preview(s)} for s in raw_sols]
        else:
            sol_items = [
                {
                    sym.name: {"value": _format_sympy(val), "numeric": _numeric_preview(val)}
                    for sym, val in sol.items()
                }
                for sol in sols
            ]
        return {
            "equations": [str(e) for e in parsed],
            "variables": [s.name for s in symbols],
            "solutions": sol_items,
            "count": len(sol_items),
        }

    sols = sp.solve(parsed, symbols, dict=True)
    formatted = [
        {
            sym.name: {"value": _format_sympy(val), "numeric": _numeric_preview(val)}
            for sym, val in sol.items()
        }
        for sol in sols
    ]
    return {
        "equations": [str(e) for e in parsed],
        "variables": [s.name for s in symbols],
        "solutions": formatted,
        "count": len(formatted),
    }


def tool_differentiate(args: dict[str, Any]) -> dict[str, Any]:
    expr = _parse_sympy_expr(str(args.get("expression") or ""))
    var = _parse_symbol(str(args.get("variable") or "x"))
    order = int(args.get("order", 1))
    if order < 1 or order > 10:
        raise ValueError("Derivative order must be between 1 and 10.")
    deriv = sp.simplify(sp.diff(expr, var, order))
    return {
        "input": str(expr),
        "variable": var.name,
        "order": order,
        "derivative": _format_sympy(deriv),
    }


def tool_integrate_expr(args: dict[str, Any]) -> dict[str, Any]:
    expr = _parse_sympy_expr(str(args.get("expression") or ""))
    var = _parse_symbol(str(args.get("variable") or "x"))
    lower_raw = args.get("lower")
    upper_raw = args.get("upper")

    if lower_raw is not None and upper_raw is not None:
        lower = _parse_sympy_expr(str(lower_raw))
        upper = _parse_sympy_expr(str(upper_raw))
        res = sp.simplify(sp.integrate(expr, (var, lower, upper)))
        return {
            "input": str(expr),
            "variable": var.name,
            "bounds": [str(lower), str(upper)],
            "result": _format_sympy(res),
            "numeric": _numeric_preview(res),
        }

    if (lower_raw is None) != (upper_raw is None):
        raise ValueError("Provide both 'lower' and 'upper' for definite integration.")

    res = sp.simplify(sp.integrate(expr, var))
    return {
        "input": str(expr),
        "variable": var.name,
        "result": _format_sympy(res),
        "note": "Indefinite integral (+ C omitted).",
    }


def tool_simplify_expr(args: dict[str, Any]) -> dict[str, Any]:
    expr = _parse_sympy_expr(str(args.get("expression") or ""))
    mode = str(args.get("mode") or "simplify").strip().lower()
    if mode == "simplify":
        out = sp.simplify(expr)
    elif mode == "expand":
        out = sp.expand(expr)
    elif mode == "factor":
        out = sp.factor(expr)
    elif mode == "series":
        var = _parse_symbol(str(args.get("variable") or "x"))
        point = _parse_sympy_expr(str(args.get("point") if args.get("point") is not None else "0"))
        order = int(args.get("order", 6))
        if order < 1 or order > 12:
            raise ValueError("Series order must be between 1 and 12.")
        out = sp.series(expr, var, point, n=order).removeO()
    else:
        raise ValueError(f"Unsupported mode: {mode!r}. Use simplify|expand|factor|series.")

    return {
        "input": str(expr),
        "mode": mode,
        "result": _format_sympy(out),
    }


def _parse_matrix(raw: Any, label: str = "matrix") -> sp.Matrix:
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{label} must be a non-empty 2D list.")
    if len(raw) > 12:
        raise ValueError(f"{label} exceeds 12 rows.")
    width = len(raw[0]) if isinstance(raw[0], list) else 0
    if width == 0 or width > 12:
        raise ValueError(f"{label} rows must contain 1..12 entries.")
    rows: list[list[Any]] = []
    for row in raw:
        if not isinstance(row, list) or len(row) != width:
            raise ValueError(f"{label} must be rectangular.")
        parsed_row = [
            _parse_sympy_expr(str(cell)) if isinstance(cell, str) else sp.nsimplify(cell)
            for cell in row
        ]
        rows.append(parsed_row)
    return sp.Matrix(rows)


def tool_matrix_calc(args: dict[str, Any]) -> dict[str, Any]:
    op = str(args.get("operation") or "det").strip().lower()
    mat = _parse_matrix(args.get("matrix"), "matrix")

    if op == "det":
        val = sp.simplify(mat.det())
        return {"operation": "det", "result": _format_sympy(val), "numeric": _numeric_preview(val)}
    if op == "inv":
        inv = sp.simplify(mat.inv())
        return {"operation": "inv", "matrix": [[str(v) for v in row] for row in inv.tolist()], "latex": sp.latex(inv)}
    if op == "rref":
        rref_mat, pivots = mat.rref()
        return {
            "operation": "rref",
            "matrix": [[str(v) for v in row] for row in rref_mat.tolist()],
            "pivots": list(pivots),
            "latex": sp.latex(rref_mat),
        }
    if op == "eigenvals":
        evals = mat.eigenvals()
        return {
            "operation": "eigenvals",
            "eigenvalues": [{"value": _format_sympy(k), "multiplicity": int(m)} for k, m in evals.items()],
        }
    if op == "rank":
        return {"operation": "rank", "rank": int(mat.rank())}
    if op == "transpose":
        tr = mat.T
        return {"operation": "transpose", "matrix": [[str(v) for v in row] for row in tr.tolist()], "latex": sp.latex(tr)}
    if op == "multiply":
        mat_b = _parse_matrix(args.get("matrix_b"), "matrix_b")
        prod = sp.simplify(mat * mat_b)
        return {"operation": "multiply", "matrix": [[str(v) for v in row] for row in prod.tolist()], "latex": sp.latex(prod)}

    raise ValueError(f"Unsupported matrix operation: {op!r}.")


def build_server() -> StdioMCPServer:
    server = StdioMCPServer("baxx-math-solver", "1.0.0")
    server.register(
        name="solve_equation",
        description="Solve algebraic equations or equation systems symbolically with SymPy.",
        input_schema={
            "type": "object",
            "properties": {
                "equation": {"type": "string", "description": "Single equation or expression equal to 0, e.g. 'x^2 - 5*x + 6 = 0'."},
                "equations": {"type": "array", "items": {"type": "string"}, "description": "System of equations to solve simultaneously."},
                "variable": {"type": "string", "description": "Target variable (defaults to free symbol or x)."},
                "variables": {"type": "array", "items": {"type": "string"}, "description": "Variables for multi-equation system."},
            },
        },
        handler=tool_solve_equation,
    )
    server.register(
        name="differentiate",
        description="Compute symbolic 1st or higher-order derivative of a mathematical expression.",
        input_schema={
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "Mathematical expression, e.g. 'x^3 * sin(x)'."},
                "variable": {"type": "string", "default": "x"},
                "order": {"type": "integer", "default": 1, "minimum": 1, "maximum": 10},
            },
            "required": ["expression"],
        },
        handler=tool_differentiate,
    )
    server.register(
        name="integrate_expr",
        description="Compute symbolic indefinite or definite integral of an expression.",
        input_schema={
            "type": "object",
            "properties": {
                "expression": {"type": "string"},
                "variable": {"type": "string", "default": "x"},
                "lower": {"type": "string", "description": "Optional lower bound for definite integral."},
                "upper": {"type": "string", "description": "Optional upper bound for definite integral."},
            },
            "required": ["expression"],
        },
        handler=tool_integrate_expr,
    )
    server.register(
        name="simplify_expr",
        description="Simplify, expand, factor, or compute Taylor series of a symbolic expression.",
        input_schema={
            "type": "object",
            "properties": {
                "expression": {"type": "string"},
                "mode": {"type": "string", "enum": ["simplify", "expand", "factor", "series"], "default": "simplify"},
                "variable": {"type": "string", "default": "x"},
                "point": {"type": "string", "default": "0"},
                "order": {"type": "integer", "default": 6},
            },
            "required": ["expression"],
        },
        handler=tool_simplify_expr,
    )
    server.register(
        name="matrix_calc",
        description="Compute exact determinant, inverse, RREF, rank, transpose, eigenvalues, or product of matrices.",
        input_schema={
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["det", "inv", "rref", "eigenvals", "rank", "transpose", "multiply"]},
                "matrix": {"type": "array", "items": {"type": "array"}},
                "matrix_b": {"type": "array", "items": {"type": "array"}},
            },
            "required": ["operation", "matrix"],
        },
        handler=tool_matrix_calc,
    )
    return server


if __name__ == "__main__":
    sys.exit(build_server().serve_forever())
