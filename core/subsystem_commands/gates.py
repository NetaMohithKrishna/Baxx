"""Shared ToolGate check helper for subsystem slash commands."""

from __future__ import annotations

from core.output import emit


def _check_gate(baxx, tool: str, capability: str | None = None, detail: str = "") -> bool:
    gate = getattr(baxx, "tool_gate", None)
    if gate is None:
        return True
    allowed, reason = gate.check(tool, capability=capability, detail=detail)
    if not allowed and getattr(gate, "mode", "enforce") == "enforce":
        emit(f"  Execution blocked: {capability or tool} ({reason})")
        emit()
        return False
    return True
