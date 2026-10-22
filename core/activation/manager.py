from __future__ import annotations

import json
from pathlib import Path

from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.management.lifecycle import PackageState
from core.management.packages import PackageRecord
from core.resources.capabilities import (
    CapabilityBinding,
    CapabilityRegistry,
)
from core.resources.manager import ResourceManager

from .models import (
    ActivationBinding,
    ActivationRecord,
    ActivationResult,
    ActivationState,
)


class ActivationManager:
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
        path: str | Path = "data/activation/records.json",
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
    # Provider / capability resolution
    # ----------------------------------------------------------

    def _resolve_provider(
        self,
        provider_id: str,
    ):
        """Resolve and validate an explicitly declared provider."""

        provider_id = provider_id.strip()

        if not provider_id:
            raise ValueError(
                "Package does not declare a provider_id."
            )

        provider = self.integration_registry.get(
            provider_id
        )

        if provider is None:
            raise ValueError(
                "Declared provider does not exist: "
                f"{provider_id}"
            )

        if provider.state != IntegrationState.INTEGRATED:
            raise ValueError(
                "Declared provider is not integrated: "
                f"{provider_id}"
            )

        return provider

    def _resolve_bindings(
        self,
        provider_id: str,
        capabilities: list[str],
    ) -> list[ActivationBinding]:
        """Resolve bindings belonging to the declared provider."""

        if not capabilities:
            raise ValueError(
                "Package declares no capabilities for activation."
            )

        result: list[ActivationBinding] = []

        for capability in sorted(set(capabilities)):
            providers = self.capability_registry.providers(
                capability
            )

            provider_bindings = [
                binding
                for binding in providers
                if binding.tool_name == provider_id
            ]

            if not provider_bindings:
                raise ValueError(
                    "No integrated binding for capability "
                    f"'{capability}' from declared provider "
                    f"'{provider_id}'."
                )

            binding = provider_bindings[0]

            result.append(
                ActivationBinding(
                    capability=binding.capability,
                    tool_name=binding.tool_name,
                    resource_name=binding.resource_name,
                    priority=binding.priority,
                )
            )

        return result

    # ----------------------------------------------------------
    # Activation
    # ----------------------------------------------------------

    def activate(
        self,
        package: PackageRecord,
    ) -> ActivationResult:
        """
        Activate a package using approved proposal capabilities.

        Provider identity comes from the manifest.

        Capability authorization comes from the approved proposal.

        A previously persisted activation record is not treated as
        runtime-active after restart. Activation must reacquire and
        validate resources before becoming ACTIVE again.
        """

        package_id = package.manifest.id

        record = self._records.get(package_id)

        if record is None:
            record = ActivationRecord(
                package_id=package_id
            )
            self._records[package_id] = record

        if record.state == ActivationState.ACTIVE:
            return ActivationResult(
                package_id=package_id,
                state=ActivationState.ACTIVE,
                success=True,
                message="Package is already active.",
                activated_capabilities=list(
                    record.activated_capabilities
                ),
                bindings=list(record.bindings),
                resources_started=list(
                    record.resources_started
                ),
            )

        record.state = ActivationState.ACTIVATING
        record.activated_capabilities.clear()
        record.bindings.clear()
        record.resources_started.clear()
        record.last_error = ""
        self._save()

        claimed_resources = []

        try:
            # --------------------------------------------------
            # Activation may only consume an APPROVED package.
            # --------------------------------------------------

            if package.state != PackageState.APPROVED:
                raise ValueError(
                    "Package is not approved for activation: "
                    f"{package_id}"
                )

            if package.decision is None:
                raise ValueError(
                    "Package has no approval decision: "
                    f"{package_id}"
                )

            if package.decision.decision != "approved":
                raise ValueError(
                    "Package approval decision is not approved: "
                    f"{package_id}"
                )

            # --------------------------------------------------
            # The proposal is the authorization boundary.
            # Do NOT use manifest.capabilities here.
            # --------------------------------------------------

            if package.proposal is None:
                raise ValueError(
                    "Approved package has no capability proposal: "
                    f"{package_id}"
                )

            capabilities = sorted(
                {
                    capability.strip()
                    for capability in package.proposal.capabilities
                    if capability.strip()
                }
            )

            if not capabilities:
                raise ValueError(
                    "Approved package has no approved capabilities: "
                    f"{package_id}"
                )

            # --------------------------------------------------
            # Provider identity comes from the manifest.
            # Capability authorization comes from the proposal.
            # --------------------------------------------------

            provider = self._resolve_provider(
                package.manifest.provider_id
            )

            unauthorized = [
                capability
                for capability in capabilities
                if capability not in provider.capabilities
            ]

            if unauthorized:
                raise ValueError(
                    "Capabilities are not approved for provider "
                    f"'{provider.name}': "
                    + ", ".join(unauthorized)
                )

            bindings = self._resolve_bindings(
                package.manifest.provider_id,
                capabilities,
            )

            resource_bindings = [
                CapabilityBinding(
                    capability=binding.capability,
                    tool_name=binding.tool_name,
                    resource_name=binding.resource_name,
                    priority=binding.priority,
                )
                for binding in bindings
            ]

            resources = self.resource_manager.acquire_bindings(
                resource_bindings
            )

            # Record acquired resources before claiming ownership.
            # If claim() fails after partially establishing ownership,
            # the exception path must still know what to release.
            claimed_resources = list(resources)

            # Register this package as a runtime consumer of
            # the resources it successfully acquired.
            self.resource_manager.claim(
                resources,
                package_id,
            )

            resource_names = [
                runtime.spec.name
                for runtime in resources
            ]

            record.activated_capabilities = capabilities
            record.bindings = bindings
            record.resources_started = resource_names
            record.state = ActivationState.ACTIVE
            record.last_error = ""

            self._save()

            return ActivationResult(
                package_id=package_id,
                state=ActivationState.ACTIVE,
                success=True,
                message="Package runtime activated.",
                activated_capabilities=list(
                    record.activated_capabilities
                ),
                bindings=list(record.bindings),
                resources_started=list(
                    record.resources_started
                ),
            )

        except Exception as exc:
            if claimed_resources:
                self.resource_manager.release(
                    claimed_resources,
                    package_id,
                )

            record.state = ActivationState.FAILED
            record.last_error = str(exc)

            self._save()

            return ActivationResult(
                package_id=package_id,
                state=ActivationState.FAILED,
                success=False,
                message="Package runtime activation failed.",
                errors=[record.last_error],
            )

    # ----------------------------------------------------------
    # Deactivation
    # ----------------------------------------------------------

    def deactivate(
        self,
        package_id: str,
    ) -> ActivationResult:
        """
        Clear runtime activation state.

        Resource shutdown remains owned by ResourceManager.
        """

        record = self._records.get(package_id)

        if record is None:
            return ActivationResult(
                package_id=package_id,
                state=ActivationState.INACTIVE,
                success=True,
                message="Package was not activated.",
            )

        record.state = ActivationState.DEACTIVATING
        self._save()

        # Release this package's ownership of its resources.
        # ResourceManager decides when an unowned resource
        # should actually be stopped.
        resources = []

        for resource_name in record.resources_started:
            try:
                resources.append(
                    self.resource_manager.registry.get(
                        resource_name
                    )
                )
            except KeyError:
                # The resource may no longer exist in the
                # current runtime registry.
                continue

        try:
            self.resource_manager.release(
                resources,
                package_id,
            )
        except Exception as exc:
            # Deactivation did not complete. The package still
            # owns its runtime resources, so preserve ACTIVE state
            # and activation metadata for a safe retry.
            record.state = ActivationState.ACTIVE
            record.last_error = str(exc)
            self._save()

            return ActivationResult(
                package_id=package_id,
                state=ActivationState.ACTIVE,
                success=False,
                message="Package runtime deactivation failed.",
                errors=[record.last_error],
            )

        record.activated_capabilities.clear()
        record.bindings.clear()
        record.resources_started.clear()
        record.last_error = ""
        record.state = ActivationState.INACTIVE

        self._save()

        return ActivationResult(
            package_id=package_id,
            state=ActivationState.INACTIVE,
            success=True,
            message="Package runtime deactivated.",
        )
