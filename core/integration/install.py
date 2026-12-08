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

_coverage_logged = False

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

_BUILTIN_CAPABILITIES = {
    "calculator": ["calculation"],
    "date_time": ["date_time"],
    "memory": ["memory_recall", "memory_write", "memory_delete"],
    "facts": ["factual_question"],
}


def attach_gate(instance: Any, baxx_module: Any = None) -> None:
    try:
        from core.integration.tool_gate import ToolGate
    except Exception as exc:
        logger.debug("ToolGate unavailable: %s", exc)
        return

    gate = getattr(instance, "_tool_gate", None)
    if gate is None:
        activation, integration = _build_managers()
        gate = ToolGate(activation=activation, integration=integration)
        instance._tool_gate = gate
        instance._activation_manager = activation
        instance._integration_manager = integration
        _bootstrap(integration, activation)
    else:
        activation = getattr(instance, "_activation_manager", None)
        integration = getattr(instance, "_integration_manager", None)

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
    """Register built-ins into the integration registry (discover → proposal → approve).

    Opt-in via BAXX_TOOL_BOOTSTRAP=1. Idempotent: skips already-integrated tools.
    Does NOT touch activation records; permission gate relies on integration state.
    """
    if os.environ.get("BAXX_TOOL_BOOTSTRAP", "").lower() not in ("1", "true", "yes"):
        return
    if integration is None:
        logger.warning("bootstrap: integration manager is None; skipping")
        return

    for tool, caps in _BUILTIN_CAPABILITIES.items():
        try:
            if integration.is_integrated(tool):
                logger.info("bootstrap: %s already integrated", tool)
                continue

            # Step 1: discover (may fail if already discovered in a prior partial run)
            try:
                integration.discover(
                    name=tool,
                    description=f"Built-in {tool} tool",
                )
                logger.debug("bootstrap: discovered %s", tool)
            except Exception as exc:
                logger.debug("bootstrap: discover(%s) skipped: %s", tool, exc)

            # Step 2: proposal
            try:
                integration.proposal(tool)
                logger.debug("bootstrap: proposed %s", tool)
            except Exception as exc:
                logger.debug("bootstrap: proposal(%s) skipped: %s", tool, exc)

            # Step 3: approve
            record = integration.approve(tool, capabilities=caps)
            state = getattr(getattr(record, "state", None), "value", record.state)
            logger.info("bootstrap: %s -> %s", tool, state)
        except Exception as exc:
            logger.warning("bootstrap %s failed: %s", tool, exc)


def _wrap_module_globals(gate: Any, baxx_module: Any) -> None:
    if baxx_module is None:
        logger.debug("_wrap_module_globals: baxx_module is None")
        return
    for name, tool in _BAXX_GLOBALS.items():
        fn = getattr(baxx_module, name, None)
        if not callable(fn):
            continue
        orig = getattr(fn, "_baxx_orig_fn", fn)
        try:
            wrapped = gate.wrap(tool, orig)
            wrapped._baxx_orig_fn = orig
            setattr(baxx_module, name, wrapped)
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
    global _coverage_logged
    if _coverage_logged:
        logger.debug("ToolGate wrapped %d methods (mode=%s)", wrapped, gate.mode)
    else:
        logger.info("ToolGate wrapped %d methods (mode=%s)", wrapped, gate.mode)
        _coverage_logged = True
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
