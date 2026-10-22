from __future__ import annotations

from .models import (
    IntegrationState,
    ToolRecord,
)
from .registry import IntegrationRegistry


class IntegrationManager:
    def __init__(
        self,
        registry: IntegrationRegistry | None = None,
    ) -> None:
        self.registry = (
            registry
            or IntegrationRegistry()
        )

    def discover(
        self,
        name: str,
        version: str = "",
        description: str = "",
    ) -> ToolRecord:

        return self.registry.discover(
            name=name,
            version=version,
            description=description,
        )

    def record_usage(
        self,
        name: str,
        capability: str,
        workflow: str,
        success: bool,
    ) -> ToolRecord:

        return self.registry.record_usage(
            name=name,
            capability=capability,
            workflow=workflow,
            success=success,
        )

    def proposal(
        self,
        name: str,
    ) -> dict:
        return self.registry.create_proposal(name)

    def approve(
        self,
        name: str,
        capabilities: list[str],
    ) -> ToolRecord:

        return self.registry.approve(
            name,
            capabilities,
        )

    def is_integrated(
        self,
        name: str,
    ) -> bool:

        record = self.registry.get(name)

        return bool(
            record
            and record.state
            == IntegrationState.INTEGRATED
        )
