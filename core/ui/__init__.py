"""Local Web UI for Baxx Git Repo Tool Installer, Verification, & Permission Lifecycle."""

from __future__ import annotations

__all__ = ["BaxxUIApp", "start_ui_server"]


def __getattr__(name: str):
    if name in __all__:
        from . import server
        return getattr(server, name)
    raise AttributeError(name)
