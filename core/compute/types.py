from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TaskKind(str, Enum):
    GENERIC = "generic"
    LLM = "llm"
    ML = "ml"
    CODE = "code"
    DATA = "data"
    BROWSER = "browser"
    AGENT = "agent"


class AcceleratorKind(str, Enum):
    AUTO = "auto"
    CPU = "cpu"
    CUDA = "cuda"
    ROCM = "rocm"
    XPU = "xpu"
    METAL = "metal"


@dataclass(frozen=True)
class DeviceInfo:
    device_id: str
    accelerator: AcceleratorKind
    name: str
    total_memory_mib: int | None = None
    free_memory_mib: int | None = None
    available: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ComputeRequest:
    kind: TaskKind | str = TaskKind.GENERIC
    preferred_accelerator: AcceleratorKind | str = AcceleratorKind.AUTO
    min_memory_mib: int = 0
    gpu_required: bool = False
    allow_cpu_fallback: bool = True
    multi_device: bool = False
    backend: str | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class ComputePlan:
    task_kind: str
    backend: str
    accelerator: AcceleratorKind
    device_ids: tuple[str, ...] = ()
    gpu_layers: str | int | None = None
    fit: bool | None = None
    reason: str = ""

    @property
    def uses_accelerator(self) -> bool:
        return self.accelerator != AcceleratorKind.CPU

    def summary(self) -> dict[str, Any]:
        return {
            "task_kind": self.task_kind,
            "backend": self.backend,
            "accelerator": self.accelerator.value,
            "device_ids": list(self.device_ids),
            "gpu_layers": self.gpu_layers,
            "fit": self.fit,
            "reason": self.reason,
        }
