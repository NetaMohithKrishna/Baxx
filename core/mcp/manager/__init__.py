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



from .lifecycle import _LifecycleMixin
from .registry_sync import _RegistrySyncMixin


class MCPManager(_LifecycleMixin, _RegistrySyncMixin):
    """Lifecycle and execution manager for external MCP servers."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        secret_vault: Any = None,
    ) -> None:
        self.config_path = Path(config_path) if config_path else DEFAULT_MCP_CONFIG_PATH
        self.secret_vault = secret_vault
        self._servers: dict[str, MCPServerConfig] = {}
        self._tools_cache: dict[str, list[MCPToolSpec]] = {}
        self._clients: dict[str, MCPStdioClient | MCPHttpClient] = {}
        self._vault_fingerprints: dict[str, Any] = {}
        self._sync_errors: dict[str, str] = {}
        self._load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load(self) -> None:
        self._servers.clear()
        self._tools_cache.clear()
        if not self.config_path.exists():
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load MCP config %s: %s", self.config_path, exc)
            return

        for sdata in raw.get("servers") or []:
            try:
                cfg = MCPServerConfig.from_dict(sdata)
                cfg.validate()
                self._servers[cfg.name] = cfg
            except Exception as exc:
                logger.warning("Skipping invalid MCP server config: %s", exc)

        for sname, tlist in (raw.get("tools_cache") or {}).items():
            if sname in self._servers and isinstance(tlist, list):
                parsed: list[MCPToolSpec] = []
                for td in tlist:
                    try:
                        parsed.append(MCPToolSpec.from_dict(td))
                    except Exception as exc:
                        logger.debug("Skipping invalid cached MCP tool spec for %s: %s", sname, exc)
                        continue
                self._tools_cache[sname] = parsed

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "servers": [cfg.to_dict() for cfg in self._servers.values()],
            "tools_cache": {
                sname: [t.to_dict() for t in tools]
                for sname, tools in self._tools_cache.items()
            },
        }
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.config_path)

    # ------------------------------------------------------------------
    # Server configuration CRUD & standard mcpServers JSON import
    # ------------------------------------------------------------------

    def add_server(self, config: MCPServerConfig) -> MCPServerConfig:
        config.validate()
        if config.name in self._clients:
            self.disconnect(config.name)
        self._servers[config.name] = config
        self._save()
        return config

    def remove_server(self, name: str) -> bool:
        self.disconnect(name)
        existed = name in self._servers
        self._servers.pop(name, None)
        self._tools_cache.pop(name, None)
        self._sync_errors.pop(name, None)
        self._safe_unregister_handler_registry(name)
        if existed:
            self._save()
        return existed

    def _safe_unregister_handler_registry(self, server_name: str, *, registry: Any = None) -> int:
        from core.handler_registry import get_registry

        reg = registry or get_registry()
        removed = 0
        for spec in reg.all_specs(include_disabled=True):
            if spec.source == "mcp" and spec.metadata.get("server_name") == server_name:
                if reg.unregister(spec.name):
                    removed += 1
        return removed

    def import_mcp_json(self, path_or_dict: str | Path | dict[str, Any]) -> list[MCPServerConfig]:
        """Import standard Claude Desktop / Cursor `{"mcpServers": {...}}` config."""
        if isinstance(path_or_dict, (str, Path)):
            data = json.loads(Path(path_or_dict).read_text(encoding="utf-8"))
        else:
            data = path_or_dict

        servers_obj = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers_obj, dict):
            raise ValueError("Expected JSON object with top-level 'mcpServers' map.")

        added: list[MCPServerConfig] = []
        for name, spec in servers_obj.items():
            if not isinstance(spec, dict):
                continue
            if spec.get("url"):
                cfg = MCPServerConfig(
                    name=str(name),
                    transport="http",
                    url=str(spec["url"]),
                    headers={str(k): str(v) for k, v in (spec.get("headers") or {}).items()},
                    timeout=float(spec.get("timeout", 30.0)),
                )
            else:
                cmd = spec.get("command")
                args = [str(a) for a in (spec.get("args") or [])]
                full_cmd = ([str(cmd)] + args) if cmd else []
                cfg = MCPServerConfig(
                    name=str(name),
                    transport="stdio",
                    command=full_cmd,
                    env={str(k): str(v) for k, v in (spec.get("env") or {}).items()},
                    vault_env={str(k): str(v) for k, v in (spec.get("vault_env") or {}).items()},
                    timeout=float(spec.get("timeout", 30.0)),
                )
            added.append(self.add_server(cfg))
        return added

    def list_servers(self) -> list[MCPServerConfig]:
        return list(self._servers.values())

    def get_server(self, name: str) -> MCPServerConfig | None:
        return self._servers.get(name)

    def is_connected(self, name: str) -> bool:
        client = self._clients.get(name)
        if client is None:
            return False
        if isinstance(client, MCPStdioClient):
            return client.is_alive()
        return True

