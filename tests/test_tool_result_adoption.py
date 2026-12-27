"""Unit tests verifying ToolResult envelope adoption on APIs, Browser, and MCP."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.apis import WebAPIManager
from core.browser import BrowserProfileManager
from core.mcp.manager import MCPManager


def test_web_api_manager_call_result_maps_errors(tmp_path: Path):
    gate = MagicMock()
    gate.mode = "enforce"
    gate.authorize_policy.return_value = (False, "policy:deny")
    mgr = WebAPIManager(path=tmp_path / "apis.json", tool_gate=gate)

    r_denied = mgr.call_result("github", "/repos/ggml-org/llama.cpp")
    assert r_denied.ok is False and r_denied.code == "POLICY_DENIED" and r_denied.gate_decision == "deny"

    r_unknown = mgr.call_result("no_such_api_999")
    assert r_unknown.ok is False and r_unknown.code == "UNKNOWN_API" and r_unknown.retryable is False

    mgr.call = MagicMock(side_effect=TimeoutError("timed out"))
    r_to = mgr.call_result("github")
    assert r_to.ok is False and r_to.code == "TIMEOUT" and r_to.retryable is True

    mgr.call = MagicMock(return_value={"status": 200})
    r_ok = mgr.call_result("github")
    assert r_ok.ok is True and r_ok.data == {"status": 200}


def test_browser_surf_and_extract_result_maps_errors(tmp_path: Path):
    gate = MagicMock()
    gate.mode = "enforce"
    gate.authorize_policy.return_value = (False, "policy:deny")
    bm = BrowserProfileManager(profile_dir=tmp_path / "browser", tool_gate=gate)

    r_denied = bm.surf_and_extract_result("https://example.com")
    assert r_denied.ok is False and r_denied.code == "POLICY_DENIED" and r_denied.gate_decision == "deny"

    bm.surf_and_extract = MagicMock(side_effect=TimeoutError("nav timeout"))
    r_to = bm.surf_and_extract_result("https://example.com")
    assert r_to.ok is False and r_to.code == "TIMEOUT" and r_to.retryable is True


def test_mcp_manager_call_tool_result_maps_errors(tmp_path: Path):
    mgr = object.__new__(MCPManager)
    mgr.call_tool = MagicMock(side_effect=PermissionError("blocked by ToolGate"))
    r_denied = mgr.call_tool_result("demo", "run", {})
    assert r_denied.ok is False and r_denied.code == "POLICY_DENIED" and r_denied.gate_decision == "deny"

    mgr.call_tool = MagicMock(side_effect=ValueError("bad args"))
    r_bad = mgr.call_tool_result("demo", "run", {})
    assert r_bad.ok is False and r_bad.code == "INVALID_ARGS" and r_bad.retryable is False

    mgr.call_tool = MagicMock(return_value={"result": 42})
    r_ok = mgr.call_tool_result("demo", "run", {})
    assert r_ok.ok is True and r_ok.data == {"result": 42}


def test_mcp_call_tool_result_classifies_returned_failures():
    from core.mcp.models import MCPCallResult

    mgr = object.__new__(MCPManager)
    mgr.call_tool = MagicMock(
        return_value=MCPCallResult(
            ok=False, server_name="demo", tool_name="run", is_error=True, error="Blocked by ToolGate: deny"
        )
    )
    r_gate = mgr.call_tool_result("demo", "run", {})
    assert r_gate.ok is False and r_gate.code == "POLICY_DENIED"
    assert r_gate.retryable is False and r_gate.gate_decision == "deny"

    mgr.call_tool = MagicMock(
        return_value=MCPCallResult(
            ok=False, server_name="demo", tool_name="run", is_error=True, error="connection reset"
        )
    )
    r_err = mgr.call_tool_result("demo", "run", {})
    assert r_err.ok is False and r_err.code == "MCP_ERROR" and r_err.retryable is True


def test_explicit_mcp_router_uses_call_tool_result():
    from types import SimpleNamespace
    from core.mcp.intent_router import try_explicit_mcp
    from core.result import ToolResult

    mgr = MagicMock()
    mgr.resolve_tool.return_value = SimpleNamespace(server_name="demo", name="run")
    mgr.call_tool_result.return_value = ToolResult.failure(
        "POLICY_DENIED", "Blocked by ToolGate", retryable=False, gate_decision="deny"
    )
    baxx = SimpleNamespace(mcp_manager=mgr, tool_gate=object(), integration_manager=None)
    handled, out, route = try_explicit_mcp(baxx, 'use mcp demo:run {"x": 1}')
    assert handled is True
    assert route == "mcp:demo"
    assert "POLICY_DENIED" in out
    assert "gate=deny" in out
    assert "retryable=False" in out
    mgr.call_tool_result.assert_called_once()


def test_web_api_manager_call_json_routes_through_call_result(tmp_path: Path):
    from core.result import ToolResult

    mgr = WebAPIManager(path=tmp_path / "apis.json")
    mgr.call_result = MagicMock(
        return_value=ToolResult.failure("HTTP_503", "service down", retryable=True)
    )
    assert mgr._call_json("github", "/repos/a/b") == {}
    mgr.call_result.assert_called_once()

    mgr.call_result = MagicMock(
        return_value=ToolResult.success({"status": 200, "data": {"ok": True}}, gate_decision="allow")
    )
    assert mgr._call_json("github", "/repos/a/b") == {"status": 200, "data": {"ok": True}}

    # Verify self.call() is only invoked inside call_result() itself.
    src = (ROOT / "core" / "apis" / "client.py").read_text(encoding="utf-8")
    assert src.count("self.call(") == 1


def test_web_api_manager_call_result_kwarg_forwarding_contract(tmp_path: Path):
    import pytest

    mgr = WebAPIManager(path=tmp_path / "apis.json")
    seen: list[tuple[tuple, dict]] = []

    def _spy(name, endpoint="", **kwargs):
        seen.append(((name, endpoint), kwargs))
        return {"ok": True}

    mgr.call = _spy  # type: ignore[method-assign]

    # Defaults -> zero extra kwargs forwarded.
    r1 = mgr.call_result("github", "/repos/a/b")
    assert r1.ok is True
    assert seen[-1] == (("github", "/repos/a/b"), {})

    # Non-default kwargs -> forwarded verbatim.
    r2 = mgr.call_result(
        "tavily",
        "/search",
        params={"q": "x"},
        method="POST",
        json_body={"query": "x"},
        timeout=5.0,
    )
    assert r2.ok is True
    assert seen[-1] == (
        ("tavily", "/search"),
        {"params": {"q": "x"}, "method": "POST", "json_body": {"query": "x"}, "timeout": 5.0},
    )

    # Unexpected TypeError from a broken/narrow mock must fail loudly, not be swallowed.
    mgr.call = lambda name, endpoint="": {"ok": True}  # type: ignore[method-assign]
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        mgr.call_result("github", "/repos/a/b", timeout=5.0)
