from __future__ import annotations

import json
from pathlib import Path

from core.config import BASE_DIR
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.management.lifecycle import PackageState
from core.management.packages import PackageRecord
from core.resources.capabilities import (
    CapabilityBinding,
    CapabilityRegistry,
)
from core.resources.manager import ResourceManager

from ..models import (
    ActivationBinding,
    ActivationRecord,
    ActivationResult,
    ActivationState,
)



from .lifecycle import _LifecycleMixin


class ActivationManager(_LifecycleMixin):
    """
    Coordinates runtime activation of approved managed packages.

    Responsibilities:
    - resolve the package's explicitly declared provider
    - verify that the provider is integrated
    - verify capability/provider bindings
    - acquire required resources
    - record activation state

    Persistence stores activation metadata only.

    Runtime ACTIVE state is never trusted across a process restart.
    Loaded records are restored as INACTIVE until activation
    successfully reacquires and validates runtime resources.

    This manager does NOT:
    - approve packages
    - modify package lifecycle state
    - authorize integrations
    - mark integrations as INTEGRATED
    - register capabilities
    - discover resources
    """

    def __init__(
        self,
        integration_registry: IntegrationRegistry,
        capability_registry: CapabilityRegistry,
        resource_manager: ResourceManager,
        path: str | Path = BASE_DIR / "data" / "activation" / "records.json",
    ) -> None:
        self.integration_registry = integration_registry
        self.capability_registry = capability_registry
        self.resource_manager = resource_manager

        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._records: dict[str, ActivationRecord] = {}

        self._load()

    # ----------------------------------------------------------
    # Persistence
    # ----------------------------------------------------------

    def _save(self) -> None:
        """Persist activation metadata atomically."""

        payload = {
            package_id: record.to_dict()
            for package_id, record in self._records.items()
        }

        temporary = self.path.with_suffix(
            self.path.suffix + ".tmp"
        )

        temporary.write_text(
            json.dumps(
                payload,
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        temporary.chmod(0o600)

        temporary.replace(self.path)

    def _load(self) -> None:
        """
        Load activation metadata.

        Runtime state is deliberately reset to INACTIVE because
        resources from a previous process cannot be assumed alive.
        """

        if not self.path.exists():
            return

        try:
            raw = json.loads(
                self.path.read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, json.JSONDecodeError):
            return

        if not isinstance(raw, dict):
            return

        for package_id, data in raw.items():
            if not isinstance(data, dict):
                continue

            try:
                bindings_data = data.get(
                    "bindings",
                    [],
                )

                bindings = [
                    ActivationBinding(
                        capability=str(
                            binding.get(
                                "capability",
                                "",
                            )
                        ),
                        tool_name=str(
                            binding.get(
                                "tool_name",
                                "",
                            )
                        ),
                        resource_name=str(
                            binding.get(
                                "resource_name",
                                "",
                            )
                        ),
                        priority=int(
                            binding.get(
                                "priority",
                                0,
                            )
                        ),
                    )
                    for binding in bindings_data
                    if isinstance(binding, dict)
                ]

                record = ActivationRecord(
                    package_id=str(
                        data.get(
                            "package_id",
                            package_id,
                        )
                    ),
                    state=ActivationState.INACTIVE,
                    activated_capabilities=[
                        str(capability)
                        for capability in data.get(
                            "activated_capabilities",
                            [],
                        )
                    ],
                    bindings=bindings,
                    resources_started=[
                        str(resource)
                        for resource in data.get(
                            "resources_started",
                            [],
                        )
                    ],
                    last_error="",
                )

                self._records[
                    record.package_id
                ] = record

            except (TypeError, ValueError):
                continue

    # ----------------------------------------------------------
    # Inspection
    # ----------------------------------------------------------

    def get_record(
        self,
        package_id: str,
    ) -> ActivationRecord | None:
        return self._records.get(package_id)

    def all_records(
        self,
    ) -> list[ActivationRecord]:
        return list(self._records.values())

    def is_active(self, target: str) -> bool:
        """Check whether a package or tool is currently in the ACTIVE runtime state."""
        target = (target or "").strip()
        if not target:
            return False

        rec = self._records.get(target)
        if rec and rec.state == ActivationState.ACTIVE:
            return True

        if self.active_packages_for_provider(target):
            return True

        return False

    def activate_tool(
        self,
        tool_name: str,
        capabilities: list[str] | None = None,
    ) -> ActivationResult:
        """Activate a registered tool provider directly.

        Validates that the tool is integrated in IntegrationRegistry,
        resolves its capabilities, acquires resources if needed,
        and sets its state to ACTIVE.
        """
        tool_name = (tool_name or "").strip()
        if not tool_name:
            raise ValueError("tool_name cannot be empty.")

        provider = self._resolve_provider(tool_name)

        if capabilities is None:
            caps_to_activate = list(provider.capabilities)
        else:
            caps_to_activate = sorted(set(capabilities))

        record = self._records.get(tool_name)
        if record is None:
            record = ActivationRecord(package_id=tool_name)
            self._records[tool_name] = record

        if record.state == ActivationState.ACTIVE:
            return ActivationResult(
                package_id=tool_name,
                state=ActivationState.ACTIVE,
                success=True,
                message=f"Tool '{tool_name}' is already active.",
                activated_capabilities=list(record.activated_capabilities),
                bindings=list(record.bindings),
                resources_started=list(record.resources_started),
            )

        record.state = ActivationState.ACTIVATING
        record.activated_capabilities.clear()
        record.bindings.clear()
        record.resources_started.clear()
        record.last_error = ""
        self._save()

        try:
            bindings: list[ActivationBinding] = []
            for cap in caps_to_activate:
                providers = self.capability_registry.providers(cap)
                provider_bindings = [
                    b for b in providers if b.tool_name == tool_name
                ]
                if provider_bindings:
                    b = provider_bindings[0]
                    bindings.append(
                        ActivationBinding(
                            capability=b.capability,
                            tool_name=b.tool_name,
                            resource_name=b.resource_name,
                            priority=b.priority,
                        )
                    )
                else:
                    bindings.append(
                        ActivationBinding(
                            capability=cap,
                            tool_name=tool_name,
                            resource_name=tool_name,
                            priority=100,
                        )
                    )

            claimed_resources = []
            if hasattr(self, "resource_manager") and self.resource_manager:
                for b in bindings:
                    try:
                        res = self.resource_manager.registry.get(
                            b.resource_name
                        )
                        if res:
                            claimed_resources.append(res)
                    except KeyError:
                        pass
                if claimed_resources:
                    self.resource_manager.claim(
                        claimed_resources, tool_name
                    )

            record.activated_capabilities = caps_to_activate
            record.bindings = bindings
            record.resources_started = [
                r.spec.name for r in claimed_resources
            ]
            record.state = ActivationState.ACTIVE
            record.last_error = ""
            self._save()

            return ActivationResult(
                package_id=tool_name,
                state=ActivationState.ACTIVE,
                success=True,
                message=f"Tool '{tool_name}' runtime activated.",
                activated_capabilities=list(record.activated_capabilities),
                bindings=list(record.bindings),
                resources_started=list(record.resources_started),
            )
        except Exception as exc:
            record.state = ActivationState.FAILED
            record.last_error = str(exc)
            self._save()
            return ActivationResult(
                package_id=tool_name,
                state=ActivationState.FAILED,
                success=False,
                message=f"Tool '{tool_name}' activation failed: {exc}",
                errors=[str(exc)],
            )

    def deactivate_tool(self, tool_name: str) -> ActivationResult:
        """Deactivate an active tool provider."""
        return self.deactivate(tool_name)

    def active_packages_for_provider(
        self,
        provider_id: str,
    ) -> tuple[str, ...]:
        """
        Return runtime-active package IDs that currently use
        the specified provider.
        """

        provider_id = provider_id.strip()

        if not provider_id:
            raise ValueError(
                "Provider ID cannot be empty."
            )

        users: list[str] = []

        for record in self._records.values():

            if record.state != ActivationState.ACTIVE:
                continue

            if any(
                binding.tool_name == provider_id
                for binding in record.bindings
            ):
                users.append(record.package_id)

        return tuple(sorted(users))

    # ----------------------------------------------------------
