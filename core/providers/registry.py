"""File-backed provider registry."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .models import ModelSpec, ProviderSpec, validate_provider

logger = logging.getLogger(__name__)


DEFAULT_PATH = Path("data/providers/registry.json")


class RegistryError(Exception):
    """Raised for registry operations that cannot proceed."""


class ProviderRegistry:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self.audit_path = self.path.parent / "audit.jsonl"
        self._providers: dict[str, ProviderSpec] = {}
        self._load()

    def _load(self) -> None:
        self._providers.clear()
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RegistryError(f"Cannot read {self.path}: {exc}") from exc

        for name, entry in (data.get("providers") or {}).items():
            entry.setdefault("name", name)
            try:
                spec = ProviderSpec.from_dict(entry)
            except Exception as exc:
                logger.warning("Skipping malformed provider %r: %s", name, exc)
                continue
            self._providers[name] = spec

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "providers": {
                name: spec.to_dict()
                for name, spec in self._providers.items()
            },
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _audit(self, action: str, **fields: Any) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        line = {"ts": time.time(), "action": action, **fields}
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def list(self) -> list[ProviderSpec]:
        return sorted(
            self._providers.values(),
            key=lambda p: (not p.enabled, p.name),
        )

    def get(self, name: str) -> ProviderSpec | None:
        return self._providers.get(name)

    def exists(self, name: str) -> bool:
        return name in self._providers

    def add(self, spec: ProviderSpec, replace: bool = False) -> ProviderSpec:
        errors = validate_provider(spec)
        if errors:
            raise RegistryError("Invalid provider spec: " + "; ".join(errors))
        if spec.name in self._providers and not replace:
            raise RegistryError(
                f"Provider {spec.name!r} already exists (pass replace=True)"
            )
        if spec.api_key_env and not os.environ.get(spec.api_key_env):
            logger.warning(
                "Provider %s added but env var %s is not set",
                spec.name, spec.api_key_env,
            )
        self._providers[spec.name] = spec
        self._save()
        self._audit("add" if not replace else "replace", provider=spec.name)
        return spec

    def remove(self, name: str) -> None:
        if name not in self._providers:
            raise RegistryError(f"Provider {name!r} not found")
        del self._providers[name]
        self._save()
        self._audit("remove", provider=name)

    def enable(self, name: str) -> None:
        p = self._providers.get(name)
        if p is None:
            raise RegistryError(f"Provider {name!r} not found")
        p.enabled = True
        self._save()
        self._audit("enable", provider=name)

    def disable(self, name: str) -> None:
        p = self._providers.get(name)
        if p is None:
            raise RegistryError(f"Provider {name!r} not found")
        p.enabled = False
        self._save()
        self._audit("disable", provider=name)

    def reload(self) -> None:
        self._load()
        self._audit("reload")


def default_registry() -> ProviderRegistry:
    """Load registry; seed with local provider if empty."""
    reg = ProviderRegistry()
    if not reg.list():
        reg.add(ProviderSpec(
            name="local",
            display_name="Local llama-server",
            base_url="http://127.0.0.1:8080/v1",
            api_key_env=None,
            training_uses_data=False,
            cost_tier="free",
            models=[ModelSpec(
                id="baxx-local-qwen2.5-7b",
                display_name="Qwen 2.5 7B",
                context=32768,
                capabilities=["chat", "coding", "reasoning", "synthesis"],
                tags=["local", "private"],
            )],
        ))
    return reg
