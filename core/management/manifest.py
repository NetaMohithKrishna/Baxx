from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CapabilityDeclaration:
    """A capability declared by a managed package."""

    name: str
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
        }


@dataclass(frozen=True)
class PackageRequirements:
    """Runtime requirements declared by a managed package."""

    network: bool = False
    models: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "models": self.models,
        }


@dataclass(frozen=True)
class PackageManifest:
    """
    Standard metadata describing a Baxx managed package.

    A manifest is descriptive only.

    Declaring a capability does NOT authorize or activate it.

    provider_id explicitly identifies the integration/provider
    associated with this package. Baxx must not infer this
    relationship from package id, entrypoint, or capability names.
    """

    id: str
    type: str
    version: str
    description: str = ""
    entrypoint: str = ""
    provider_id: str = ""

    capabilities: tuple[CapabilityDeclaration, ...] = field(
        default_factory=tuple
    )

    requirements: PackageRequirements = field(
        default_factory=PackageRequirements
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "version": self.version,
            "description": self.description,
            "entrypoint": self.entrypoint,
            "provider_id": self.provider_id,
            "capabilities": [
                capability.to_dict()
                for capability in self.capabilities
            ],
            "requirements": self.requirements.to_dict(),
        }
