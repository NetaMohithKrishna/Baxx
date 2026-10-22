from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from time import monotonic


class ResourceState(str, Enum):
    OFF = "off"
    STARTING = "starting"
    READY = "ready"
    ACTIVE = "active"
    IDLE = "idle"
    STOPPING = "stopping"


@dataclass
class ResourceSpec:
    name: str
    capabilities: frozenset[str]
    idle_prompt_limit: int = 3
    idle_timeout_seconds: float = 180.0
    memory_estimate_mb: int = 0
    dependencies: tuple[str, ...] = ()


@dataclass
class ResourceRuntime:
    spec: ResourceSpec
    state: ResourceState = ResourceState.OFF
    last_used_at: float = field(default_factory=monotonic)
    last_used_prompt: int = 0
    idle_prompt_count: int = 0

    def mark_used(self, prompt_number: int) -> None:
        self.state = ResourceState.ACTIVE
        self.last_used_at = monotonic()
        self.last_used_prompt = prompt_number
        self.idle_prompt_count = 0

    def mark_idle(self) -> None:
        if self.state in {
            ResourceState.READY,
            ResourceState.ACTIVE,
        }:
            self.state = ResourceState.IDLE
