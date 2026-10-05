from __future__ import annotations

import os

from .capabilities import CapabilitySnapshot
from .types import (
    AcceleratorKind,
    ComputePlan,
    ComputeRequest,
    TaskKind,
)


class ComputePolicy:
    """
    Decide where a task should run.

    Baxx chooses the backend.
    Mature backends perform the actual acceleration.
    """

    def __init__(self, capabilities: CapabilitySnapshot):
        self.capabilities = capabilities

    def plan(self, request: ComputeRequest) -> ComputePlan:
        kind = self._normalize_kind(request.kind)

        preferred = self._normalize_accelerator(
            request.preferred_accelerator
        )

        env_preferred = os.getenv(
            "BAXX_ACCELERATOR",
            "",
        ).strip().lower()

        if env_preferred:
            preferred = self._normalize_accelerator(
                env_preferred
            )

        if kind == TaskKind.LLM:
            return self._plan_llm(
                request,
                preferred,
            )

        if kind == TaskKind.ML:
            return self._plan_ml(
                request,
                preferred,
            )

        if kind in {
            TaskKind.CODE,
            TaskKind.DATA,
            TaskKind.BROWSER,
            TaskKind.AGENT,
        }:
            return ComputePlan(
                task_kind=kind.value,
                backend=request.backend or "cpu",
                accelerator=AcceleratorKind.CPU,
                reason="System/orchestration workload is CPU-native.",
            )

        if request.gpu_required or preferred != AcceleratorKind.AUTO:
            accelerator = self._choose_accelerator(
                preferred,
                request,
            )

            if (
                accelerator == AcceleratorKind.CPU
                and request.gpu_required
            ):
                raise RuntimeError(
                    "GPU acceleration was required, "
                    "but no compatible accelerator is available."
                )

            return ComputePlan(
                task_kind=kind.value,
                backend=request.backend or "auto",
                accelerator=accelerator,
                reason="Explicit accelerator preference/request.",
            )

        return ComputePlan(
            task_kind=kind.value,
            backend=request.backend or "cpu",
            accelerator=AcceleratorKind.CPU,
            reason="Safe default for arbitrary workloads.",
        )

    def _plan_llm(
        self,
        request: ComputeRequest,
        preferred: AcceleratorKind,
    ) -> ComputePlan:
        accelerator = self._choose_accelerator(
            preferred,
            request,
        )

        if accelerator != AcceleratorKind.CPU:
            return ComputePlan(
                task_kind=TaskKind.LLM.value,
                backend=request.backend or "llama.cpp",
                accelerator=accelerator,
                device_ids=tuple(
                    device.device_id
                    for device in self.capabilities.devices
                    if device.accelerator == accelerator
                ),
                gpu_layers="auto",
                fit=True,
                reason=(
                    "GPU-first LLM plan; llama.cpp handles "
                    "memory fitting and CPU/GPU hybrid offload."
                ),
            )

        if request.gpu_required and not request.allow_cpu_fallback:
            raise RuntimeError(
                "LLM GPU acceleration was required, "
                "but no accelerator is available."
            )

        return ComputePlan(
            task_kind=TaskKind.LLM.value,
            backend=request.backend or "llama.cpp",
            accelerator=AcceleratorKind.CPU,
            gpu_layers=0,
            fit=False,
            reason="No usable accelerator; CPU fallback.",
        )

    def _plan_ml(
        self,
        request: ComputeRequest,
        preferred: AcceleratorKind,
    ) -> ComputePlan:
        accelerator = self._choose_accelerator(
            preferred,
            request,
        )

        if accelerator != AcceleratorKind.CPU:
            return ComputePlan(
                task_kind=TaskKind.ML.value,
                backend=request.backend or "pytorch",
                accelerator=accelerator,
                reason="Accelerator-first ML plan.",
            )

        if request.gpu_required and not request.allow_cpu_fallback:
            raise RuntimeError(
                "ML GPU acceleration was required, "
                "but no accelerator is available."
            )

        return ComputePlan(
            task_kind=TaskKind.ML.value,
            backend=request.backend or "pytorch",
            accelerator=AcceleratorKind.CPU,
            reason="No compatible ML accelerator; CPU fallback.",
        )

    def _choose_accelerator(
        self,
        preferred: AcceleratorKind,
        request: ComputeRequest,
    ) -> AcceleratorKind:
        if preferred == AcceleratorKind.CPU:
            return AcceleratorKind.CPU

        if preferred != AcceleratorKind.AUTO:
            if self.capabilities.devices_for(preferred):
                return preferred

            if not request.allow_cpu_fallback:
                raise RuntimeError(
                    f"Requested accelerator "
                    f"'{preferred.value}' is unavailable."
                )

            return AcceleratorKind.CPU

        # Current preference order.
        # This can later become utilization/memory/power aware.
        for candidate in (
            AcceleratorKind.CUDA,
            AcceleratorKind.ROCM,
            AcceleratorKind.XPU,
            AcceleratorKind.METAL,
        ):
            if self.capabilities.devices_for(candidate):
                return candidate

        return AcceleratorKind.CPU

    @staticmethod
    def _normalize_kind(
        value: TaskKind | str,
    ) -> TaskKind:
        if isinstance(value, TaskKind):
            return value

        try:
            return TaskKind(str(value).lower())
        except ValueError:
            return TaskKind.GENERIC

    @staticmethod
    def _normalize_accelerator(
        value: AcceleratorKind | str,
    ) -> AcceleratorKind:
        if isinstance(value, AcceleratorKind):
            return value

        try:
            return AcceleratorKind(str(value).lower())
        except ValueError as exc:
            raise ValueError(
                f"Unsupported accelerator '{value}'."
            ) from exc
