from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActivationState(str, Enum):
    """Runtime activation state of a managed package."""

    NOT_ACTIVATED = "not_activated"
    ACTIVATING = "activating"
    ACTIVE = "active"
    FAILED = "failed"
    DEACTIVATING = "deactivating"
    INACTIVE = "inactive"


@dataclass(frozen=True)
class ActivationBinding:
    """Capability binding selected during activation."""

    capability: str
    tool_name: str
    resource_name: str
    priority: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "tool_name": self.tool_name,
            "resource_name": self.resource_name,
            "priority": self.priority,
        }


@dataclass
class ActivationRecord:
    """Runtime activation record for a managed package."""

    package_id: str
    state: ActivationState = ActivationState.NOT_ACTIVATED

    activated_capabilities: list[str] = field(
        default_factory=list
    )

    bindings: list[ActivationBinding] = field(
        default_factory=list
    )

    resources_started: list[str] = field(
        default_factory=list
    )

    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "state": self.state.value,
            "activated_capabilities": list(
                self.activated_capabilities
            ),
            "bindings": [
                binding.to_dict()
                for binding in self.bindings
            ],
            "resources_started": list(
                self.resources_started
            ),
            "last_error": self.last_error,
        }


@dataclass
class ActivationResult:
    """Result returned by an activation attempt."""

    package_id: str
    state: ActivationState
    success: bool

    message: str = ""

    activated_capabilities: list[str] = field(
        default_factory=list
    )

    bindings: list[ActivationBinding] = field(
        default_factory=list
    )

    resources_started: list[str] = field(
        default_factory=list
    )

    errors: list[str] = field(
        default_factory=list
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "state": self.state.value,
            "success": self.success,
            "message": self.message,
            "activated_capabilities": list(
                self.activated_capabilities
            ),
            "bindings": [
                binding.to_dict()
                for binding in self.bindings
            ],
            "resources_started": list(
                self.resources_started
            ),
            "errors": list(self.errors),
        }
