from __future__ import annotations

import pytest

from core.planner.validator import PlannerValidator, PlannerValidationError
from core.planner.planner import Planner
from core.resources.capabilities import CapabilityRegistry
from core.integration.registry import IntegrationRegistry
from core.integration.models import IntegrationState


@pytest.fixture
def registry():
    reg = IntegrationRegistry()
    caps = CapabilityRegistry(integration_registry=reg)
    for tool, cap_list in [
        ("calculator", ["calculation"]),
        ("date_time", ["date_time"]),
        ("facts", ["factual_question"]),
        ("memory", ["memory_recall", "memory_write", "memory_delete"]),
    ]:
        rec = reg.get(tool)
        if rec and rec.state == IntegrationState.INTEGRATED:
            for cap in cap_list:
                try:
                    caps.register(cap, tool, tool, priority=100)
                except Exception:
                    pass
    return caps


def test_validator_valid_plan(registry):
    validator = PlannerValidator(capability_registry=registry)
    plan = {
        "intent": "calculation",
        "operation": "calculate",
        "entities": ["25", "37"],
        "capabilities": ["calculation"],
        "complexity": "low",
    }
    validated = validator.validate(plan)
    assert validated["intent"] == "calculation"
    assert validated["capabilities"] == ["calculation"]


def test_validator_alias_normalization(registry):
    validator = PlannerValidator(capability_registry=registry)
    plan = {
        "intent": "calculation",
        "operation": "calculate",
        "entities": ["25", "37"],
        "capabilities": ["calculate", "remember"],
        "complexity": "medium",
    }
    validated = validator.validate(plan)
    assert validated["capabilities"] == ["calculation", "memory_write"]


def test_validator_missing_field(registry):
    validator = PlannerValidator(capability_registry=registry)
    plan = {
        "intent": "calculation",
        "operation": "calculate",
        "entities": ["25"],
        "capabilities": ["calculation"],
    }
    with pytest.raises(PlannerValidationError, match="missing required fields"):
        validator.validate(plan)


def test_validator_unknown_capabilities(registry):
    validator = PlannerValidator(capability_registry=registry)
    plan = {
        "intent": "unknown",
        "operation": "clarify",
        "entities": [],
        "capabilities": ["non_existent_capability"],
        "complexity": "low",
    }
    with pytest.raises(PlannerValidationError, match="unregistered capabilities"):
        validator.validate(plan)


def test_planner_system_prompt():
    planner = Planner(endpoint="http://127.0.0.1:8080/v1/chat/completions")
    prompt = planner._system_prompt()
    assert "You are the Baxx request planner" in prompt
    assert "calculation" in prompt
    assert "JSON schema" in prompt


def test_dispatcher_is_compound():
    from core.dispatcher import CapabilityDispatcher
    assert CapabilityDispatcher.is_compound("calculate 25 * 37 and remember that as my budget") is True
    assert CapabilityDispatcher.is_compound("what is the date and what time is it") is True
    assert CapabilityDispatcher.is_compound("25 * 37") is False
    assert CapabilityDispatcher.is_compound("what time is it") is False
    assert CapabilityDispatcher.is_compound("remember zebra is pink") is False
    assert CapabilityDispatcher.is_compound("hello") is False


def test_dispatcher_compound_execution():
    from baxx import Baxx
    b = Baxx()
    # Test compound calculation + memory_write
    ok, res = b.dispatcher.dispatch_compound("calculate 12 * 8 and remember that as my batch size")
    assert ok is True
    assert "96" in str(res)

    # Verify memory recall sees the saved batch size
    b.handle("what do I remember about batch size")
    mem_ok, recall_res = b.dispatcher.dispatch(
        intent="memory_recall",
        route="memory_recall",
        data={},
        user_input="what do I remember about batch size",
    )
    assert mem_ok is True
    assert "batch size is 96" in recall_res
