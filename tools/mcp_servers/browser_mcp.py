"""Local stdio MCP server exposing Baxx Comet-Lite browser controls (5 compact tools).

Allows Baxx's coding agent or local MCP clients to drive the isolated AI browser profile
over JSON-RPC 2.0 stdio with URL scheme validation, optional localhost preview gating,
and zero automatic form submission.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from ._rpc import StdioMCPServer
except ImportError:  # pragma: no cover - direct script launch inside sandbox
    from _rpc import StdioMCPServer


_BLOCKED_METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal"}
_SUBMIT_HINT_TOKENS = ("submit", "buy", "checkout", "pay", "purchase", "delete", "confirm order")


def _validate_target_url(raw_url: str, *, allow_localhost: bool = False) -> str:
    url = str(raw_url or "").strip()
    if not url:
        raise ValueError("URL must be non-empty.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Only http/https URLs are allowed (got {url!r}).")
    host = (parsed.hostname or "").strip().lower()
    if host in _BLOCKED_METADATA_HOSTS:
        raise ValueError(f"Access to cloud metadata host {host!r} is blocked.")
    if host in ("localhost", "127.0.0.1", "::1"):
        if not allow_localhost:
            raise ValueError("Localhost access is disabled; set BAXX_BROWSER_MCP_ALLOW_LOCALHOST=1 for local UI testing.")
        return url
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise ValueError(f"Access to private/non-public IP {host!r} is blocked.")
    return url


class _LazyBrowserSession:
    """Thin lazy holder around BrowserProfileManager so startup stays instant and zero-VRAM."""

    def __init__(self, manager: Any = None) -> None:
        self._manager = manager
        self._last_snapshot: dict[str, Any] = {}

    def _get_manager(self) -> Any:
        if self._manager is None:
            from core.browser import BrowserProfileManager

            self._manager = BrowserProfileManager()
        return self._manager

    def open_url(self, url: str) -> dict[str, Any]:
        bm = self._get_manager()
        if hasattr(bm, "fetch_and_snapshot"):
            snap = bm.fetch_and_snapshot(url)
        elif hasattr(bm, "open_url_in_ai_profile"):
            res = bm.open_url_in_ai_profile(url)
            snap = {"url": url, "opened": bool(res), "refs": [], "text": ""}
        else:
            raise RuntimeError("BrowserProfileManager does not support open/snapshot.")
        self._last_snapshot = dict(snap) if isinstance(snap, dict) else {"url": url, "text": str(snap)}
        return self._last_snapshot

    def snapshot(self) -> dict[str, Any]:
        return dict(self._last_snapshot)

    def click(self, ref: str, *, allow_submit: bool = False) -> dict[str, Any]:
        if not ref:
            raise ValueError("Element ref (e.g. 'e1') is required.")
        for item in self._last_snapshot.get("refs") or ():
            if not isinstance(item, dict) or item.get("ref") != ref:
                continue
            label = str(item.get("label") or item.get("text") or "").lower()
            el_type = str(item.get("type") or "").lower()
            if (el_type == "submit" or any(tok in label for tok in _SUBMIT_HINT_TOKENS)) and not allow_submit:
                raise PermissionError(
                    f"Action blocked: clicking {ref!r} ({label[:40]!r}) looks like a submit/mutating action. "
                    "Approve `browser_submit` through ToolGate first."
                )
        bm = self._get_manager()
        if hasattr(bm, "interactive_click"):
            res = bm.interactive_click(ref)
            if isinstance(res, dict):
                self._last_snapshot = dict(res)
            return {"ok": True, "ref": ref, "snapshot": self._last_snapshot}
        return {"ok": False, "error": "Live ref click requires an active interactive Playwright session."}

    def fill(self, ref: str, value: str) -> dict[str, Any]:
        if not ref:
            raise ValueError("Element ref (e.g. 'e1') is required.")
        bm = self._get_manager()
        if hasattr(bm, "interactive_fill"):
            res = bm.interactive_fill(ref, value)
            if isinstance(res, dict):
                self._last_snapshot = dict(res)
            return {"ok": True, "ref": ref, "value_len": len(value)}
        return {"ok": False, "error": "Live ref fill requires an active interactive Playwright session."}

    def close(self) -> dict[str, Any]:
        self._last_snapshot = {}
        bm = self._manager
        if bm is not None and hasattr(bm, "close"):
            bm.close()
        return {"ok": True, "closed": True}


def build_browser_mcp_server(browser_manager: Any = None) -> StdioMCPServer:
    """Create the 5-tool Comet-Lite stdio MCP server."""
    srv = StdioMCPServer(name="browser_mcp", version="1.0.0")
    session = _LazyBrowserSession(manager=browser_manager)
    allow_local = os.environ.get("BAXX_BROWSER_MCP_ALLOW_LOCALHOST", "0").strip().lower() in ("1", "true", "yes")

    srv.register(
        name="browser_open",
        description="Open an http/https URL in Baxx's isolated AI browser profile and return a compact snapshot.",
        input_schema={
            "type": "object",
            "properties": {"url": {"type": "string", "description": "Target http/https URL."}},
            "required": ["url"],
        },
        handler=lambda args: session.open_url(_validate_target_url(str(args.get("url") or ""), allow_localhost=allow_local)),
    )
    srv.register(
        name="browser_snapshot",
        description="Return the latest compact DOM-ref snapshot from the active Comet-Lite session.",
        input_schema={"type": "object", "properties": {}},
        handler=lambda _args: session.snapshot(),
    )
    srv.register(
        name="browser_click",
        description="Click a DOM element by ref (e.g. 'e1'). Submit/purchase actions are blocked without approval.",
        input_schema={
            "type": "object",
            "properties": {"ref": {"type": "string", "description": "DOM element ref ID."}},
            "required": ["ref"],
        },
        handler=lambda args: session.click(str(args.get("ref") or "").strip(), allow_submit=False),
    )
    srv.register(
        name="browser_fill",
        description="Fill a text input element by ref (does not auto-submit forms).",
        input_schema={
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "DOM element ref ID."},
                "value": {"type": "string", "description": "Text to enter."},
            },
            "required": ["ref", "value"],
        },
        handler=lambda args: session.fill(str(args.get("ref") or "").strip(), str(args.get("value") or "")),
    )
    srv.register(
        name="browser_close",
        description="Close the active Comet-Lite browser session and clear its in-memory snapshot.",
        input_schema={"type": "object", "properties": {}},
        handler=lambda _args: session.close(),
    )
    return srv


def main() -> int:
    srv = build_browser_mcp_server()
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
