from __future__ import annotations

import os
from pathlib import Path
import pytest

from core.activation.manager import ActivationManager
from core.activation.models import ActivationState
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.integration.tool_gate import ToolGate
from core.resources.capabilities import CapabilityRegistry
from core.resources.manager import ResourceManager
from core.resources.registry import ResourceRegistry


@pytest.fixture
def activation_setup(tmp_path: Path):
    reg = IntegrationRegistry(path=tmp_path / "integrations.json")
    reg.discover("calculator", description="Calculator tool")
    reg.create_proposal("calculator")
    reg.approve("calculator", ["calculation"])
    reg.mark_integrated("calculator")

    caps = CapabilityRegistry(integration_registry=reg, path=tmp_path / "capabilities.json")
    caps.register("calculation", "calculator", "calculator", priority=100)

    resources = ResourceRegistry()
    res_mgr = ResourceManager(registry=resources, capability_registry=caps)

    act_mgr = ActivationManager(
        integration_registry=reg,
        capability_registry=caps,
        resource_manager=res_mgr,
        path=tmp_path / "records.json",
    )
    return act_mgr, reg, caps


def test_activation_lifecycle(activation_setup):
    act_mgr, reg, caps = activation_setup

    assert act_mgr.is_active("calculator") is False

    # Activate
    result = act_mgr.activate_tool("calculator", ["calculation"])
    assert result.success is True
    assert result.state == ActivationState.ACTIVE
    assert act_mgr.is_active("calculator") is True

    # Record persisted with 0600 perms
    rec = act_mgr.get_record("calculator")
    assert rec is not None
    assert rec.state == ActivationState.ACTIVE
    assert "calculation" in rec.activated_capabilities
    assert oct(act_mgr.path.stat().st_mode)[-3:] == "600"

    # Deactivate
    deact_res = act_mgr.deactivate_tool("calculator")
    assert deact_res.success is True
    assert deact_res.state == ActivationState.INACTIVE
    assert act_mgr.is_active("calculator") is False


def test_tool_gate_integration(activation_setup):
    act_mgr, reg, caps = activation_setup

    gate = ToolGate(activation=act_mgr, integration=reg, mode="enforce")

    # Before activation: inactive -> blocked in enforce mode
    act_mgr.activate_tool("calculator")
    act_mgr.deactivate_tool("calculator")
    allowed, reason = gate.check("calculator")
    assert allowed is False
    assert "activation:inactive" in reason

    # After activation: ok -> allowed
    act_mgr.activate_tool("calculator")
    allowed, reason = gate.check("calculator")
    assert allowed is True
    assert "activation:ok" in reason


def test_baxx_activation_commands():
    from baxx import Baxx
    b = Baxx()

    assert b.activation_manager.is_active("calculator") is True
    allowed, reason = b.tool_gate.check("calculator")
    assert allowed is True
    assert reason == "activation:ok|permission:ok"

    # Test deactivate via command
    b.handle("/deactivate calculator")
    assert b.activation_manager.is_active("calculator") is False
    allowed, reason = b.tool_gate.check("calculator")
    assert allowed is False
    assert "activation:inactive" in reason

    # Test activate via command
    b.handle("/activate calculator")
    assert b.activation_manager.is_active("calculator") is True
    allowed, reason = b.tool_gate.check("calculator")
    assert allowed is True
    assert reason == "activation:ok|permission:ok"
