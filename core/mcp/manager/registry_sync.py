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




class _RegistrySyncMixin:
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
