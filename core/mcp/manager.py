"""MCPManager: manages MCP server configs, active sessions, tool discovery,
and Baxx IntegrationManager / CapabilityRegistry / ToolGate synchronization.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from .client import MCPError, MCPHttpClient, MCPStdioClient, connect_mcp_client
from .models import MCPCallResult, MCPServerConfig, MCPToolSpec

logger = logging.getLogger(__name__)

DEFAULT_MCP_CONFIG_PATH = BASE_DIR / "data" / "mcp" / "servers.json"


class MCPManager:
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

    # ------------------------------------------------------------------
    # Connection & Discovery
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Tool lookup & gated execution
    # ------------------------------------------------------------------

    def all_tools(self, server_name: str | None = None) -> list[MCPToolSpec]:
        if server_name is not None:
            return list(self._tools_cache.get(server_name, []))
        out: list[MCPToolSpec] = []
        for sname in self._servers:
            out.extend(self._tools_cache.get(sname, []))
        return out

    def sync_handler_registry(
        self,
        *,
        registry: Any = None,
        server_name: str | None = None,
        tool_gate: Any = None,
        allow_semantic: bool = False,
    ) -> int:
        """Auto-register discovered MCP tools into HandlerRegistry (namespaced, sanitized, ToolGate-gated).

        - Namespaces each handler as `mcp:<server>:<tool>` so two servers exposing the
          same tool name never collide.
        - Sets `source="mcp"` so HandlerRegistry sanitizes & caps descriptions/examples.
        - Defaults `allow_semantic=False` to prevent blind embedding-triggered execution
          of external tools.
        - Every execution still routes through `call_tool_result(..., tool_gate=...)`.
        """
        from core.handler_registry import HandlerSpec, get_registry

        reg = registry or get_registry()
        target_servers = (
            [server_name]
            if server_name is not None
            else list(self._servers.keys())
        )

        # Remove stale entries for the targeted server(s) first.
        for spec in reg.all_specs(include_disabled=True):
            if spec.source != "mcp":
                continue
            if server_name is None or spec.metadata.get("server_name") == server_name:
                reg.unregister(spec.name)

        count = 0
        for sname in target_servers:
            cfg = self._servers.get(sname)
            if not cfg or not cfg.enabled:
                continue
            for tool in self._tools_cache.get(sname, []):
                def _make_exec(_srv: str, _tl: str):
                    def _exec(baxx: Any, text_or_args: Any):
                        from core.result import ToolResult

                        args = text_or_args if isinstance(text_or_args, dict) else {}
                        gate = tool_gate if tool_gate is not None else getattr(baxx, "tool_gate", None)
                        if gate is None:
                            return ToolResult.failure(
                                "POLICY_DENIED",
                                f"ToolGate is required to execute MCP handler {_srv}:{_tl}",
                                retryable=False,
                                gate_decision="deny",
                            )
                        return self.call_tool_result(_srv, _tl, args, tool_gate=gate)
                    return _exec

                reg.register(
                    HandlerSpec(
                        name=tool.capability,
                        execute=_make_exec(tool.server_name, tool.name),
                        trust_kind="tool_verified",
                        description=tool.description or f"MCP tool {tool.server_name}:{tool.name}",
                        examples=(),
                        priority=200,
                        source="mcp",
                        enabled=True,
                        allow_semantic=bool(allow_semantic),
                        allow_grammar=True,
                        metadata={
                            "server_name": tool.server_name,
                            "tool_name": tool.name,
                            "input_schema": dict(tool.input_schema or {}),
                        },
                    ),
                    replace=True,
                )
                count += 1
        return count

    def _is_server_in_cycle(
        self,
        sname: str,
        integration_manager: Any = None,
        capability_registry: Any = None,
        permission_policy: Any = None,
    ) -> bool:
        cfg = self._servers.get(sname)
        if not cfg or not cfg.enabled or not self._tools_cache.get(sname):
            return False
        baxx_tool = f"mcp:{sname}"
        if integration_manager is not None and not integration_manager.is_integrated(baxx_tool):
            return False
        if permission_policy is not None and permission_policy.resolve(baxx_tool) == "deny":
            return False
        if capability_registry is not None:
            has_cap = any(
                bool(capability_registry.providers(t.capability))
                for t in self._tools_cache.get(sname, [])
            )
            if not has_cap:
                return False
        return True

    def has_active_tools(
        self,
        integration_manager: Any = None,
        capability_registry: Any = None,
        permission_policy: Any = None,
    ) -> bool:
        return any(
            self._is_server_in_cycle(
                s,
                integration_manager=integration_manager,
                capability_registry=capability_registry,
                permission_policy=permission_policy,
            )
            for s in self._servers
        )

    def resolve_tool(self, tool_ref: str) -> MCPToolSpec | None:
        """Resolve by exact 'mcp.<server>.<tool>', '<server>:<tool>', or unique tool name."""
        ref = (tool_ref or "").strip()
        if not ref:
            return None
        for t in self.all_tools():
            if ref in (t.qualified_name, t.capability, f"{t.server_name}:{t.name}", t.name):
                return t
        return None

    def call_tool_result(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        tool_gate: Any = None,
        integration_manager: Any = None,
    ):
        """Typed ToolResult wrapper around `call_tool()` with retryable & gate classification."""
        from core.result import ToolResult

        try:
            data = self.call_tool(
                server_name,
                tool_name,
                arguments or {},
                tool_gate=tool_gate,
                integration_manager=integration_manager,
            )
            if getattr(data, "ok", True) is False:
                err_txt = str(getattr(data, "error", "") or "")
                low = err_txt.lower()
                if "blocked by toolgate" in low or "security block" in low:
                    return ToolResult.failure(
                        "POLICY_DENIED",
                        err_txt,
                        retryable=False,
                        gate_decision="deny",
                        data=data,
                    )
                return ToolResult.failure("MCP_ERROR", err_txt, retryable=True, data=data)
            return ToolResult.success(data, gate_decision="allow")
        except PermissionError as exc:
            return ToolResult.failure("POLICY_DENIED", str(exc), retryable=False, gate_decision="deny")
        except KeyError as exc:
            return ToolResult.failure("UNKNOWN_TOOL", str(exc), retryable=False)
        except ValueError as exc:
            return ToolResult.failure("INVALID_ARGS", str(exc), retryable=False)
        except TimeoutError as exc:
            return ToolResult.failure("TIMEOUT", str(exc), retryable=True)
        except (RuntimeError, OSError) as exc:
            return ToolResult.failure("MCP_ERROR", str(exc), retryable=True)

    def call_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        tool_gate: Any = None,
        integration_manager: Any = None,
    ) -> MCPCallResult:
        """Execute an MCP tool through argument validation, ToolGate, and usage logging."""
        from core.integration.security import SecurityAuditLogger, validate_mcp_arguments

        baxx_tool = f"mcp:{server_name}"
        capability = f"mcp:{server_name}:{tool_name}"

        arg_ok, arg_reason = validate_mcp_arguments(server_name, tool_name, arguments)
        if not arg_ok:
            audit = getattr(tool_gate, "audit", None) or SecurityAuditLogger()
            audit.log("mcp_arg_check", baxx_tool, "deny", arg_reason, tool_name)
            return MCPCallResult(
                ok=False,
                server_name=server_name,
                tool_name=tool_name,
                is_error=True,
                error=f"Security block: {arg_reason}",
            )

        if tool_gate is not None:
            from core.integration.tool_gate import authorize_tool_access

            detail = f"{tool_name}({', '.join(sorted((arguments or {}).keys()))})"
            allowed, reason = authorize_tool_access(tool_gate, baxx_tool, capability=capability, detail=detail)
            if not allowed:
                if integration_manager is not None:
                    try:
                        integration_manager.record_usage(
                            name=baxx_tool,
                            capability=capability,
                            workflow="mcp",
                            success=False,
                        )
                    except Exception as exc:
                        logger.debug("record_usage failed on blocked MCP call %s: %s", baxx_tool, exc)
                return MCPCallResult(
                    ok=False,
                    server_name=server_name,
                    tool_name=tool_name,
                    is_error=True,
                    error=f"Blocked by ToolGate: {baxx_tool} ({reason})",
                )

        try:
            client = self.connect(server_name)
            res = client.call_tool(tool_name, arguments)
        except Exception as exc:
            # Retry once if stdio subprocess had died between calls
            self.disconnect(server_name)
            try:
                client = self.connect(server_name)
                res = client.call_tool(tool_name, arguments)
            except Exception as retry_exc:
                res = MCPCallResult(
                    ok=False,
                    server_name=server_name,
                    tool_name=tool_name,
                    is_error=True,
                    error=str(retry_exc or exc),
                )

        if integration_manager is not None:
            try:
                integration_manager.record_usage(
                    name=baxx_tool,
                    capability=capability,
                    workflow="mcp",
                    success=bool(res.ok),
                )
            except Exception as exc:
                logger.debug("record_usage failed after MCP call %s: %s", baxx_tool, exc)

        return res

    def format_tools_for_llm(
        self,
        integration_manager: Any = None,
        capability_registry: Any = None,
        permission_policy: Any = None,
        query: str = "",
        max_tools: int = 12,
    ) -> str:
        """Compact description of verified, integrated MCP tools filtered for query relevance."""
        import re as _re

        q_low = (query or "").strip().lower()
        q_tokens = {tok for tok in _re.findall(r"[a-z0-9_]+", q_low) if len(tok) >= 2}
        hint_servers: set[str] = set()
        if any(k in q_low for k in ("solve", "equation", "diff", "deriv", "integr", "simplif", "factor", "matrix", "eigen", "sympy", "calculus")):
            hint_servers.add("math_solver")
        if any(k in q_low for k in ("sql", "sqlite", "database", "databases", "table", "tables", "insert", "query", "row", "rows", "db")):
            hint_servers.update(("sqlite_db", "mcp_sqlite_npx"))
        if any(k in q_low for k in ("git", "repo", "symbol", "symbols", "ast", "commit", "branch", "function", "class", "code", "pack", "codebase", "architecture")):
            hint_servers.add("code_intel")
        if _re.search(
            r"\b(?:ascii|figlet|banner|text\s+art|word\s+art|ascii\s+art|"
            r"feeling|feelings|mood|emotion|express\s+yourself|vibe|draw)\b",
            q_low,
        ):
            hint_servers.add("ascii_art")

        candidates: list[tuple[int, str]] = []
        for sname in self._servers:
            if not self._is_server_in_cycle(
                sname,
                integration_manager=integration_manager,
                capability_registry=capability_registry,
                permission_policy=permission_policy,
            ):
                continue
            for t in self._tools_cache.get(sname, []):
                props = list(((t.input_schema or {}).get("properties") or {}).keys())
                args_str = ", ".join(props) if props else "none"
                desc = (t.description or "").strip().replace("\n", " ")[:120]
                line = f"- server={t.server_name} tool={t.name} args=[{args_str}]: {desc}"
                score = 15 if sname == "sqlite_db" and "sqlite_db" in hint_servers else (10 if sname in hint_servers else 0)
                if q_tokens:
                    hay_tokens = set(_re.findall(r"[a-z0-9_]+", line.lower()))
                    score += len(q_tokens & hay_tokens)
                candidates.append((score, line))

        if max_tools > 0 and len(candidates) > max_tools and q_low:
            candidates.sort(key=lambda item: item[0], reverse=True)
            candidates = candidates[:max_tools]
        return "\n".join(line for _, line in candidates)
