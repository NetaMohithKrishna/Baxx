"""MCPManager: manages MCP server configs, active sessions, tool discovery,
and Baxx IntegrationManager / CapabilityRegistry / ToolGate synchronization.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from ..client import MCPError, MCPHttpClient, MCPStdioClient, connect_mcp_client
from ..models import MCPCallResult, MCPServerConfig, MCPToolSpec

logger = logging.getLogger(__name__)

DEFAULT_MCP_CONFIG_PATH = BASE_DIR / "data" / "mcp" / "servers.json"




class _LifecycleMixin:
    def _resolve_vault_tokens(self, cfg: MCPServerConfig) -> tuple[dict[str, str], Any]:
        """Resolve `vault://handle` mappings from SecretVault strictly in memory (never written to disk)."""
        if not cfg.vault_env:
            return {}, None
        sv = self.secret_vault
        if sv is None or not sv.is_unlocked():
            return {}, (False, ())
        resolved: dict[str, str] = {}
        fp_items: list[tuple[str, str]] = []
        for env_var, ref in sorted(cfg.vault_env.items()):
            ref_s = str(ref or "").strip()
            handle = ref_s[len("vault://"):].strip() if ref_s.startswith("vault://") else ref_s
            if not handle:
                continue
            try:
                sec = sv.get_secret_internal(handle)
            except KeyError:
                continue
            fields = sec.get("secret_fields") or {}
            token = str(
                fields.get("api_key")
                or fields.get("token")
                or fields.get("password")
                or fields.get("value")
                or ""
            ).strip()
            if token:
                resolved[str(env_var)] = token
                fp_items.append((str(env_var), f"{handle}:{sec.get('updated_at') or ''}"))
        return resolved, (True, tuple(fp_items))

    def _runtime_config_with_vault(self, cfg: MCPServerConfig) -> tuple[MCPServerConfig, Any]:
        vault_tokens, fp = self._resolve_vault_tokens(cfg)
        if not vault_tokens:
            return cfg, fp
        merged_env = {**cfg.env, **vault_tokens}
        runtime_cfg = MCPServerConfig(
            name=cfg.name,
            transport=cfg.transport,
            command=list(cfg.command),
            url=cfg.url,
            env=merged_env,
            vault_env=dict(cfg.vault_env),
            headers=dict(cfg.headers),
            enabled=cfg.enabled,
            timeout=cfg.timeout,
            description=cfg.description,
            allow_network=cfg.allow_network,
            ro_paths=list(cfg.ro_paths),
            rw_paths=list(cfg.rw_paths),
        )
        return runtime_cfg, fp

    def disconnect_vault_servers(self) -> int:
        """Close any live MCP subprocesses configured with SecretVault credentials."""
        count = 0
        for name, cfg in list(self._servers.items()):
            if cfg.vault_env and name in self._clients:
                self.disconnect(name)
                count += 1
        return count

    def connect(self, name: str) -> MCPStdioClient | MCPHttpClient:
        cfg = self._servers.get(name)
        if cfg is None:
            raise KeyError(f"Unknown MCP server: {name!r}")
        if not cfg.enabled:
            raise MCPError(f"MCP server {name!r} is disabled.")

        runtime_cfg, fp = self._runtime_config_with_vault(cfg)
        existing = self._clients.get(name)
        if existing is not None:
            same_vault = (not cfg.vault_env) or (self._vault_fingerprints.get(name) == fp)
            if same_vault and (not isinstance(existing, MCPStdioClient) or existing.is_alive()):
                return existing
            self.disconnect(name)

        client = connect_mcp_client(runtime_cfg)
        client.initialize()
        self._clients[name] = client
        self._vault_fingerprints[name] = fp
        return client

    def disconnect(self, name: str) -> None:
        self._vault_fingerprints.pop(name, None)
        client = self._clients.pop(name, None)
        if client is not None:
            try:
                client.close()
            except Exception as exc:
                logger.debug("Error closing MCP client %s: %s", name, exc)

    def close_all(self) -> None:
        for name in list(self._clients.keys()):
            self.disconnect(name)

    def discover_tools(self, name: str) -> list[MCPToolSpec]:
        client = self.connect(name)
        tools = client.list_tools()
        self._tools_cache[name] = tools
        self._save()
        return list(tools)

    def sync_server(
        self,
        name: str,
        integration_manager: Any = None,
        capability_registry: Any = None,
        activation_manager: Any = None,
        auto_approve: bool = False,
        tool_gate: Any = None,
        handler_registry: Any = None,
    ) -> list[MCPToolSpec]:
        """Connect to MCP server, discover tools, and register with Baxx subsystems.

        By default (auto_approve=False), newly discovered MCP servers remain in
        PROPOSED state until explicitly approved via approve_server() / '/mcp approve'.
        """
        tools = self.discover_tools(name)
        baxx_tool = f"mcp:{name}"
        caps = [t.capability for t in tools]

        if integration_manager is not None:
            try:
                if not integration_manager.is_integrated(baxx_tool):
                    rec = integration_manager.registry.get(baxx_tool)
                    if rec is None:
                        cfg = self._servers[name]
                        desc = cfg.description or f"MCP server ({cfg.transport})"
                        integration_manager.discover(baxx_tool, description=desc)
                    integration_manager.proposal(baxx_tool)
                    if auto_approve:
                        integration_manager.approve(baxx_tool, capabilities=caps)
                        integration_manager.registry.mark_integrated(baxx_tool)
            except Exception as exc:
                logger.warning("Integration sync failed for %s: %s", baxx_tool, exc)

        if auto_approve and capability_registry is not None:
            for t in tools:
                try:
                    capability_registry.register(
                        capability=t.capability,
                        tool_name=baxx_tool,
                        resource_name=baxx_tool,
                        priority=50,
                    )
                except Exception as exc:
                    logger.debug("Capability register skipped for %s: %s", t.capability, exc)

        if auto_approve and activation_manager is not None:
            try:
                if hasattr(activation_manager, "is_active") and not activation_manager.is_active(baxx_tool):
                    activation_manager.activate_tool(baxx_tool, caps)
            except Exception as exc:
                logger.debug("Activation skipped for %s: %s", baxx_tool, exc)

        if auto_approve:
            self._safe_sync_handler_registry(
                name,
                registry=handler_registry,
                tool_gate=tool_gate,
            )

        return tools

    def approve_server(
        self,
        name: str,
        policy: str = "ask",
        integration_manager: Any = None,
        capability_registry: Any = None,
        activation_manager: Any = None,
        permission_policy: Any = None,
        tool_gate: Any = None,
        handler_registry: Any = None,
    ) -> list[MCPToolSpec]:
        """Explicitly approve and activate an MCP server and set its permission policy."""
        if name not in self._servers:
            raise KeyError(f"Unknown MCP server: {name!r}")
        cfg = self._servers[name]
        if not cfg.enabled:
            cfg.enabled = True
            self._save()
        tools = self._tools_cache.get(name) or self.discover_tools(name)
        baxx_tool = f"mcp:{name}"
        caps = [t.capability for t in tools]

        if integration_manager is not None:
            if not integration_manager.is_integrated(baxx_tool):
                rec = integration_manager.registry.get(baxx_tool)
                if rec is None:
                    cfg = self._servers[name]
                    integration_manager.discover(
                        baxx_tool,
                        description=cfg.description or f"MCP server ({cfg.transport})",
                    )
                    integration_manager.proposal(baxx_tool)
                elif rec.state.value in ("discovered", "evidence_found", "proposed"):
                    integration_manager.proposal(baxx_tool)
                integration_manager.approve(baxx_tool, capabilities=caps)
                integration_manager.registry.mark_integrated(baxx_tool)

        if capability_registry is not None:
            for t in tools:
                try:
                    capability_registry.register(
                        capability=t.capability,
                        tool_name=baxx_tool,
                        resource_name=baxx_tool,
                        priority=50,
                    )
                except Exception as exc:
                    logger.debug("Capability register skipped for %s.%s: %s", baxx_tool, t.capability, exc)

        if activation_manager is not None:
            if hasattr(activation_manager, "is_active") and not activation_manager.is_active(baxx_tool):
                activation_manager.activate_tool(baxx_tool, caps)

        if permission_policy is not None:
            permission_policy.set_tool_policy(baxx_tool, policy, persist=True)

        self._safe_sync_handler_registry(
            name,
            registry=handler_registry,
            tool_gate=tool_gate,
        )

        return list(tools)

    def restore_approved_servers(
        self,
        integration_manager: Any = None,
        capability_registry: Any = None,
        activation_manager: Any = None,
        permission_policy: Any = None,
        tool_gate: Any = None,
        handler_registry: Any = None,
    ) -> list[str]:
        """Re-activate ONLY servers already enabled, integrated, and permitted ('ask'|'allow').

        Never enables, integrates, or grants permission to unapproved/new servers.
        """
        restored: list[str] = []
        for sname, cfg in self._servers.items():
            if not cfg.enabled:
                continue
            baxx_tool = f"mcp:{sname}"
            if integration_manager is None or not integration_manager.is_integrated(baxx_tool):
                continue
            if permission_policy is not None and permission_policy.resolve(baxx_tool) not in ("ask", "allow"):
                continue
            tools = self._tools_cache.get(sname, [])
            caps = [t.capability for t in tools]
            if capability_registry is not None:
                for t in tools:
                    if not capability_registry.providers(t.capability):
                        try:
                            capability_registry.register(
                                capability=t.capability,
                                tool_name=baxx_tool,
                                resource_name=baxx_tool,
                                priority=50,
                            )
                        except Exception as exc:
                            logger.debug("Capability restore skipped for %s.%s: %s", baxx_tool, t.capability, exc)
            if activation_manager is not None and caps:
                try:
                    if not activation_manager.is_active(baxx_tool):
                        activation_manager.activate_tool(baxx_tool, caps)
                except Exception as exc:
                    logger.debug("Activation restore failed for %s: %s", baxx_tool, exc)
                    self._sync_errors[sname] = f"activation_failed: {exc}"
                    continue
            self._safe_sync_handler_registry(
                sname,
                registry=handler_registry,
                tool_gate=tool_gate,
            )
            restored.append(baxx_tool)
        return restored

    def _safe_sync_handler_registry(
        self,
        server_name: str,
        *,
        registry: Any = None,
        tool_gate: Any = None,
    ) -> int:
        """Per-server isolated registry sync; records failure without blocking startup."""
        try:
            cnt = self.sync_handler_registry(
                registry=registry,
                server_name=server_name,
                tool_gate=tool_gate,
            )
            self._sync_errors.pop(server_name, None)
            return cnt
        except (OSError, ValueError, TypeError, RuntimeError, TimeoutError) as exc:
            self._sync_errors[server_name] = f"handler_sync_failed: {exc}"
            logger.warning("HandlerRegistry sync quarantined for mcp:%s: %s", server_name, exc)
            return 0

