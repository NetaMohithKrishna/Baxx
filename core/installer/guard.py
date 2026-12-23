"""Hard human-only initiation guard for repo and MCP package installations.

Uses a thread-local flag set during autonomous LLM, search, and coding-agent turns so
neither prompt injection nor buggy tool dispatch can ever trigger `verify_and_install`
or `install_mcp_pack` autonomously.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

_state = threading.local()


def in_autonomous_turn() -> bool:
    """Return True if the current thread is executing an autonomous LLM/search/coding turn."""
    return int(getattr(_state, "depth", 0) or 0) > 0


@contextmanager
def autonomous_turn_guard() -> Iterator[None]:
    """Mark the current thread as inside an autonomous turn (nestable, exception-safe)."""
    prev = int(getattr(_state, "depth", 0) or 0)
    _state.depth = prev + 1
    try:
        yield
    finally:
        _state.depth = prev


def assert_human_install_allowed(
    source: str,
    *,
    human_confirmed: bool = True,
) -> None:
    """Fail closed if an install is attempted from an autonomous turn or without human confirmation."""
    if in_autonomous_turn():
        raise PermissionError(
            f"Install blocked ({source}): repo/MCP installs are hard-locked to human-only initiation "
            "and cannot run during an autonomous LLM, search, or coding-agent turn."
        )
    if not human_confirmed:
        raise PermissionError(
            f"Install blocked ({source}): explicit human confirmation is required."
        )
