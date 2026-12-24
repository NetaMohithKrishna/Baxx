from __future__ import annotations

from time import monotonic

from .adapters import ResourceAdapter
from .capabilities import CapabilityRegistry
from .models import ResourceRuntime, ResourceState, ResourceSpec
from .registry import ResourceRegistry


class ResourceManager:
    def __init__(
        self,
        registry: ResourceRegistry,
        capability_registry: CapabilityRegistry | None = None,
    ) -> None:
        self.registry = registry
        self.capability_registry = (
            capability_registry
            or CapabilityRegistry()
        )
        self.adapters: dict[str, ResourceAdapter] = {}

        # Runtime ownership:
        # resource name -> package IDs currently using it.
        #
        # ResourceManager owns this runtime relationship.
        # ActivationManager owns package activation state.
        self._resource_users: dict[str, set[str]] = {}

        self.prompt_number = 0

    def register_resource(
        self,
        spec: ResourceSpec,
        adapter: ResourceAdapter,
    ) -> None:
        self.registry.register(spec)
        self.adapters[spec.name] = adapter

    def begin_prompt(self) -> int:
        self.prompt_number += 1

        for runtime in self.registry.all():
            if runtime.state == ResourceState.ACTIVE:
                runtime.state = ResourceState.IDLE

            if runtime.state in {
                ResourceState.READY,
                ResourceState.IDLE,
            }:
                runtime.idle_prompt_count += 1

        return self.prompt_number

    def _ensure_ready(
        self,
        name: str,
        stack: set[str] | None = None,
    ) -> ResourceRuntime:

        if stack is None:
            stack = set()

        if name in stack:
            cycle = " -> ".join(
                [*stack, name]
            )
            raise RuntimeError(
                "Resource dependency cycle detected: "
                f"{cycle}"
            )

        runtime = self.registry.get(name)

        adapter = self.adapters.get(name)

        if adapter is None:
            raise RuntimeError(
                "No adapter registered for resource: "
                f"{name}"
            )

        if runtime.state in {
            ResourceState.READY,
            ResourceState.ACTIVE,
            ResourceState.IDLE,
        }:
            if adapter.is_ready():
                runtime.mark_used(
                    self.prompt_number
                )
                return runtime

            runtime.state = ResourceState.OFF

        next_stack = set(stack)
        next_stack.add(name)

        for dependency in runtime.spec.dependencies:
            self._ensure_ready(
                dependency,
                next_stack,
            )

        runtime.state = ResourceState.STARTING
        started = False

        try:
            adapter.start()
            started = True

            if not adapter.is_ready():
                try:
                    adapter.stop()
                finally:
                    runtime.state = ResourceState.OFF
                    started = False

                raise RuntimeError(
                    "Resource started but is not ready: "
                    f"{name}"
                )

            runtime.state = ResourceState.READY
            runtime.mark_used(
                self.prompt_number
            )

        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            try:
                if started:
                    adapter.stop()
            finally:
                runtime.state = ResourceState.OFF
            raise

        return runtime

    def acquire(
        self,
        capabilities: set[str],
    ) -> list[ResourceRuntime]:
        """Acquire resources for generically resolved capabilities."""

        bindings = (
            self.capability_registry.resolve(
                capabilities
            )
        )

        return self._acquire_bindings(bindings)

    def acquire_bindings(
        self,
        bindings,
    ) -> list[ResourceRuntime]:
        """Acquire resources from already-resolved bindings."""

        return self._acquire_bindings(bindings)

    def _acquire_bindings(
        self,
        bindings,
    ) -> list[ResourceRuntime]:

        selected: list[ResourceRuntime] = []
        selected_names: set[str] = set()

        # Resources that were OFF before this acquisition and
        # became ready/active because of this acquisition.
        #
        # These are the only resources that may be rolled back
        # if a later resource or dependency fails.
        started_by_acquire: list[str] = []

        def snapshot_states() -> dict[str, ResourceState]:
            return {
                runtime.spec.name: runtime.state
                for runtime in self.registry.all()
            }

        before_states = snapshot_states()

        try:
            for binding in bindings:
                if binding.resource_name in selected_names:
                    continue

                runtime = self.registry.get(
                    binding.resource_name
                )

                if binding.capability not in runtime.spec.capabilities:
                    raise RuntimeError(
                        "Resource does not provide bound capability: "
                        f"{binding.capability} -> "
                        f"{binding.resource_name}"
                    )

                runtime = self._ensure_ready(
                    binding.resource_name
                )

                after_states = snapshot_states()

                for name, state in after_states.items():
                    if (
                        before_states.get(name)
                        == ResourceState.OFF
                        and state
                        in {
                            ResourceState.READY,
                            ResourceState.ACTIVE,
                            ResourceState.IDLE,
                        }
                        and name not in started_by_acquire
                    ):
                        started_by_acquire.append(name)

                selected.append(runtime)
                selected_names.add(
                    runtime.spec.name
                )

            return selected

        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            # _ensure_ready() may fail after starting one or more
            # dependencies. Therefore, resources started during
            # this acquisition must also be detected from their
            # current runtime state here.
            current_states = {
                runtime.spec.name: runtime.state
                for runtime in self.registry.all()
            }

            for name, before_state in before_states.items():
                if (
                    before_state == ResourceState.OFF
                    and current_states.get(name)
                    in {
                        ResourceState.READY,
                        ResourceState.ACTIVE,
                        ResourceState.IDLE,
                    }
                    and name not in started_by_acquire
                ):
                    started_by_acquire.append(name)

            # Roll back only resources that this acquisition
            # started. Stop dependents before dependencies.
            remaining = set(started_by_acquire)

            while remaining:
                progress = False

                for name in list(remaining):
                    runtime = self.registry.get(name)

                    dependent_exists = any(
                        name in other.spec.dependencies
                        and other.spec.name in remaining
                        for other in self.registry.all()
                    )

                    if dependent_exists:
                        continue

                    adapter = self.adapters.get(name)

                    runtime.state = ResourceState.STOPPING

                    try:
                        if adapter is not None:
                            adapter.stop()
                    finally:
                        runtime.state = ResourceState.OFF

                    remaining.remove(name)
                    progress = True

                if not progress:
                    raise RuntimeError(
                        "Could not resolve resource rollback dependencies."
                    )

            raise

    def claim(
        self,
        resources: list[ResourceRuntime],
        owner_id: str,
    ) -> None:
        """
        Record runtime ownership for an active consumer.

        ResourceManager owns resource-consumer relationships.
        ActivationManager remains responsible for package
        activation state.

        Multiple owners may claim the same resource.
        """

        owner_id = owner_id.strip()

        if not owner_id:
            raise ValueError(
                "Resource ownership requires a non-empty owner_id."
            )

        for runtime in resources:
            users = self._resource_users.setdefault(
                runtime.spec.name,
                set(),
            )

            users.add(owner_id)

    def release(
        self,
        resources: list[ResourceRuntime],
        owner_id: str,
    ) -> None:
        """
        Remove runtime ownership for a consumer.

        Releasing one owner never stops the resource directly.
        Resource shutdown remains controlled by ResourceManager's
        idle/release policy.
        """

        owner_id = owner_id.strip()

        if not owner_id:
            raise ValueError(
                "Resource ownership requires a non-empty owner_id."
            )

        for runtime in resources:
            users = self._resource_users.get(
                runtime.spec.name
            )

            if users is None:
                continue

            users.discard(owner_id)

            if not users:
                self._resource_users.pop(
                    runtime.spec.name,
                    None,
                )

    def users(
        self,
        resource_name: str,
    ) -> tuple[str, ...]:
        """Return current runtime owners of a resource."""

        return tuple(
            sorted(
                self._resource_users.get(
                    resource_name,
                    set(),
                )
            )
        )

    def _has_active_dependents(
        self,
        resource_name: str,
    ) -> bool:

        for runtime in self.registry.all():

            if (
                resource_name
                not in runtime.spec.dependencies
            ):
                continue

            if runtime.state != ResourceState.OFF:
                return True

        return False

    def get_adapter(
        self,
        resource_name: str,
    ) -> ResourceAdapter:

        runtime = self.registry.get(
            resource_name
        )

        if runtime.state not in {
            ResourceState.READY,
            ResourceState.ACTIVE,
        }:
            raise RuntimeError(
                "Resource is not active: "
                f"{resource_name}"
            )

        adapter = self.adapters.get(
            resource_name
        )

        if adapter is None:
            raise RuntimeError(
                "No adapter registered for resource: "
                f"{resource_name}"
            )

        return adapter

    def release_idle(self) -> list[str]:
        stopped: list[str] = []
        now = monotonic()

        runtimes = sorted(
            self.registry.all(),
            key=lambda runtime: len(
                runtime.spec.dependencies
            ),
            reverse=True,
        )

        for runtime in runtimes:

            if runtime.state not in {
                ResourceState.READY,
                ResourceState.IDLE,
            }:
                continue

            # An owned resource must never be reclaimed by idle policy.
            if self._resource_users.get(runtime.spec.name):
                continue

            if self._has_active_dependents(
                runtime.spec.name
            ):
                continue

            prompt_idle = (
                self.prompt_number
                - runtime.last_used_prompt
            )

            time_idle = (
                now
                - runtime.last_used_at
            )

            if not (
                prompt_idle
                >= runtime.spec.idle_prompt_limit
                or time_idle
                >= runtime.spec.idle_timeout_seconds
            ):
                continue

            adapter = self.adapters.get(
                runtime.spec.name
            )

            runtime.state = ResourceState.STOPPING

            try:
                if adapter is not None:
                    adapter.stop()
            finally:
                runtime.state = ResourceState.OFF

            stopped.append(
                runtime.spec.name
            )

        return stopped

    def stop_all(self) -> list[str]:
        stopped: list[str] = []

        remaining = {
            runtime.spec.name
            for runtime in self.registry.all()
        }

        while remaining:

            progress = False

            for name in list(remaining):

                dependent_exists = any(
                    name
                    in other.spec.dependencies
                    and other.spec.name
                    in remaining
                    for other
                    in self.registry.all()
                )

                if dependent_exists:
                    continue

                runtime = self.registry.get(name)
                adapter = self.adapters.get(name)

                if (
                    adapter is not None
                    and runtime.state
                    != ResourceState.OFF
                ):
                    runtime.state = (
                        ResourceState.STOPPING
                    )

                    try:
                        adapter.stop()
                    finally:
                        runtime.state = (
                            ResourceState.OFF
                        )

                    stopped.append(name)

                else:
                    runtime.state = (
                        ResourceState.OFF
                    )

                remaining.remove(name)
                progress = True

            if not progress:
                raise RuntimeError(
                    "Could not resolve resource "
                    "shutdown dependencies."
                )

        # Global shutdown invalidates all runtime ownership.
        self._resource_users.clear()

        return stopped
