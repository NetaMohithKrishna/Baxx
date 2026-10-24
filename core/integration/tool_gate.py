"""ToolGate: gate every tool invocation through activation + permission checks.

Rollout modes (env var BAXX_TOOL_GATE):
  off       direct calls, bypass the gate (original behaviour)
  dry-run   check gates, log decisions, always allow (default)
  enforce   block calls when activation or permission check fails

Fail-open by design: if a manager is missing, unconfigured, or raises,
the gate logs and allows. This prevents a misconfigured ActivationManager
from bricking the CLI.
"""

from __future__ import annotations

import functools
import logging
import os
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

_MODES = {"off", "dry-run", "enforce"}
_ACTIVE_STATES = {"active", "ready", "idle", "activated"}


def resolve_mode(default: str = "dry-run") -> str:
    raw = os.environ.get("BAXX_TOOL_GATE", default).strip().lower()
    if raw not in _MODES:
        logger.warning("Unknown BAXX_TOOL_GATE=%r; using %r", raw, default)
        return default
    return raw


class ToolGate:
    def __init__(
        self,
        activation: Optional[Any] = None,
        integration: Optional[Any] = None,
        mode: Optional[str] = None,
    ) -> None:
        self.activation = activation
        self.integration = integration
        self.mode = (mode or resolve_mode()).lower()
        self._wrapped_count = 0

    # -- checks -------------------------------------------------------------

    def check_activation(self, tool: str) -> tuple[bool, str]:
        if self.activation is None:
            return True, "activation:no-manager"
        for method in ("is_active", "is_activated"):
            fn = getattr(self.activation, method, None)
            if callable(fn):
                try:
                    r = fn(tool)
                    return (r is not False), (
                        "activation:ok" if r else "activation:inactive"
                    )
                except Exception:
                    continue
        get_record = getattr(self.activation, "get_record", None)
        if callable(get_record):
            try:
                rec = get_record(tool)
                if rec is None:
                    return True, "activation:not-registered"
                state = getattr(rec, "state", None)
                state_val = getattr(state, "value", state)
                state_str = str(state_val).lower() if state_val is not None else ""
                if state_str in _ACTIVE_STATES:
                    return True, "activation:ok"
                return False, f"activation:{state_str or 'unknown-state'}"
            except Exception as exc:
                return True, f"activation:error:{exc}"
        return True, "activation:unknown"

    def check_permission(self, tool: str, user: str = "local") -> tuple[bool, str]:
        if self.integration is None:
            return True, "permission:no-manager"
        for method in ("allows", "check_permission", "is_allowed", "has_permission"):
            fn = getattr(self.integration, method, None)
            if callable(fn):
                try:
                    try:
                        r = fn(tool, user)
                    except TypeError:
                        r = fn(tool)
                    return (r is not False), (
                        "permission:ok" if r else "permission:denied"
                    )
                except Exception:
                    continue
        is_integrated = getattr(self.integration, "is_integrated", None)
        if callable(is_integrated):
            try:
                r = is_integrated(tool)
                if r:
                    return True, "permission:ok"
                return False, "permission:not-integrated"
            except Exception as exc:
                return True, f"permission:error:{exc}"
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
