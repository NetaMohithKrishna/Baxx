"""Unit tests for ToolGate capability-boundary enforcement on WebAPIManager & BrowserProfileManager."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.apis import WebAPIManager
from core.browser import BrowserProfileManager
from core.integration.tool_gate import ToolGate


def _make_gate(policy_result: str = "allow", *, confirm_interactive=None, mode: str = "enforce") -> ToolGate:
    gate = object.__new__(ToolGate)
    gate.integration = MagicMock()
    gate.policy = MagicMock()
    gate.policy.resolve.return_value = policy_result
    gate.policy.confirm_interactive = confirm_interactive
    gate.audit = MagicMock()
    gate.mode = mode
    return gate


def test_authorize_policy_allow_deny_ask_and_non_callable():
    ok, reason = _make_gate("allow").authorize_policy("api:github")
    assert ok is True and reason == "policy:allow"

    ok_d, reason_d = _make_gate("deny").authorize_policy("api:github")
    assert ok_d is False and reason_d == "policy:deny"

    for bad_confirm in (None, False, "no", 1, {"ok": True}):
        ok_a, reason_a = _make_gate("ask", confirm_interactive=bad_confirm).authorize_policy("browser")
        assert ok_a is False and reason_a == "policy:confirmation-denied"

    ok_yes, reason_yes = _make_gate("ask", confirm_interactive=lambda *_a, **_k: True).authorize_policy("browser")
    assert ok_yes is True and reason_yes == "policy:ask-approved"

    ok_dry, reason_dry = _make_gate("ask", mode="dry-run").authorize_policy("browser")
    assert ok_dry is True and reason_dry == "policy:ask(dry-run)"


def test_web_api_manager_call_enforces_tool_gate(tmp_path: Path):
    gate = _make_gate("deny")
    mgr = WebAPIManager(path=tmp_path / "apis.json", tool_gate=gate)
    with pytest.raises(PermissionError, match="blocked by ToolGate"):
        mgr.call("github", "/repos/ggml-org/llama.cpp")
    gate.policy.resolve.assert_called_with("api:github", capability=None)


def test_browser_surf_enforces_tool_gate(tmp_path: Path):
    gate = _make_gate("deny")
    bm = BrowserProfileManager(profile_dir=tmp_path / "browser", tool_gate=gate)
    with pytest.raises(PermissionError, match="blocked by ToolGate"):
        bm.surf_and_extract("https://example.com")
    gate.policy.resolve.assert_called_with("browser", capability=None)


def test_action_hash_binding_blocks_parameter_swap():
    gate = _make_gate("allow")
    h1 = ToolGate.compute_action_hash("api:github", capability="write", payload={"b": 2, "a": 1})
    h2 = ToolGate.compute_action_hash("api:github", capability="write", payload={"a": 1, "b": 2})
    assert h1 == h2 and len(h1) == 64

    # Exact match succeeds.
    ok, reason, got_hash = gate.authorize_mutation(
        "api:github",
        capability="write",
        payload={"a": 1, "b": 2},
        approved_hash=h1,
    )
    assert ok is True and reason == "policy:allow" and got_hash == h1

    # Tampered payload after approval fails closed.
    ok_bad, reason_bad, _ = gate.authorize_mutation(
        "api:github",
        capability="write",
        payload={"a": 1, "b": 999},
        approved_hash=h1,
    )
    assert ok_bad is False and reason_bad == "policy:action-hash-mismatch"
