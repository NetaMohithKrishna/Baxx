"""Regression tests for math_solver trailing prose, follow-up cues, JSON formatting, and weeks date math."""

from __future__ import annotations

import json
from types import SimpleNamespace

from core.mcp.intent_router import match_builtin_mcp_intent
from core.mcp.math_format import format_math_solver_output, is_clean_math_arg
from core.prompt_builder import should_include_history
from tools.date_time import compute_date_math


def _fake_mgr():
    return SimpleNamespace(
        _is_server_in_cycle=lambda srv, **kw: srv == "math_solver",
        resolve_tool=lambda ref: SimpleNamespace(name=ref) if ":" in ref else None,
        get_server=lambda _s: None,
    )


def test_math_solver_rejects_trailing_prose_and_keeps_clean_expressions():
    mgr = _fake_mgr()
    # Clean integral still fast-paths.
    hit = match_builtin_mcp_intent("Integrate x^2 from 0 to 3", mgr, None, None, None)
    assert hit == ("math_solver", "integrate_expr", {"expression": "x^2", "lower": "0", "upper": "3"})

    # Trailing English prose must NOT be fed into math_solver.
    for q in (
        "Integrate x^2 from 0 to 3 show me the explanation",
        "Differentiate x^3 + 2*x with steps",
        "Solve x^2 - 9 = 0 and explain why",
        "Simplify (x + 2)^2 show solution",
    ):
        assert match_builtin_mcp_intent(q, mgr, None, None, None) is None
    assert is_clean_math_arg("x^2 + 3*x") is True
    assert is_clean_math_arg("x^2 show me the explanation") is False


def test_math_solver_pretty_formats_json_output():
    raw = json.dumps({
        "input": "x**2",
        "variable": "x",
        "bounds": ["0", "3"],
        "result": {"text": "9", "latex": "9"},
        "numeric": "9.00000000000",
    })
    assert format_math_solver_output("integrate_expr", raw) == "∫(x**2) dx from 0 to 3 = 9"
    assert format_math_solver_output("differentiate", json.dumps({"input": "x**2", "variable": "x", "result": {"text": "2*x"}})) == "d/dx(x**2) = 2*x"
    assert format_math_solver_output("solve_equation", json.dumps({"input": "x**2 - 9", "result": {"text": "[-3, 3]"}})) == "Solution (x**2 - 9): [-3, 3]"


def test_followup_explanation_cues_keep_history():
    for q in (
        "show me the explanation",
        "explain the solution",
        "show the steps",
        "walk me through the derivation",
        "how did you get 9?",
        "what is the formula used?",
        "show me the full working",
    ):
        assert should_include_history(q, "Integrate x^2 from 0 to 3") is True
    assert should_include_history("what is the capital of Japan?", "Integrate x^2 from 0 to 3") is False


def test_compute_date_math_supports_weeks():
    assert compute_date_math("What is 2 weeks after 2026-12-01?") == "2 weeks from Tuesday, 01 December 2026: Tuesday, 15 December 2026"
