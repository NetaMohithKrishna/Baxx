"""Named fallback chains and the resolver that applies all gates.

A chain is an ordered list of "provider:model" strings. The resolver
walks the chain and returns ordered ResolutionEntry objects — the
usable candidates, with rejection reasons attached to skipped entries.

Gates applied in order (fail fast):
  1. Provider exists in registry
  2. Provider enabled
  3. Model exists on provider
  4. Model has required capability (if specified)
  5. Privacy level allows the provider
  6. Quota allows another call
  7. Health check passes (env var + /v1/models probe)
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .health import HealthChecker, HealthReport
from .models import ProviderSpec, ModelSpec
from .quota import QuotaTracker
from .registry import ProviderRegistry

logger = logging.getLogger(__name__)


from core.paths import CHAINS_FILE

DEFAULT_PATH = CHAINS_FILE
PRIVACY_LEVELS = ("local_only", "no_training", "any_free", "any")

_SEP = ":"


@dataclass
class ResolutionEntry:
    provider: ProviderSpec
    model: ModelSpec
    reason: str  # "primary", "fallback:quota", etc.


@dataclass
class Rejection:
    provider_name: str
    model_id: str
    reason: str


@dataclass
class ChainResolution:
    chain_name: str
    entries: list[ResolutionEntry]
    rejections: list[Rejection] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.entries)

    def format(self) -> str:
        lines = [f"Chain {self.chain_name!r}:"]
        for i, e in enumerate(self.entries, 1):
            lines.append(
                f"  {i}. {e.provider.name}:{e.model.id}  ({e.reason})"
            )
        for r in self.rejections:
            lines.append(
                f"  [rejected] {r.provider_name}:{r.model_id}  ({r.reason})"
            )
        if not self.entries:
            lines.append("  (no usable candidates)")
        return "\n".join(lines)


class ChainManager:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self._chains: dict[str, list[str]] = {}
        self._default: str = "default"
        self._load()

    def _load(self) -> None:
        self._chains.clear()
        if not self.path.exists():
            self._seed_defaults()
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Cannot read %s: %s", self.path, exc)
            self._seed_defaults()
            return

        for name, entries in (data.get("chains") or {}).items():
            if isinstance(entries, list):
                self._chains[name] = [str(e) for e in entries]
        self._default = str(data.get("default_chain", "default"))

    def _seed_defaults(self) -> None:
        """If no chains file exists, seed with sensible defaults.

        Cloud fallbacks are included but rejected by the resolver until
        their env vars are set (e.g., export GROQ_API_KEY=...).
        """
        self._chains = {
            "default": ["local:baxx-local-qwen2.5-7b"],
            "coding": [
                "local:baxx-local-qwen2.5-7b",
                "groq:openai/gpt-oss-120b",
            ],
            "fix": [
                "groq:openai/gpt-oss-120b",
                "cerebras:gpt-oss-120b",
                "local:baxx-local-qwen2.5-7b",
            ],
            "reasoning": [
                "groq:openai/gpt-oss-120b",
                "cerebras:gpt-oss-120b",
                "gemini:gemini-3.8-flash",
                "local:baxx-local-qwen2.5-7b",
            ],
            "chat": ["local:baxx-local-qwen2.5-7b"],
            "cheap": ["local:baxx-local-qwen2.5-7b"],
        }
        self._default = "default"

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "default_chain": self._default,
            "chains": self._chains,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_chains(self) -> list[str]:
        return sorted(self._chains.keys())

    def get(self, name: str) -> list[str]:
        return list(self._chains.get(name, []))

    def default_name(self) -> str:
        return self._default

    def set_default(self, name: str) -> None:
        if name not in self._chains:
            raise ValueError(f"Chain {name!r} does not exist")
        self._default = name
        self.save()

    def set_chain(self, name: str, entries: list[str]) -> None:
        if not name:
            raise ValueError("chain name required")
        for entry in entries:
            self._parse_entry(entry)  # raises if malformed
        self._chains[name] = list(entries)
        self.save()

    def remove_chain(self, name: str) -> None:
        if name == self._default:
            raise ValueError(f"Cannot remove default chain {name!r}")
        self._chains.pop(name, None)
        self.save()

    @staticmethod
    def _parse_entry(entry: str) -> tuple[str, str]:
        if _SEP not in entry:
            raise ValueError(
                f"chain entry must be 'provider:model', got {entry!r}"
            )
        provider, model = entry.split(_SEP, 1)
        if not provider or not model:
            raise ValueError(f"empty provider or model in {entry!r}")
        return provider, model


class ChainResolver:
    def __init__(
        self,
        registry: ProviderRegistry,
        chains: ChainManager,
        quota: QuotaTracker | None = None,
        health: HealthChecker | None = None,
        privacy_level: str | None = None,
        run_health_probe: bool = True,
    ):
        self.registry = registry
        self.chains = chains
        self.quota = quota or QuotaTracker()
        self.health = health or HealthChecker()
        self.privacy_level = (
            privacy_level
            or os.environ.get("BAXX_PRIVACY_LEVEL", "local_only")
        ).lower()
        if self.privacy_level not in PRIVACY_LEVELS:
            logger.warning(
                "Unknown BAXX_PRIVACY_LEVEL=%r, defaulting to local_only",
                self.privacy_level,
            )
            self.privacy_level = "local_only"
        self.run_health_probe = run_health_probe

    def resolve(
        self,
        chain_name: str | None = None,
        capability: str | None = None,
    ) -> ChainResolution:
        name = chain_name or self.chains.default_name()
        entries = self.chains.get(name)
        if not entries:
            return ChainResolution(
                chain_name=name,
                entries=[],
                rejections=[Rejection("", "", f"chain {name!r} not found")],
            )

        usable: list[ResolutionEntry] = []
        rejections: list[Rejection] = []

        for entry in entries:
            try:
                provider_name, model_id = ChainManager._parse_entry(entry)
            except ValueError as exc:
                rejections.append(Rejection("", entry, str(exc)))
                continue

            reason = self._gate(provider_name, model_id, capability)
            if isinstance(reason, Rejection):
                rejections.append(reason)
                continue

            provider = self.registry.get(provider_name)
            model = provider.get_model(model_id) if provider else None
            if provider and model:
                usable.append(ResolutionEntry(
                    provider=provider,
                    model=model,
                    reason=(
                        "primary" if not usable
                        else f"fallback:{len(usable) + 1}"
                    ),
                ))

        return ChainResolution(
            chain_name=name,
            entries=usable,
            rejections=rejections,
        )

    def _gate(
        self,
        provider_name: str,
        model_id: str,
        capability: str | None,
    ) -> str | Rejection:
        """Returns None on success, Rejection on failure."""

        # 1. Provider exists
        provider = self.registry.get(provider_name)
        if provider is None:
            return Rejection(provider_name, model_id, "provider not registered")

        # 2. Enabled
        if not provider.enabled:
            return Rejection(provider_name, model_id, "provider disabled")

        # 3. Model exists
        model = provider.get_model(model_id)
        if model is None:
            return Rejection(provider_name, model_id, "model not on provider")

        # 4. Capability
        if capability and capability not in model.capabilities:
            return Rejection(
                provider_name, model_id,
                f"missing capability {capability!r}",
            )

        # 5. Privacy
        if not self._privacy_ok(provider):
            return Rejection(
                provider_name, model_id,
                f"privacy {self.privacy_level!r} blocks provider",
            )

        # 6. Quota
        can_call, qreason = self.quota.can_call(
            provider_name, provider.rpm, provider.rpd,
        )
        if not can_call:
            return Rejection(provider_name, model_id, qreason)

        # 7. Health
        if self.run_health_probe or provider.api_key_env:
            if provider.api_key_env and not os.environ.get(provider.api_key_env):
                return Rejection(
                    provider_name, model_id,
                    f"env var {provider.api_key_env} not set",
                )
            if self.run_health_probe:
                report = self.health.check(provider)
                if not report.ok:
                    return Rejection(
                        provider_name, model_id,
                        f"unhealthy: {report.error or 'unknown'}",
                    )

        return "ok"

    def _privacy_ok(self, provider: ProviderSpec) -> bool:
        level = self.privacy_level
        if level == "any":
            return True
        if level == "any_free":
            return provider.cost_tier == "free"
        if level == "no_training":
            return not provider.training_uses_data
        if level == "local_only":
            return provider.api_key_env is None
        return False
