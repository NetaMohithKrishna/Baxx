from __future__ import annotations

from .models import ResourceRuntime, ResourceSpec


class ResourceRegistry:
    def __init__(self) -> None:
        self._resources: dict[str, ResourceRuntime] = {}

    def register(self, spec: ResourceSpec) -> None:
        if spec.name in self._resources:
            raise ValueError(
                f"Resource already registered: {spec.name}"
            )

        self._resources[spec.name] = ResourceRuntime(
            spec=spec
        )

    def get(self, name: str) -> ResourceRuntime:
        try:
            return self._resources[name]
        except KeyError as exc:
            raise KeyError(
                f"Unknown resource: {name}"
            ) from exc

    def all(self) -> tuple[ResourceRuntime, ...]:
        return tuple(self._resources.values())

    def find_for_capabilities(
        self,
        capabilities: set[str],
    ) -> list[ResourceRuntime]:
        matches = []

        for runtime in self._resources.values():
            if capabilities.issubset(
                runtime.spec.capabilities
            ):
                matches.append(runtime)

        return matches
