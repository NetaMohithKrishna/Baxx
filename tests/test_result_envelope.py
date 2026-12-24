"""Unit tests for core/result.py unified ToolResult envelope."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.result import ToolResult


def test_tool_result_success_and_to_dict():
    r = ToolResult.success({"answer": 42}, artifacts=("art_1",), gate_decision="allow")
    assert r.ok is True and r.code == "OK" and r.retryable is False
    d = r.to_dict()
    assert d == {
        "ok": True,
        "code": "OK",
        "retryable": False,
        "data": {"answer": 42},
        "error": "",
        "artifacts": ["art_1"],
        "gate_decision": "allow",
    }


def test_tool_result_failure_timeout_retryable():
    r = ToolResult.failure("TIMEOUT", "tool timed out after 30s", retryable=True, gate_decision="allow")
    assert r.ok is False and r.code == "TIMEOUT" and r.retryable is True
    assert r.to_dict()["error"] == "tool timed out after 30s"
