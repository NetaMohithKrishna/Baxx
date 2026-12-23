"""Lightweight, lazy-loaded tool adapters decoupling heavy backends from Baxx's skeleton core.

Adapters expose narrow Pydantic-typed contracts so web search or coding engines (e.g., SearXNG,
MCP search servers, Aider subprocesses, DirectCodeBackend) can be swapped or replaced without
modifying `core/turn_handler.py` or `core/agents/intake.py`.
"""

from __future__ import annotations

from typing import Any

from .coding_adapter import CodingAdapter, DefaultCodingAdapter
from .search_adapter import DefaultSearchAdapter, SearchAdapter


def get_search_adapter(baxx: Any) -> SearchAdapter:
    """Return active SearchAdapter attached to `baxx`, lazily creating the lightweight default."""
    adapter = getattr(baxx, "_search_adapter", None)
    if adapter is not None:
        return adapter
    return DefaultSearchAdapter(baxx)


def get_coding_adapter(baxx: Any) -> CodingAdapter:
    """Return active CodingAdapter attached to `baxx`, lazily creating the lightweight default."""
    adapter = getattr(baxx, "_coding_adapter", None)
    if adapter is not None:
        return adapter
    return DefaultCodingAdapter(baxx)


__all__ = [
    "CodingAdapter",
    "DefaultCodingAdapter",
    "DefaultSearchAdapter",
    "SearchAdapter",
    "get_coding_adapter",
    "get_search_adapter",
]
