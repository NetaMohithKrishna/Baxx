"""Instance-level ToolGate wiring.

Does not import baxx (avoids __main__ dual-load). Builds the manager
chain matching verify_all.py. Bootstrap is opt-in via
BAXX_TOOL_BOOTSTRAP=1 so instantiating Baxx() never writes state
without explicit consent.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

_BUILTIN_TOOLS = ("calculator", "date_time", "memory", "facts")

_BAXX_GLOBALS = {
    "calculate": "calculator",
    "get_time": "date_time",
    "get_date": "date_time",
    "get_datetime": "date_time",
    "get_direct_answer": "facts",
    "get_reference": "facts",
}

_INSTANCE_TOOLS = {
    "memory": (
        "retrieve", "store", "write", "delete", "add_turn",
        "remember", "forget", "current", "build_context",
        "clear_session", "clear_long",
    ),
}


def attach_gate(instance: Any, baxx_module: Any = None) -> None:
    try:
        from core.integration.tool_gate import ToolGate
    except Exception as exc:
        logger.debug("ToolGate unavailable: %s", exc)
        return

    activation, integration = _build_managers()
    gate = ToolGate(activation=activation, integration=integration)
    instance._tool_gate = gate
    instance._activation_manager = activation
    instance._integration_manager = integration

    _bootstrap(integration, activation)
    _wrap_module_globals(gate, baxx_module)
    _wrap_instance_tools(instance, gate)
    _verify_coverage(gate)


def _build_managers() -> tuple[Optional[Any], Optional[Any]]:
    try:
        from core.integration.registry import IntegrationRegistry
        from core.integration.manager import IntegrationManager
        from core.resources.capabilities import CapabilityRegistry
        from core.resources.manager import ResourceManager
        from core.resources.registry import ResourceRegistry
        from core.activation.manager import ActivationManager

        ir = IntegrationRegistry()
        integration = IntegrationManager(registry=ir)
        cr = CapabilityRegistry(ir)
        rm = ResourceManager(ResourceRegistry(), cr)
        activation = ActivationManager(ir, cr, rm)
        return activation, integration
    except Exception as exc:
        logger.warning("Manager chain failed: %s", exc)
        return None, None


def _bootstrap(integration: Optional[Any], activation: Optional[Any]) -> None:
    """Non-persistent by default. discover() runs; activate() is opt-in."""
    if integration is not None:
        discover = getattr(integration, "discover", None)
        if callable(discover):
            try:
                discover()
            except Exception as exc:
                logger.debug("discover failed: %s", exc)

    if os.environ.get("BAXX_TOOL_BOOTSTRAP", "").lower() not in ("1", "true", "yes"):
        return

    if activation is not None:
        for tool in _BUILTIN_TOOLS:
            try:
                activation.activate(tool)
                logger.info("bootstrapped activation for %s", tool)
            except Exception as exc:
                logger.debug("activate(%s) failed: %s", tool, exc)


def _wrap_module_globals(gate: Any, baxx_module: Any) -> None:
    if baxx_module is None:
        logger.debug("_wrap_module_globals: baxx_module is None")
        return
    for name, tool in _BAXX_GLOBALS.items():
        fn = getattr(baxx_module, name, None)
        if not callable(fn):
            continue
        try:
            setattr(baxx_module, name, gate.wrap(tool, fn))
        except Exception as exc:
            logger.debug("wrap %s.%s failed: %s", baxx_module.__name__, name, exc)


def _wrap_instance_tools(instance: Any, gate: Any) -> None:
    for attr, methods in _INSTANCE_TOOLS.items():
        obj = getattr(instance, attr, None)
        if obj is None:
            continue
        for m in methods:
            fn = getattr(obj, m, None)
            if not callable(fn):
                continue
            try:
                setattr(obj, m, gate.wrap(attr, fn))
            except Exception as exc:
                logger.debug("wrap %s.%s failed: %s", attr, m, exc)


def _verify_coverage(gate: Any) -> None:
    wrapped = getattr(gate, "_wrapped_count", 0)
    if wrapped == 0:
        logger.warning(
            "ToolGate attached but wrapped 0 methods. Tools are NOT gated."
        )
        return
    logger.info("ToolGate wrapped %d methods (mode=%s)", wrapped, gate.mode)
    if getattr(gate, "mode", "dry-run") != "enforce":
        return
    missing = []
    for tool in _BUILTIN_TOOLS:
        allowed, reason = gate.check(tool)
        if not allowed:
            missing.append(f"{tool}({reason})")
    if missing:
        logger.warning(
            "ToolGate coverage incomplete: %s — downgrading to dry-run",
            ", ".join(missing),
        )
        gate.mode = "dry-run"
