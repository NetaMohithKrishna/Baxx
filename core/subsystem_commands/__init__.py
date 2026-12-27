"""CLI dispatcher package for subsystem slash commands (facade over focused submodules).

Public API preserved for backward compatibility:
  - handle_subsystem_command(baxx, user_input) -> bool
  - run_subsystem_command(baxx, user_input) -> tuple[bool, str]
  - launch_ai_profile_ui(baxx, srv, url) -> tuple[bool, str]
"""

from __future__ import annotations

import logging

from core.output import capture_output, emit

logger = logging.getLogger(__name__)

from .diagnostics import (
    _cmd_adaptive,
    _cmd_curiosity,
    _cmd_eval,
    _cmd_feedback,
    _cmd_report,
    _cmd_skill,
    _cmd_traces,
    _cmd_train,
)
from .gates import _check_gate
from .mcp_api import _cmd_api, _cmd_browser, _cmd_mcp, _cmd_pack
from .runtime import (
    _cmd_activate,
    _cmd_activation,
    _cmd_deactivate,
    _cmd_models,
    _cmd_priority,
    _cmd_privacy,
    _cmd_remote,
    _cmd_resources,
    _cmd_subsystems,
    _cmd_ui,
    _stop_ui_browser,
    _stop_ui_tunnel,
    launch_ai_profile_ui,
)
from .vault import _cmd_vault, _get_vault_stack, _prompt_secret
from .workspace import (
    _cmd_account,
    _cmd_agents,
    _cmd_chats,
    _cmd_nlu,
    _cmd_obsidian,
    _cmd_persona,
    _cmd_plan,
    _cmd_rag,
    _cmd_research,
    _cmd_tools,
)

__all__ = [
    "handle_subsystem_command",
    "run_subsystem_command",
    "launch_ai_profile_ui",
    "_check_gate",
    "_cmd_mcp",
]


def run_subsystem_command(baxx, user_input: str) -> tuple[bool, str]:
    """Execute a subsystem slash command and return `(handled, output_text)` without printing."""
    with capture_output() as buf:
        handled = handle_subsystem_command(baxx, user_input)
    return handled, buf.text()


def handle_subsystem_command(baxx, user_input: str) -> bool:
    text = user_input.strip()
    if not text.startswith("/"):
        return False
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""

    handlers = {
        "/subsystems": _cmd_subsystems,
        "/resources":  _cmd_resources,
        "/activation": _cmd_activation,
        "/activate":   _cmd_activate,
        "/deactivate": _cmd_deactivate,
        "/plan":       _cmd_plan,
        "/pack":       _cmd_pack,
        "/agents":     _cmd_agents,
        "/research":   _cmd_research,
        "/nlu":        _cmd_nlu,
        "/tools":      _cmd_tools,
        "/obsidian":   _cmd_obsidian,
        "/rag":        _cmd_rag,
        "/vault":      _cmd_vault,
        "/api":        _cmd_api,
        "/browser":    _cmd_browser,
        "/mcp":        _cmd_mcp,
        "/ui":            _cmd_ui,
        "/remote":        _cmd_remote,
        "/models":        _cmd_models,
        "/account":       _cmd_account,
        "/accounts":      _cmd_account,
        "/chat":          _cmd_chats,
        "/chats":         _cmd_chats,
        "/conversations": _cmd_chats,
        "/persona":       _cmd_persona,
        "/curiosity":     _cmd_curiosity,
        "/skill":         _cmd_skill,
        "/skills":        _cmd_skill,
        "/adaptive":      _cmd_adaptive,
        "/eval":          _cmd_eval,
        "/train":         _cmd_train,
        "/privacy":       _cmd_privacy,
        "/priority":      _cmd_priority,
        "/resource":      _cmd_priority,
        "/report":        _cmd_report,
        "/reports":       _cmd_report,
        "/usage":         _cmd_report,
        "/traces":        _cmd_traces,
        "/trace":         _cmd_traces,
        "/inspector":     _cmd_traces,
        "/feedback":      _cmd_feedback,
    }

    # Lazy import so a broken providers package doesn't break all
    # slash commands. If import fails, providers/chain commands are
    # simply absent rather than crashing the dispatcher.
    try:
        from core.providers import (
            _cmd_providers, _cmd_chains,
        )
        handlers["/providers"] = _cmd_providers
        handlers["/chains"] = _cmd_chains
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    fn = handlers.get(cmd)
    if fn is None:
        return False

    tool_mappings = {
        "/obsidian": "obsidian",
        "/rag": "rag",
    }
    tool_name = tool_mappings.get(cmd)
    if tool_name and getattr(baxx, "tool_gate", None):
        from core.integration.tool_gate import authorize_tool_access

        allowed, reason = authorize_tool_access(baxx.tool_gate, tool_name)
        if not allowed:
            emit(f"Baxx: Execution blocked: {tool_name} ({reason})")
            return True

    try:
        fn(baxx, rest)
    except Exception as exc:
        emit(f"[{cmd}] error: {type(exc).__name__}: {exc}")
    return True
