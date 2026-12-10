"""Data models for Baxx MCP (Model Context Protocol) integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class MCPServerConfig:
    """Configuration for an external MCP server (stdio or Streamable HTTP)."""

    name: str
    transport: str = "stdio"  # "stdio" | "http"
    command: list[str] = field(default_factory=list)
    url: str = ""
    env: dict[str, str] = field(default_factory=dict)
    vault_env: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    timeout: float = 30.0
    description: str = ""
    allow_network: bool = False
    ro_paths: list[str] = field(default_factory=list)
    rw_paths: list[str] = field(default_factory=list)

    def validate(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("MCP server name cannot be empty.")
        if self.transport not in ("stdio", "http"):
            raise ValueError(f"Unsupported MCP transport: {self.transport!r}")
        if self.transport == "stdio" and not self.command:
            raise ValueError(f"MCP stdio server {self.name!r} requires a command.")
        if self.transport == "http" and not self.url:
            raise ValueError(f"MCP http server {self.name!r} requires a url.")
        for p in (*self.ro_paths, *self.rw_paths):
            if str(p).strip() == "/":
                raise ValueError("Mounting filesystem root '/' in MCP config is disallowed.")
        for env_var, ref in self.vault_env.items():
            if not str(env_var).strip():
                raise ValueError("vault_env variable name cannot be empty.")
            if not str(ref).strip().startswith("vault://"):
                raise ValueError(f"vault_env reference for {env_var!r} must start with 'vault://'.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "transport": self.transport,
            "command": list(self.command),
            "url": self.url,
            "env": dict(self.env),
            "vault_env": dict(self.vault_env),
            "headers": dict(self.headers),
            "enabled": bool(self.enabled),
            "timeout": float(self.timeout),
            "description": self.description,
            "allow_network": bool(self.allow_network),
            "ro_paths": list(self.ro_paths),
            "rw_paths": list(self.rw_paths),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MCPServerConfig:
        return cls(
            name=str(data["name"]),
            transport=str(data.get("transport") or ("http" if data.get("url") else "stdio")),
            command=[str(x) for x in (data.get("command") or [])],
            url=str(data.get("url") or ""),
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            vault_env={str(k): str(v) for k, v in (data.get("vault_env") or {}).items()},
            headers={str(k): str(v) for k, v in (data.get("headers") or {}).items()},
            enabled=bool(data.get("enabled", True)),
            timeout=float(data.get("timeout", 30.0)),
            description=str(data.get("description") or ""),
            allow_network=bool(data.get("allow_network", False)),
            ro_paths=[str(x) for x in (data.get("ro_paths") or [])],
            rw_paths=[str(x) for x in (data.get("rw_paths") or [])],
        )


@dataclass(frozen=True)
class MCPToolSpec:
    """Metadata and JSON schema for one tool exposed by an MCP server."""

    server_name: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)

    @property
    def qualified_name(self) -> str:
        return f"mcp.{self.server_name}.{self.name}"

    @property
    def capability(self) -> str:
        return f"mcp:{self.server_name}:{self.name}"

    @property
    def baxx_tool_name(self) -> str:
        return f"mcp:{self.server_name}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "server_name": self.server_name,
            "name": self.name,
            "description": self.description,
            "input_schema": dict(self.input_schema),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MCPToolSpec:
        return cls(
            server_name=str(data["server_name"]),
            name=str(data["name"]),
            description=str(data.get("description") or ""),
            input_schema=dict(data.get("input_schema") or {}),
        )


@dataclass
class MCPCallResult:
    """Normalized outcome of calling an MCP tool."""

    ok: bool
    server_name: str
    tool_name: str
    text: str = ""
    raw_content: list[dict[str, Any]] = field(default_factory=list)
    is_error: bool = False
    error: str | None = None
