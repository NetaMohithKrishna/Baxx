"""Category-first tool plugin system: CategorySpec, CategoryToolResult, preflight, and ToolHub loader.

Enforces:
  1. Fail-closed schema validation at load time (no runtime surprises).
  2. Zero-warning preflight checks (missing optional binaries/imports mark `status="degraded"`).
  3. Automatic ToolSpec registration into `ToolHub` (`_by_domain` / `_by_capability`).
  4. Hard human-only lock on `install` categories inside `autonomous_turn_guard()`.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from core.config import BASE_DIR
from core.installer.guard import assert_human_install_allowed
from core.tool_hub import ToolHub, ToolSpec

logger = logging.getLogger(__name__)

BUILTIN_CATEGORIES_DIR = BASE_DIR / "core" / "categories"

TrustTier = Literal["offline", "sandboxed_net", "human_gated_install"]
SideEffect = Literal["read", "write", "exec", "install"]
AdapterKind = Literal["builtin", "mcp_stdio", "http_api"]
SandboxRunner = Literal["none", "bwrap"]
CategoryHealth = Literal["ready", "degraded", "unavailable", "locked"]
ToolErrorCode = Literal[
    "PERMISSION_DENIED",
    "MISSING_DEP",
    "TIMEOUT",
    "INVALID_ARGS",
    "SANDBOX_BLOCKED",
    "RUNTIME_ERROR",
]
CategoryToolResultSource = Literal["builtin", "mcp", "adapter"]

_FORBIDDEN_MOUNTS = {".", "./", "/", "data", "data/", ".git", ".git/"}


class CategoryValidationError(ValueError):
    """Raised when a category manifest violates the CategorySpec contract."""


class CategoryToolResult(BaseModel):
    """Unified structured execution envelope so local 7B models and traces never choke on raw tracebacks."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    data: dict[str, Any] | str | None = None
    error_code: ToolErrorCode | None = None
    error: str | None = None
    retryable: bool = False
    source: CategoryToolResultSource = "builtin"

    @classmethod
    def success(
        cls,
        data: dict[str, Any] | str | None,
        *,
        source: CategoryToolResultSource = "builtin",
    ) -> "CategoryToolResult":
        return cls(ok=True, data=data, source=source)

    @classmethod
    def failure(
        cls,
        error_code: ToolErrorCode,
        error: str,
        *,
        retryable: bool = False,
        source: CategoryToolResultSource = "builtin",
    ) -> "CategoryToolResult":
        return cls(ok=False, data=None, error_code=error_code, error=error, retryable=retryable, source=source)


class SandboxSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    runner: SandboxRunner = "bwrap"
    unshare_net: bool = True
    ro_mounts: tuple[str, ...] = ()
    rw_mounts: tuple[str, ...] = ()

    @field_validator("ro_mounts", "rw_mounts", mode="before")
    @classmethod
    def _validate_mounts(cls, value: Any) -> tuple[str, ...]:
        if not value:
            return ()
        cleaned: list[str] = []
        for raw in value:
            item = str(raw or "").strip()
            norm = item.rstrip("/") if item not in ("/", "./") else item
            if (
                not item
                or item in _FORBIDDEN_MOUNTS
                or norm in _FORBIDDEN_MOUNTS
                or item.startswith("/")
                or ".." in Path(item).parts
                or item.startswith("data/")
                or item == ".git"
            ):
                raise ValueError(f"Unsafe sandbox mount {item!r}: repo root, absolute paths, .git, and data/ are forbidden.")
            cleaned.append(item)
        return tuple(cleaned)


class PreflightSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    check_imports: tuple[str, ...] = ()
    check_binaries: tuple[str, ...] = ()
    env_required: tuple[str, ...] = ()


class AdapterSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: AdapterKind = "builtin"
    entrypoint: str = ""
    package: str = ""

    @field_validator("entrypoint", "package", mode="before")
    @classmethod
    def _strip_str(cls, value: Any) -> str:
        return str(value or "").strip()


class CategoryToolEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    capabilities: tuple[str, ...] = ()
    description: str = ""
    priority: int = 100

    @field_validator("name", mode="before")
    @classmethod
    def _require_name(cls, value: Any) -> str:
        s = str(value or "").strip()
        if not s:
            raise ValueError("Tool name must be non-empty.")
        return s


class CategorySpec(BaseModel):
    """Declarative manifest contract for a Baxx tool category."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    category: str
    version: int = 1
    trust_tier: TrustTier = "offline"
    default_enabled: bool = True
    side_effect: SideEffect = "read"
    requires_approval: bool = False
    allow_network: bool = False
    description: str = ""
    sandbox: SandboxSpec = Field(default_factory=SandboxSpec)
    preflight: PreflightSpec = Field(default_factory=PreflightSpec)
    adapter: AdapterSpec = Field(default_factory=AdapterSpec)
    tools: tuple[CategoryToolEntry, ...] = ()

    @field_validator("category", mode="before")
    @classmethod
    def _clean_cat(cls, value: Any) -> str:
        s = str(value or "").strip().lower()
        if not s:
            raise ValueError("Category name must be non-empty.")
        return s

    @model_validator(mode="after")
    def _enforce_security_invariants(self) -> "CategorySpec":
        if self.trust_tier == "offline" and self.allow_network:
            raise ValueError(f"Category {self.category!r} has trust_tier='offline' and cannot set allow_network=True.")
        if self.trust_tier == "offline" and self.sandbox.runner == "bwrap" and not self.sandbox.unshare_net:
            raise ValueError(f"Category {self.category!r} has trust_tier='offline' and must keep sandbox.unshare_net=True.")
        if self.side_effect == "install" and not self.requires_approval:
            raise ValueError(f"Category {self.category!r} has side_effect='install' and must set requires_approval=True.")
        if self.adapter.kind == "builtin" and not self.adapter.entrypoint:
            raise ValueError(f"Category {self.category!r} uses adapter.kind='builtin' and requires adapter.entrypoint.")
        if self.adapter.kind == "mcp_stdio" and self.trust_tier == "offline" and self.adapter.package:
            if "@" not in self.adapter.package.lstrip("@"):
                raise ValueError(
                    f"Offline mcp_stdio category {self.category!r} must pin package version (e.g. pkg@1.2.3), "
                    f"got {self.adapter.package!r}."
                )
        seen: set[str] = set()
        for t in self.tools:
            if t.name in seen:
                raise ValueError(f"Duplicate tool name {t.name!r} inside category {self.category!r}.")
            seen.add(t.name)
        return self


@dataclass
class CategoryRecord:
    spec: CategorySpec
    status: CategoryHealth
    reason: str = "ok"
    missing_imports: list[str] = field(default_factory=list)
    missing_binaries: list[str] = field(default_factory=list)
    missing_env: list[str] = field(default_factory=list)
    manifest_path: str = ""
    registered_tools: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.spec.category,
            "version": self.spec.version,
            "trust_tier": self.spec.trust_tier,
            "side_effect": self.spec.side_effect,
            "default_enabled": self.spec.default_enabled,
            "requires_approval": self.spec.requires_approval,
            "status": self.status,
            "reason": self.reason,
            "missing_imports": list(self.missing_imports),
            "missing_binaries": list(self.missing_binaries),
            "missing_env": list(self.missing_env),
            "registered_tools": list(self.registered_tools),
            "manifest_path": self.manifest_path,
        }


def run_preflight(spec: CategorySpec) -> tuple[CategoryHealth, str, list[str], list[str], list[str]]:
    """Run zero-warning preflight checks for imports, binaries, and required env vars."""
    missing_imports: list[str] = []
    missing_binaries: list[str] = []
    missing_env: list[str] = []

    for mod_name in spec.preflight.check_imports:
        if importlib.util.find_spec(mod_name) is None:
            missing_imports.append(mod_name)

    for binary in spec.preflight.check_binaries:
        if shutil.which(binary) is None:
            missing_binaries.append(binary)

    for env_key in spec.preflight.env_required:
        if not os.environ.get(env_key):
            missing_env.append(env_key)

    if missing_imports or missing_binaries or missing_env:
        parts: list[str] = []
        if missing_imports:
            parts.append(f"missing_imports={','.join(missing_imports)}")
        if missing_binaries:
            parts.append(f"missing_binaries={','.join(missing_binaries)}")
        if missing_env:
            parts.append(f"missing_env={','.join(missing_env)}")
        return "degraded", "; ".join(parts), missing_imports, missing_binaries, missing_env

    if spec.side_effect == "install" or not spec.default_enabled:
        return "locked", "requires_explicit_enable_or_approval", [], [], []

    return "ready", "ok", [], [], []


def _resolve_entrypoint_exists(entrypoint: str) -> tuple[bool, str]:
    """Validate `module.path:attr` exists without emitting warnings or crashing on optional deps."""
    mod_path, sep, attr = entrypoint.partition(":")
    if not mod_path:
        return False, "empty_entrypoint"
    try:
        mod = importlib.import_module(mod_path)
    except ImportError as exc:
        return False, f"import_failed:{exc}"
    if sep and attr and not hasattr(mod, attr):
        return False, f"missing_attr:{attr}"
    return True, "ok"


def parse_category_manifest(path: Path) -> CategorySpec:
    """Parse and validate a single YAML category manifest."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise CategoryValidationError(f"Failed reading category manifest {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise CategoryValidationError(f"Category manifest {path} must be a YAML mapping.")
    try:
        return CategorySpec.model_validate(raw)
    except ValueError as exc:
        raise CategoryValidationError(f"Invalid category manifest {path}: {exc}") from exc


def provision_category_install(spec: CategorySpec, *, human_confirmed: bool = False) -> CategoryToolResult:
    """Human-only gate for provisioning an `install` category; always blocked inside autonomous turns."""
    try:
        assert_human_install_allowed(f"category_install:{spec.category}", human_confirmed=human_confirmed)
    except PermissionError as exc:
        return CategoryToolResult.failure("PERMISSION_DENIED", str(exc), retryable=False, source="adapter")
    return CategoryToolResult.success({"category": spec.category, "status": "approved"}, source="adapter")


def validate_pack_with_category(pack: dict[str, Any]) -> CategorySpec:
    """Validate an installer catalog pack dict through the exact same `CategorySpec` rules."""
    kind = str(pack.get("kind") or "local_python")
    allow_net = bool(pack.get("allow_network", False))
    trust_tier: TrustTier = "sandboxed_net" if allow_net else "offline"
    ro_sub = str(pack.get("ro_subpath") or "").strip()
    ro_mounts = (ro_sub,) if ro_sub and ro_sub != "." else ()
    adapter_kind: AdapterKind = "mcp_stdio" if kind in ("npx", "local_python") else "http_api"
    spec_dict: dict[str, Any] = {
        "category": str(pack.get("category") or "custom"),
        "version": 1,
        "trust_tier": trust_tier,
        "default_enabled": False,
        "side_effect": "read",
        "requires_approval": True,
        "allow_network": allow_net,
        "description": str(pack.get("description") or ""),
        "sandbox": {
            "runner": "bwrap",
            "unshare_net": not allow_net,
            "ro_mounts": ro_mounts,
            "rw_mounts": [],
        },
        "adapter": {
            "kind": adapter_kind,
            "package": str(pack.get("package") or ""),
        },
        "tools": [
            {
                "name": str(pack.get("name") or pack.get("id") or "unnamed_pack"),
                "capabilities": tuple(pack.get("tools_preview") or ()),
                "description": str(pack.get("description") or ""),
            }
        ],
    }
    return CategorySpec.model_validate(spec_dict)


def load_categories(
    *,
    manifest_dirs: tuple[Path, ...] | None = None,
    tool_hub: ToolHub | None = None,
    strict_warnings: bool = True,
    verify_entrypoints: bool = False,
) -> dict[str, CategoryRecord]:
    """Discover, validate, preflight, and register category manifests into `ToolHub`.

    Raises `CategoryValidationError` on invalid manifests or duplicate tool names across categories.
    Never emits Python warnings when optional dependencies are absent (`status="degraded"`).
    """
    _ = strict_warnings
    dirs = manifest_dirs if manifest_dirs is not None else (BUILTIN_CATEGORIES_DIR,)
    records: dict[str, CategoryRecord] = {}
    seen_tool_names: dict[str, str] = {}

    for directory in dirs:
        dpath = Path(directory)
        if not dpath.is_dir():
            continue
        for yml in sorted(dpath.glob("*.yaml")):
            spec = parse_category_manifest(yml)
            if spec.category in records:
                raise CategoryValidationError(
                    f"Duplicate category {spec.category!r} in {yml} (already defined in {records[spec.category].manifest_path})."
                )
            for t in spec.tools:
                if t.name in seen_tool_names:
                    raise CategoryValidationError(
                        f"Duplicate tool name {t.name!r} in category {spec.category!r} "
                        f"(already registered by {seen_tool_names[t.name]!r})."
                    )
                seen_tool_names[t.name] = spec.category

            status, reason, miss_imp, miss_bin, miss_env = run_preflight(spec)
            if verify_entrypoints and spec.adapter.kind == "builtin" and status == "ready":
                ok_ep, ep_reason = _resolve_entrypoint_exists(spec.adapter.entrypoint)
                if not ok_ep:
                    status = "degraded"
                    reason = ep_reason

            registered: list[str] = []
            if tool_hub is not None and status == "ready":
                src = "mcp" if spec.adapter.kind == "mcp_stdio" else "builtin"
                for t in spec.tools:
                    tool_spec = ToolSpec(
                        name=t.name,
                        domain=spec.category,
                        capabilities=t.capabilities,
                        side_effect_level=spec.side_effect,
                        source=src,
                        description=t.description or spec.description,
                        priority=t.priority,
                        enabled=spec.default_enabled,
                    )
                    tool_hub.register_tool(tool_spec, sync_legacy=False)
                    registered.append(t.name)

            records[spec.category] = CategoryRecord(
                spec=spec,
                status=status,
                reason=reason,
                missing_imports=miss_imp,
                missing_binaries=miss_bin,
                missing_env=miss_env,
                manifest_path=str(yml),
                registered_tools=registered,
            )
            logger.debug("Category %s loaded: status=%s reason=%s", spec.category, status, reason)

    return records
