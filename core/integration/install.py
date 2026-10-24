"""Instance-level ToolGate wiring. Deliberately does NOT import baxx
to avoid the __main__/module dual-load problem.
"""

from __future__ import annotations

import importlib
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

_BUILTIN_TOOLS = ("calculator", "date_time", "memory", "facts")

# baxx.py module-level names that must be gated, mapped to their tool.
_BAXX_GLOBALS = {
    "calculate": "calculator",
    "get_time": "date_time",
    "get_date": "date_time",
    "get_datetime": "date_time",
    "get_direct_answer": "facts",
    "get_reference": "facts",
}

# Per-instance attributes that must be gated.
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

    activation = _maybe("core.activation.manager", "ActivationManager")
    integration = _maybe("core.integration.manager", "IntegrationManager")

    gate = ToolGate(activation=activation, integration=integration)
    instance._tool_gate = gate

    _try_activate_builtins(activation)
    _wrap_module_globals(gate, baxx_module)
    _wrap_instance_tools(instance, gate)
    _verify_coverage(gate)


def _maybe(module_path: str, class_name: str) -> Optional[Any]:
    try:
        mod = importlib.import_module(module_path)
        cls = getattr(mod, class_name, None)
        return cls() if cls is not None else None
    except Exception as exc:
        logger.debug("init %s.%s failed: %s", module_path, class_name, exc)
        return None


def _try_activate_builtins(activation: Any) -> None:
    if activation is None:
        return
    for name in ("activate", "activate_package", "start"):
        fn = getattr(activation, name, None)
        if not callable(fn):
            continue
        for pkg in _BUILTIN_TOOLS:
            try:
                fn(pkg)
            except Exception as exc:
                logger.debug("activate(%s) failed: %s", pkg, exc)
        return


def _wrap_module_globals(gate: Any, baxx_module: Any) -> None:
    """Patch baxx.py module globals (from tools.calculator import calculate).

    Python resolves `calculate` from module globals at call time, so
    replacing the binding is sufficient to gate the CLI dispatch path.
    """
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
