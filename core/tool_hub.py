"""Unified ToolSpec contract and ToolHub facade collapsing Baxx's tool-lifecycle layers.

Unifies:
  IntegrationRegistry / IntegrationManager
  CapabilityRegistry
  ActivationManager
  ToolGate (fail-closed execution choke point)

Callers get one O(1) indexed contract for registration, domain filtering (keeping small local
models' context windows clean), and fail-closed execution — without deleting legacy managers yet.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger(__name__)

SideEffectLevel = Literal["read", "write", "exec", "install"]
ToolSource = Literal["builtin", "mcp", "repo", "api"]


class ToolSpec(BaseModel):
    """Single canonical contract describing any Baxx tool (built-in, MCP, repo, or Web API)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    name: str
    domain: str = "general"
    capabilities: tuple[str, ...] = ()
    side_effect_level: SideEffectLevel = "read"
    source: ToolSource = "builtin"
    description: str = ""
    resource_name: str = ""
    priority: int = 100
    version: str = ""
    enabled: bool = True
    schema_def: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "domain", mode="before")
    @classmethod
    def _clean_ident(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("ToolSpec name and domain must be non-empty")
        return s

    @field_validator("capabilities", mode="before")
    @classmethod
    def _norm_caps(cls, v: Any) -> tuple[str, ...]:
        if not v:
            return ()
        return tuple(str(c).strip() for c in v if str(c).strip())

    def model_post_init(self, __context: Any) -> None:
        if not self.resource_name:
            object.__setattr__(self, "resource_name", self.name)


class ToolExecutionError(PermissionError):
    """Raised when ToolHub blocks a tool call at the fail-closed execution choke point."""


class ToolHub:
    """Single-entry-point, O(1)-indexed registry and fail-closed execution gate for Baxx tools."""

    def __init__(
        self,
        *,
        integration_manager: Any = None,
        capability_registry: Any = None,
        activation_manager: Any = None,
        tool_gate: Any = None,
    ) -> None:
        self.integration_manager = integration_manager
        self.capability_registry = capability_registry
        self.activation_manager = activation_manager
        self.tool_gate = tool_gate

        self._specs: dict[str, ToolSpec] = {}
        self._by_capability: dict[str, list[ToolSpec]] = {}
        self._by_domain: dict[str, list[ToolSpec]] = {}

    # ------------------------------------------------------------------
    # Registration (single call instead of 4 separate manager calls)
    # ------------------------------------------------------------------

    def register_tool(self, spec: ToolSpec, *, sync_legacy: bool = True) -> ToolSpec:
        """Idempotently register a ToolSpec in O(1) memory indexes and optionally sync legacy stores."""
        prev = self._specs.get(spec.name)
        if prev is not None:
            self._unindex(prev)
        self._specs[spec.name] = spec
        self._index(spec)

        if sync_legacy:
            self._sync_legacy_registries(spec)
        return spec

    def _index(self, spec: ToolSpec) -> None:
        dom_list = self._by_domain.setdefault(spec.domain, [])
        dom_list.append(spec)
        dom_list.sort(key=lambda s: s.priority, reverse=True)
        for cap in spec.capabilities:
            cap_list = self._by_capability.setdefault(cap, [])
            cap_list.append(spec)
            cap_list.sort(key=lambda s: s.priority, reverse=True)

    def _unindex(self, spec: ToolSpec) -> None:
        if spec.domain in self._by_domain:
            self._by_domain[spec.domain] = [s for s in self._by_domain[spec.domain] if s.name != spec.name]
        for cap in spec.capabilities:
            if cap in self._by_capability:
                self._by_capability[cap] = [s for s in self._by_capability[cap] if s.name != spec.name]

    def _sync_legacy_registries(self, spec: ToolSpec) -> None:
        im = self.integration_manager
        cr = self.capability_registry
        act = self.activation_manager
        try:
            if im is not None and hasattr(im, "is_integrated") and not im.is_integrated(spec.name):
                rec = im.registry.get(spec.name)
                if rec is None:
                    im.discover(
                        spec.name,
                        version=spec.version,
                        description=spec.description or f"{spec.source} {spec.name} tool",
                    )
                im.proposal(spec.name)
                im.approve(spec.name, capabilities=list(spec.capabilities))
                im.registry.mark_integrated(spec.name)

            if cr is not None:
                for cap in spec.capabilities:
                    try:
                        cr.register(
                            capability=cap,
                            tool_name=spec.name,
                            resource_name=spec.resource_name or spec.name,
                            priority=spec.priority,
                        )
                    except Exception as exc:
                        logger.debug("Legacy capability register skipped for %s.%s: %s", spec.name, cap, exc)

            if act is not None and hasattr(act, "activate_tool") and hasattr(act, "is_active"):
                if not act.is_active(spec.name):
                    act.activate_tool(spec.name, list(spec.capabilities))
        except Exception as exc:
            logger.debug("Legacy registry sync skipped for %s: %s", spec.name, exc)

    # ------------------------------------------------------------------
    # Fast O(1) lookup & domain filtering (prevents 7B context bloat)
    # ------------------------------------------------------------------

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def has_tool(self, name: str) -> bool:
        """Return True if a tool with `name` is currently indexed in ToolHub."""
        return name in self._specs

    def unregister_tool(self, name: str) -> ToolSpec | None:
        """Remove a tool from ToolHub and clean its domain and capability indexes."""
        spec = self._specs.pop(name, None)
        if spec is None:
            return None
        self._unindex(spec)
        if spec.domain in self._by_domain and not self._by_domain[spec.domain]:
            del self._by_domain[spec.domain]
        for cap in spec.capabilities:
            if cap in self._by_capability and not self._by_capability[cap]:
                del self._by_capability[cap]
        return spec

    def list_all(self, *, enabled_only: bool = True) -> list[ToolSpec]:
        vals = self._specs.values()
        return [s for s in vals if s.enabled] if enabled_only else list(vals)

    def list_for_domain(self, domain: str, *, enabled_only: bool = True) -> list[ToolSpec]:
        items = self._by_domain.get(domain, ())
        return [s for s in items if s.enabled] if enabled_only else list(items)

    def providers(self, capability: str, *, enabled_only: bool = True) -> list[ToolSpec]:
        items = self._by_capability.get(capability, ())
        return [s for s in items if s.enabled] if enabled_only else list(items)

    def select_for_prompt(
        self,
        *,
        domain: str | None = None,
        max_tools: int = 8,
    ) -> list[ToolSpec]:
        """Return a bounded, priority-ordered tool slice for small local LLM prompts."""
        pool = self.list_for_domain(domain) if domain else self.list_all()
        return pool[: max(1, int(max_tools))]

    # ------------------------------------------------------------------
    # Single fail-closed execution choke point
    # ------------------------------------------------------------------

    def check_access(
        self,
        name: str,
        *,
        capability: str | None = None,
        detail: str = "",
        human_confirmed: bool = False,
    ) -> tuple[bool, str]:
        """Evaluate access policy through the single canonical `authorize_tool_access` choke point."""
        from core.integration.tool_gate import authorize_tool_access

        spec = self._specs.get(name)
        if spec is not None and not spec.enabled:
            return False, "tool:disabled"

        return authorize_tool_access(
            self.tool_gate,
            name,
            capability=capability,
            detail=detail,
            side_effect_level=spec.side_effect_level if spec is not None else None,
            human_confirmed=human_confirmed,
        )

    def execute(
        self,
        name: str,
        fn: Callable[..., Any],
        *args: Any,
        capability: str | None = None,
        detail: str = "",
        human_confirmed: bool = False,
        workflow: str = "interactive",
        **kwargs: Any,
    ) -> Any:
        """Execute `fn(*args, **kwargs)` strictly through ToolHub's fail-closed gate."""
        allowed, reason = self.check_access(
            name,
            capability=capability,
            detail=detail,
            human_confirmed=human_confirmed,
        )
        im = self.integration_manager
        cap_label = capability or name
        if not allowed:
            if im is not None and hasattr(im, "record_usage"):
                try:
                    im.record_usage(name=name, capability=cap_label, workflow=workflow, success=False)
                except Exception as exc:
                    logger.debug("record_usage failed on block for %s: %s", name, exc)
            raise ToolExecutionError(f"Execution blocked: {name} ({reason})")

        try:
            result = fn(*args, **kwargs)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            if im is not None and hasattr(im, "record_usage"):
                try:
                    im.record_usage(name=name, capability=cap_label, workflow=workflow, success=False)
                except Exception as exc:
                    logger.debug("record_usage failed on error for %s: %s", name, exc)
            raise

        if im is not None and hasattr(im, "record_usage"):
            try:
                im.record_usage(name=name, capability=cap_label, workflow=workflow, success=True)
            except Exception as exc:
                logger.debug("record_usage failed on success for %s: %s", name, exc)
        return result

    def snapshot(self) -> dict[str, Any]:
        """Lightweight summary of registered tools by domain, source, and side-effect level."""
        by_domain: dict[str, int] = {}
        by_effect: dict[str, int] = {}
        by_source: dict[str, int] = {}
        for s in self._specs.values():
            by_domain[s.domain] = by_domain.get(s.domain, 0) + 1
            by_effect[s.side_effect_level] = by_effect.get(s.side_effect_level, 0) + 1
            by_source[s.source] = by_source.get(s.source, 0) + 1
        return {
            "total": len(self._specs),
            "enabled": sum(1 for s in self._specs.values() if s.enabled),
            "by_domain": by_domain,
            "by_side_effect": by_effect,
            "by_source": by_source,
        }
