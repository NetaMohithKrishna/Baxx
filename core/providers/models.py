"""Provider and model data structures. Pure data + validation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


COST_TIERS = ("free", "paid-cheap", "paid-standard")

CAPABILITIES = (
    "chat", "coding", "reasoning", "synthesis",
    "classification", "vision", "large-context",
)


@dataclass
class ModelSpec:
    id: str
    display_name: str = ""
    context: int = 0
    capabilities: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "context": self.context,
            "capabilities": list(self.capabilities),
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ModelSpec":
        return cls(
            id=str(data["id"]),
            display_name=str(data.get("display_name", "")),
            context=int(data.get("context", 0) or 0),
            capabilities=list(data.get("capabilities", [])),
            tags=list(data.get("tags", [])),
        )


@dataclass
class ProviderSpec:
    name: str
    display_name: str = ""
    base_url: str = ""
    api_key_env: str | None = None
    training_uses_data: bool = False
    cost_tier: str = "free"
    rpm: int = 0
    rpd: int = 0
    enabled: bool = True
    models: list[ModelSpec] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "base_url": self.base_url,
            "api_key_env": self.api_key_env,
            "training_uses_data": self.training_uses_data,
            "cost_tier": self.cost_tier,
            "rpm": self.rpm,
            "rpd": self.rpd,
            "enabled": self.enabled,
            "models": [m.to_dict() for m in self.models],
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ProviderSpec":
        return cls(
            name=str(data["name"]),
            display_name=str(data.get("display_name", "")),
            base_url=str(data.get("base_url", "")),
            api_key_env=data.get("api_key_env"),
            training_uses_data=bool(data.get("training_uses_data", False)),
            cost_tier=str(data.get("cost_tier", "free")),
            rpm=int(data.get("rpm", 0) or 0),
            rpd=int(data.get("rpd", 0) or 0),
            enabled=bool(data.get("enabled", True)),
            models=[ModelSpec.from_dict(m) for m in data.get("models", [])],
            notes=str(data.get("notes", "")),
        )

    def get_model(self, model_id: str) -> ModelSpec | None:
        for m in self.models:
            if m.id == model_id:
                return m
        return None


def validate_provider(spec: ProviderSpec) -> list[str]:
    errors: list[str] = []

    if not spec.name:
        errors.append("name is required")
    elif not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", spec.name):
        errors.append("name must be lowercase letters/digits/underscore")

    if not spec.base_url:
        errors.append("base_url is required")
    elif not re.match(r"^https?://", spec.base_url):
        errors.append("base_url must start with http:// or https://")

    if spec.api_key_env is not None:
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", spec.api_key_env):
            errors.append("api_key_env must be uppercase env-var name")

    if spec.cost_tier not in COST_TIERS:
        errors.append(f"cost_tier must be one of {COST_TIERS}")

    if spec.rpm < 0:
        errors.append("rpm must be >= 0")
    if spec.rpd < 0:
        errors.append("rpd must be >= 0")

    if not spec.models:
        errors.append("models must contain at least one entry")

    seen_ids: set[str] = set()
    for m in spec.models:
        if not m.id:
            errors.append("model id required")
            continue
        if m.id in seen_ids:
            errors.append(f"duplicate model id: {m.id!r}")
        seen_ids.add(m.id)
        if not m.capabilities:
            errors.append(f"model {m.id!r} must declare >= 1 capability")
        for cap in m.capabilities:
            if cap not in CAPABILITIES:
                errors.append(f"model {m.id!r}: unknown capability {cap!r}")

    return errors
