"""Brokered external Web/Data API Manager package (backward-compatible facade).

Re-exports `WebAPIManager`, `WebAPISpec`, `_default_builtin_apis`,
`validate_public_url`, and `build_opener` so existing imports and mock patches
targeting `core.apis.*` keep working unchanged.
"""

from __future__ import annotations

from urllib.request import build_opener

from core.integration.security import validate_public_url

from .client import WebAPIManager
from .specs import (
    DEFAULT_WEB_APIS_PATH,
    _MAX_RESPONSE_BYTES,
    WebAPISpec,
    _atomic_write_json,
    _default_builtin_apis,
)

__all__ = [
    "DEFAULT_WEB_APIS_PATH",
    "WebAPIManager",
    "WebAPISpec",
    "_MAX_RESPONSE_BYTES",
    "_atomic_write_json",
    "_default_builtin_apis",
    "build_opener",
    "validate_public_url",
]
