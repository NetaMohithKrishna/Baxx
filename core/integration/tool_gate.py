"""ToolGate: gate every tool invocation through activation, integration, and permissions.json.

Rollout modes (env var BAXX_TOOL_GATE):
  enforce   block calls when activation, integration, or permissions.json denies (default)
  dry-run   check gates, log decisions, always allow
  off       direct calls, bypass the gate
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Optional

from .security import PermissionPolicy, SecurityAuditLogger

logger = logging.getLogger(__name__)

_MODES = {"off", "dry-run", "enforce"}
_ACTIVE_STATES = {"active", "ready", "idle", "activated"}


def resolve_mode(default: str = "enforce") -> str:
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
        permissions_path: str | Path | None = None,
        audit_path: str | Path | None = None,
    ) -> None:
        self.activation = activation
        self.integration = integration
        self.mode = (mode or resolve_mode()).lower()
        self.policy = PermissionPolicy(path=permissions_path)
        self.audit = SecurityAuditLogger(path=audit_path)
        self._wrapped_count = 0

    # -- checks -------------------------------------------------------------

    def check_activation(self, tool: str) -> tuple[bool, str]:
        if self.activation is None:
            if self.mode == "enforce":
                return False, "activation:no-manager"
            return True, "activation:no-manager"
        for method in ("is_active", "is_activated"):
            fn = getattr(self.activation, method, None)
            if callable(fn):
                try:
                    r = fn(tool)
                    return (r is not False), (
                        "activation:ok" if r else "activation:inactive"
                    )
                except Exception as exc:
                    if self.mode == "enforce":
                        return False, f"activation:error:{exc}"
                    continue
        get_record = getattr(self.activation, "get_record", None)
        if callable(get_record):
            try:
                rec = get_record(tool)
                if rec is None:
                    return (self.mode != "enforce"), "activation:not-registered"
                state = getattr(rec, "state", None)
                state_val = getattr(state, "value", state)
                state_str = str(state_val).lower() if state_val is not None else ""
                if state_str in _ACTIVE_STATES:
                    return True, "activation:ok"
                return False, f"activation:{state_str or 'unknown-state'}"
            except Exception as exc:
                return (self.mode != "enforce"), f"activation:error:{exc}"
        return (self.mode != "enforce"), "activation:unknown"

    def check_permission(self, tool: str, user: str = "local") -> tuple[bool, str]:
        if self.integration is None:
            return (self.mode != "enforce"), "permission:no-manager"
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
                except Exception as exc:
                    if self.mode == "enforce":
                        return False, f"permission:error:{exc}"
                    continue
        is_integrated = getattr(self.integration, "is_integrated", None)
        if callable(is_integrated):
            try:
                r = is_integrated(tool)
                if r:
                    return True, "permission:ok"
                return False, "permission:not-integrated"
            except Exception as exc:
                return (self.mode != "enforce"), f"permission:error:{exc}"
        get_rec = getattr(self.integration, "get", None)
        if callable(get_rec):
            try:
                rec = get_rec(tool)
                state = getattr(rec, "state", None)
                state_val = getattr(state, "value", state)
                if str(state_val).lower() == "integrated":
                    return True, "permission:ok"
                return False, "permission:not-integrated"
            except Exception as exc:
                return (self.mode != "enforce"), f"permission:error:{exc}"
        return (self.mode != "enforce"), "permission:unknown"

    def check(
        self,
        tool: str,
        capability: Optional[str] = None,
        detail: str = "",
    ) -> tuple[bool, str]:
        if self.mode == "off":
            return True, "off"

        a_ok, a_reason = self.check_activation(tool)
        if not a_ok:
            self.audit.log("tool_check", tool, "deny", a_reason, detail)
            return False, a_reason

        p_ok, p_reason = self.check_permission(tool)
        if not p_ok:
            self.audit.log("tool_check", tool, "deny", p_reason, detail)
            return False, p_reason

        pol = self.policy.resolve(tool, capability=capability)
        if pol == "deny":
            self.audit.log("tool_check", tool, "deny", "policy:deny", detail)
            return False, "policy:deny"
        if pol == "ask":
            if self.mode == "dry-run":
                self.audit.log("tool_check", tool, "dry-run-ask", "policy:ask", detail)
                return True, f"{a_reason}|{p_reason}|policy:ask(dry-run)"
            confirm_fn = getattr(self.policy, "confirm_interactive", None)
            confirmed = (
                bool(confirm_fn(tool, capability=capability, detail=detail))
                if callable(confirm_fn)
                else False
            )
            if not confirmed:
                self.audit.log("tool_check", tool, "deny", "policy:confirmation-denied", detail)
                return False, "policy:confirmation-denied"
            self.audit.log("tool_check", tool, "allow_confirmed", "policy:ask-approved", detail)
            return True, f"{a_reason}|{p_reason}"

        self.audit.log("tool_check", tool, "allow", f"{a_reason}|{p_reason}", detail)
        return True, f"{a_reason}|{p_reason}"

    def authorize_policy(
        self,
        tool: str,
        *,
        capability: Optional[str] = None,
        detail: str = "",
    ) -> tuple[bool, str]:
        """Policy-only ToolGate check for built-in capability boundaries (e.g. `api:*`, `browser`).

        Evaluates PermissionPolicy + fail-closed `confirm_interactive` + audit logging
        without tripping unregistered-tool denials in ActivationRegistry/IntegrationRegistry.
        """
        if self.mode == "off":
            return True, "off"
        pol = self.policy.resolve(tool, capability=capability)
        if pol == "deny":
            self.audit.log("tool_check", tool, "deny", "policy:deny", detail)
            return False, "policy:deny"
        if pol == "ask":
            if self.mode == "dry-run":
                self.audit.log("tool_check", tool, "dry-run-ask", "policy:ask", detail)
                return True, "policy:ask(dry-run)"
            confirm_fn = getattr(self.policy, "confirm_interactive", None)
            confirmed = (
                bool(confirm_fn(tool, capability=capability, detail=detail))
                if callable(confirm_fn)
                else False
            )
            if not confirmed:
                self.audit.log("tool_check", tool, "deny", "policy:confirmation-denied", detail)
                return False, "policy:confirmation-denied"
            self.audit.log("tool_check", tool, "allow_confirmed", "policy:ask-approved", detail)
            return True, "policy:ask-approved"
        self.audit.log("tool_check", tool, "allow", "policy:allow", detail)
        return True, "policy:allow"

    @staticmethod
    def compute_action_hash(
        tool: str,
        capability: Optional[str] = None,
        payload: Any = None,
    ) -> str:
        """Compute canonical SHA-256 hash binding an approval to exact (tool, capability, payload)."""
        canonical = json.dumps(
            {
                "tool": str(tool or ""),
                "capability": str(capability or ""),
                "payload": payload,
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def authorize_mutation(
        self,
        tool: str,
        *,
        capability: Optional[str] = None,
        payload: Any = None,
        approved_hash: Optional[str] = None,
        detail: str = "",
    ) -> tuple[bool, str, str]:
        """Authorize an external mutation bound to the exact SHA-256 action hash."""
        action_hash = self.compute_action_hash(tool, capability=capability, payload=payload)
        if approved_hash is not None:
            if not isinstance(approved_hash, str) or not hmac.compare_digest(approved_hash, action_hash):
                self.audit.log(
                    "tool_check",
                    tool,
                    "deny",
                    "policy:action-hash-mismatch",
                    f"{detail} expected={action_hash[:12]}",
                )
                return False, "policy:action-hash-mismatch", action_hash
        allowed, reason = self.authorize_policy(
            tool,
            capability=capability,
            detail=f"{detail} [hash={action_hash[:12]}]" if detail else f"[hash={action_hash[:12]}]",
        )
        return allowed, reason, action_hash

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


def authorize_tool_access(
    gate: Optional[ToolGate],
    tool: str,
    *,
    capability: Optional[str] = None,
    detail: str = "",
    side_effect_level: Optional[str] = None,
    human_confirmed: bool = False,
    ui_direct_action: bool = False,
) -> tuple[bool, str]:
    """Single canonical fail-closed choke point for all ToolGate authorization checks.

    Centralizes activation, integration permission, policy evaluation, safe `confirm_interactive`
    handling (callable or bool), UI direct-action semantics, and human-only `install` locking.
    """
    if side_effect_level == "install" and not human_confirmed:
        if gate is not None and getattr(gate, "audit", None) is not None:
            gate.audit.log("tool_check", tool, "deny", "install:human-confirmation-required", detail)
        return False, "install:human-confirmation-required"

    if gate is None:
        return True, "no-gate"

    mode = str(getattr(gate, "mode", "enforce") or "enforce").lower()
    if mode == "off":
        return True, "off"

    if ui_direct_action:
        if mode != "enforce":
            return True, f"mode:{mode}"
        a_ok, a_reason = gate.check_activation(tool)
        if not a_ok:
            gate.audit.log("tool_check", tool, "deny", a_reason, detail)
            return False, a_reason
        p_ok, p_reason = gate.check_permission(tool)
        if not p_ok:
            gate.audit.log("tool_check", tool, "deny", p_reason, detail)
            return False, p_reason
        pol = gate.policy.resolve(tool, capability=capability) if getattr(gate, "policy", None) is not None else "allow"
        if pol == "deny":
            gate.audit.log("tool_check", tool, "deny", "policy:deny", detail)
            return False, "policy:deny"
        if pol == "ask":
            gate.audit.log("tool_check", tool, "allow", "ui:direct_action", detail)
            return True, "ui:direct_action"
        return True, "policy:allow"

    allowed, reason = gate.check(tool, capability=capability, detail=detail)
    if not allowed and mode == "enforce":
        return False, str(reason)
    return True, str(reason)
