from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from core.config import BASE_DIR
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry


@dataclass(frozen=True)
class CapabilityBinding:
    capability: str
    tool_name: str
    resource_name: str
    priority: int = 0


class CapabilityRegistry:
    def __init__(
        self,
        integration_registry: IntegrationRegistry | None = None,
        path: str | Path = BASE_DIR / "data" / "integrations" / "capabilities.json",
    ) -> None:
        self.integration_registry = (
            integration_registry
            or IntegrationRegistry()
        )

        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._bindings: list[CapabilityBinding] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return

        try:
            data = json.loads(
                self.path.read_text(
                    encoding="utf-8"
                )
            )
        except (
            OSError,
            json.JSONDecodeError,
        ):
            return

        self._bindings = [
            CapabilityBinding(
                capability=item["capability"],
                tool_name=item["tool_name"],
                resource_name=item["resource_name"],
                priority=int(
                    item.get("priority", 0)
                ),
            )
            for item in data
        ]

    def _save(self) -> None:
        temporary = self.path.with_suffix(
            ".tmp"
        )

        temporary.write_text(
            json.dumps(
                [
                    asdict(binding)
                    for binding in self._bindings
                ],
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.chmod(0o600)

        temporary.replace(self.path)

    def register(
        self,
        capability: str,
        tool_name: str,
        resource_name: str,
        priority: int = 0,
    ) -> CapabilityBinding:

        record = self.integration_registry.get(
            tool_name
        )

        if record is None:
            raise ValueError(
                f"Unknown tool: {tool_name}"
            )

        if record.state != IntegrationState.INTEGRATED:
            raise ValueError(
                f"Tool is not integrated: {tool_name}"
            )

        binding = CapabilityBinding(
            capability=capability,
            tool_name=tool_name,
            resource_name=resource_name,
            priority=priority,
        )

        if binding not in self._bindings:
            self._bindings.append(binding)
            self._save()

        return binding

    def providers(
        self,
        capability: str,
    ) -> tuple[CapabilityBinding, ...]:

        matches = []

        for binding in self._bindings:
            if binding.capability != capability:
                continue

            record = self.integration_registry.get(
                binding.tool_name
            )

            if record is None:
                continue

            if record.state != IntegrationState.INTEGRATED:
                continue

            matches.append(binding)

        return tuple(
            sorted(
                matches,
                key=lambda item: item.priority,
                reverse=True,
            )
        )

    def resolve(
        self,
        capabilities: set[str],
    ) -> list[CapabilityBinding]:

        selected: list[CapabilityBinding] = []

        for capability in sorted(capabilities):
            providers = self.providers(
                capability
            )

            if not providers:
                raise RuntimeError(
                    "No integrated provider for "
                    f"capability: {capability}"
                )

            selected.append(
                providers[0]
            )

        return selected

    def remove_tool_bindings(
        self,
        tool_name: str,
    ) -> tuple[CapabilityBinding, ...]:
        """
        Remove all capability bindings belonging to a tool.

        Returns the bindings that were removed.

        This method only modifies capability bindings. It does
        not change integration authorization or resource state.
        """

        removed = tuple(
            binding
            for binding in self._bindings
            if binding.tool_name == tool_name
        )

        if not removed:
            return ()

        self._bindings = [
            binding
            for binding in self._bindings
            if binding.tool_name != tool_name
        ]

        self._save()

        return removed

    def all(
        self,
    ) -> tuple[CapabilityBinding, ...]:
        return tuple(self._bindings)
