"""Tests for automatic MCP tool registration into HandlerRegistry."""

from __future__ import annotations

from pathlib import Path

from core.handler_registry import MAX_EXTERNAL_DESC_LEN, HandlerRegistry
from core.mcp.manager import MCPManager
from core.mcp.models import MCPServerConfig, MCPToolSpec


def _make_manager(tmp_path: Path) -> MCPManager:
    mgr = MCPManager(config_path=tmp_path / "servers.json")
    mgr.add_server(
        MCPServerConfig(
            name="alpha",
            transport="stdio",
            command=["echo", "noop"],
            enabled=True,
        )
    )
    mgr.add_server(
        MCPServerConfig(
            name="beta",
            transport="stdio",
            command=["echo", "noop"],
            enabled=True,
        )
    )
    mgr.add_server(
        MCPServerConfig(
            name="disabled_srv",
            transport="stdio",
            command=["echo", "noop"],
            enabled=False,
        )
    )
    mgr._tools_cache["alpha"] = [
        MCPToolSpec(
            server_name="alpha",
            name="search",
            description="Search <script>alert(1)</script>\n```" + ("a" * 300),
            input_schema={"type": "object"},
        )
    ]
    mgr._tools_cache["beta"] = [
        MCPToolSpec(
            server_name="beta",
            name="search",
            description="Search documents in beta workspace",
            input_schema={"type": "object"},
        )
    ]
    mgr._tools_cache["disabled_srv"] = [
        MCPToolSpec(server_name="disabled_srv", name="secret", description="Should skip")
    ]
    return mgr


def test_mcp_auto_registration_namespaces_sanitizes_and_skips_disabled(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    reg = HandlerRegistry(autoload_builtins=False)

    rev_before = reg.revision
    count = mgr.sync_handler_registry(registry=reg)
    assert count == 2
    assert reg.revision > rev_before

    # Namespaced -> no collision between alpha:search and beta:search
    alpha = reg.get("mcp:alpha:search")
    beta = reg.get("mcp:beta:search")
    assert alpha is not None
    assert beta is not None
    assert reg.get("mcp:disabled_srv:secret") is None

    # Untrusted metadata sanitized & capped
    assert alpha.source == "mcp"
    assert alpha.trust_kind == "tool_verified"
    assert alpha.allow_semantic is False
    assert alpha.allow_grammar is True
    assert "<script>" not in alpha.description
    assert "\n" not in alpha.description
    assert "`" not in alpha.description
    assert len(alpha.description) <= MAX_EXTERNAL_DESC_LEN
    assert reg.find_collisions() == []


def test_mcp_resync_removes_stale_tools(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    reg = HandlerRegistry(autoload_builtins=False)

    assert mgr.sync_handler_registry(registry=reg) == 2
    mgr._tools_cache["alpha"] = []
    assert mgr.sync_handler_registry(registry=reg, server_name="alpha") == 0
    assert reg.get("mcp:alpha:search") is None
    assert reg.get("mcp:beta:search") is not None


def test_mcp_registered_handler_routes_through_call_tool_result(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    reg = HandlerRegistry(autoload_builtins=False)
    mgr.sync_handler_registry(registry=reg)

    captured: dict = {}

    class _FakeGate:
        pass

    def _fake_call_tool_result(srv, tool, args, *, tool_gate=None):
        captured["srv"] = srv
        captured["tool"] = tool
        captured["args"] = args
        captured["gate"] = tool_gate
        return {"ok": True}

    mgr.call_tool_result = _fake_call_tool_result  # type: ignore[method-assign]

    class _FakeBaxx:
        tool_gate = _FakeGate()

    res = reg.get("mcp:alpha:search").execute(_FakeBaxx(), {"query": "hello"})
    assert res == {"ok": True}
    assert captured["srv"] == "alpha"
    assert captured["tool"] == "search"
    assert captured["args"] == {"query": "hello"}
    assert isinstance(captured["gate"], _FakeGate)


def test_mcp_registered_handler_fails_closed_without_tool_gate(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    reg = HandlerRegistry(autoload_builtins=False)
    mgr.sync_handler_registry(registry=reg)

    class _NoGateBaxx:
        tool_gate = None

    res = reg.get("mcp:alpha:search").execute(_NoGateBaxx(), {"query": "hello"})
    assert res.ok is False
    assert res.code == "POLICY_DENIED"
    assert res.gate_decision == "deny"


def test_restore_approved_servers_quarantines_single_sync_failure(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    reg = HandlerRegistry(autoload_builtins=False)

    class _FakeIntegrations:
        def is_integrated(self, _name: str) -> bool:
            return True

    orig_sync = mgr.sync_handler_registry

    def _flaky_sync(*, registry=None, server_name=None, tool_gate=None, allow_semantic=False):
        if server_name == "alpha":
            raise RuntimeError("boom on alpha")
        return orig_sync(
            registry=registry,
            server_name=server_name,
            tool_gate=tool_gate,
            allow_semantic=allow_semantic,
        )

    mgr.sync_handler_registry = _flaky_sync  # type: ignore[method-assign]
    restored = mgr.restore_approved_servers(
        integration_manager=_FakeIntegrations(),
        handler_registry=reg,
    )
    assert "mcp:alpha" in restored
    assert "mcp:beta" in restored
    assert "alpha" in mgr._sync_errors
    assert "beta" not in mgr._sync_errors
    assert reg.get("mcp:beta:search") is not None


def test_sync_server_only_registers_when_auto_approved(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    reg = HandlerRegistry(autoload_builtins=False)

    mgr.discover_tools = lambda name: list(mgr._tools_cache.get(name, []))  # type: ignore[method-assign]

    mgr.sync_server("alpha", auto_approve=False, handler_registry=reg)
    assert reg.get("mcp:alpha:search") is None

    mgr.sync_server("alpha", auto_approve=True, handler_registry=reg)
    assert reg.get("mcp:alpha:search") is not None

