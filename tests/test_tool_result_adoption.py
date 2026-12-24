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
