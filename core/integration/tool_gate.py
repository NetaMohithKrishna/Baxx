"""ToolGate: gate every tool invocation through activation + permission checks.

Rollout modes (env var BAXX_TOOL_GATE):
  off       direct calls, bypass the gate (original behaviour)
  dry-run   check gates, log decisions, always allow (default)
  enforce   block calls when activation or permission check fails

Fail-open by design: if a manager is missing or raises, the gate logs and
allows, so a misconfigured ActivationManager cannot brick the CLI.
"""

from __future__ import annotations

import functools
import logging
import os
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

_MODES = {"off", "dry-run", "enforce"}


def resolve_mode(default: str = "dry-run") -> str:
    raw = os.environ.get("BAXX_TOOL_GATE", default).strip().lower()
    if raw not in _MODES:
        logger.warning("Unknown BAXX_TOOL_GATE=%r; using %r", raw, default)
        return default
    return raw


def _try_call(obj: Any, methods: Iterable[str], *args) -> tuple[bool, Any]:
    if obj is None:
        return False, "no manager"
    for name in methods:
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return True, fn(*args)
            except Exception as exc:
                return False, exc
    return False, "no matching method"


class ToolGate:
    def __init__(
        self,
        activation: Any = None,
        integration: Any = None,
        mode: str | None = None,
    ) -> None:
        self.activation = activation
        self.integration = integration
        self.mode = (mode or resolve_mode()).lower()
        self._wrapped_count = 0

    # -- checks -------------------------------------------------------------

    def check_activation(self, tool: str) -> tuple[bool, str]:
        ok, result = _try_call(
            self.activation,
            ("is_active", "is_activated", "state", "status"),
            tool,
        )
        if not ok:
            return True, "activation:unknown"  # fail open
        if result is False:
            return False, "activation:inactive"
        return True, "activation:ok"

    def check_permission(self, tool: str, user: str = "local") -> tuple[bool, str]:
        for method in ("allows", "check_permission", "is_allowed", "has_permission"):
            fn = getattr(self.integration, method, None)
            if callable(fn):
                try:
                    try:
                        result = fn(tool, user)
                    except TypeError:
                        result = fn(tool)
                except Exception as exc:
                    logger.debug("permission check for %s raised: %s", tool, exc)
                    return True, "permission:unknown"
                if result is False:
                    return False, "permission:denied"
                return True, "permission:ok"
        return True, "permission:unknown"

    def check(self, tool: str) -> tuple[bool, str]:
        if self.mode == "off":
            return True, "off"
        a_ok, a_reason = self.check_activation(tool)
        if not a_ok:
            return False, a_reason
        p_ok, p_reason = self.check_permission(tool)
        if not p_ok:
            return False, p_reason
        return True, f"{a_reason}|{p_reason}"

    # -- invocation ---------------------------------------------------------

    def invoke(self, tool: str, fn: Callable, *args, **kwargs):
        allowed, reason = self.check(tool)
        if self.mode == "enforce" and not allowed:
            logger.warning(
                "ToolGate[enforce] blocked tool=%s reason=%s", tool, reason
            )
            raise PermissionError(f"Tool {tool!r} blocked: {reason}")
        if self.mode == "dry-run":
            logger.info(
                "ToolGate[dry-run] tool=%s allowed=%s reason=%s",
                tool, allowed, reason,
            )
        return fn(*args, **kwargs)

    def wrap(self, tool: str, fn: Callable) -> Callable:
        if getattr(fn, "_baxx_gate_wrapped", False):
            return fn
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            return self.invoke(tool, fn, *args, **kwargs)
        wrapper._baxx_gate_wrapped = True
        self._wrapped_count += 1
        return wrapper
