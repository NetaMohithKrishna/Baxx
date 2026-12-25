"""Structured ToolResult wrapper for mutating subsystem slash commands.

Keeps `core/subsystem_commands.py` untouched (within the file-size ratchet)
while giving callers, UI, and tests uniform `{ok, code, retryable, data, error,
gate_decision}` envelopes for state-changing commands.
"""

from __future__ import annotations

import re
from typing import Any

from core.result import ToolResult
from core.subsystem_commands import run_subsystem_command

MUTATING_COMMANDS: frozenset[str] = frozenset(
    {"/mcp", "/activate", "/deactivate", "/vault", "/account"}
)

_DENY_RE = re.compile(
    r"execution blocked|blocked by toolgate|permission denied|policy[:\s_-]*deny",
    re.IGNORECASE,
)
_ERROR_RE = re.compile(r"^\[/[a-z_]+\]\s+error:", re.IGNORECASE | re.MULTILINE)


def is_mutating_command(user_input: str) -> bool:
    text = (user_input or "").strip()
    if not text.startswith("/"):
        return False
    cmd = text.split(maxsplit=1)[0].lower()
    return cmd in MUTATING_COMMANDS


def run_mutating_command(baxx: Any, user_input: str) -> ToolResult:
    """Execute a mutating slash command and return a typed `ToolResult`."""
    text = (user_input or "").strip()
    cmd = text.split(maxsplit=1)[0].lower() if text.startswith("/") else ""
    if cmd not in MUTATING_COMMANDS:
        return ToolResult.failure(
            "NOT_MUTATING",
            f"Command {cmd or text!r} is not in MUTATING_COMMANDS",
            retryable=False,
        )

    handled, output = run_subsystem_command(baxx, text)
    if not handled:
        return ToolResult.failure(
            "NOT_HANDLED",
            f"Command {cmd!r} was not handled",
            retryable=False,
        )

    if _DENY_RE.search(output):
        return ToolResult.failure(
            "POLICY_DENIED",
            output.strip(),
            retryable=False,
            gate_decision="deny",
            data={"command": cmd, "output": output},
        )

    if _ERROR_RE.search(output):
        return ToolResult.failure(
            "COMMAND_ERROR",
            output.strip(),
            retryable=False,
            data={"command": cmd, "output": output},
        )

    return ToolResult.success(
        {"command": cmd, "output": output},
        gate_decision="allow",
    )
