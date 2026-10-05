from __future__ import annotations

from .capabilities import (
    CapabilityDetector,
    CapabilitySnapshot,
)
from .policy import ComputePolicy
from .types import (
    AcceleratorKind,
    ComputePlan,
    ComputeRequest,
)


class ComputeManager:
    """
    Central compute abstraction for Baxx.
    """

    def __init__(self):
        self._detector = CapabilityDetector()
        self._snapshot = self._detector.detect()
        self._policy = ComputePolicy(
            self._snapshot
        )

    @property
    def capabilities(self) -> CapabilitySnapshot:
        return self._snapshot

    def refresh(self) -> CapabilitySnapshot:
        self._snapshot = self._detector.detect()
        self._policy = ComputePolicy(
            self._snapshot
        )
        return self._snapshot

    def plan(
        self,
        request: ComputeRequest,
    ) -> ComputePlan:
        return self._policy.plan(request)

    def summary(self) -> dict:
        return {
            "devices": [
                {
                    "id": device.device_id,
                    "accelerator": device.accelerator.value,
                    "name": device.name,
                    "total_memory_mib": device.total_memory_mib,
                    "free_memory_mib": device.free_memory_mib,
                    "available": device.available,
                }
                for device in self._snapshot.devices
            ],
            "python_ml_backends": list(
                self._snapshot.python_ml_backends
            ),
        }
