from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import importlib.util
import shutil
import subprocess
from dataclasses import dataclass
from typing import Iterable

from .types import AcceleratorKind, DeviceInfo


@dataclass(frozen=True)
class CapabilitySnapshot:
    devices: tuple[DeviceInfo, ...]
    python_ml_backends: tuple[str, ...] = ()

    def accelerators(self) -> tuple[AcceleratorKind, ...]:
        seen: list[AcceleratorKind] = []

        for device in self.devices:
            if device.accelerator not in seen:
                seen.append(device.accelerator)

        return tuple(seen)

    def has_accelerator(self) -> bool:
        return any(
            device.accelerator != AcceleratorKind.CPU
            and device.available
            for device in self.devices
        )

    def devices_for(
        self,
        accelerator: AcceleratorKind,
    ) -> tuple[DeviceInfo, ...]:
        return tuple(
            device
            for device in self.devices
            if device.accelerator == accelerator
            and device.available
        )


class CapabilityDetector:
    """
    Detect available compute devices without forcing heavyweight
    ML imports.
    """

    def detect(self) -> CapabilitySnapshot:
        devices: list[DeviceInfo] = [
            DeviceInfo(
                device_id="cpu",
                accelerator=AcceleratorKind.CPU,
                name="CPU",
            )
        ]

        devices.extend(self._detect_nvidia())
        devices.extend(self._detect_rocm())
        devices.extend(self._detect_torch_accelerators())

        return CapabilitySnapshot(
            devices=self._deduplicate(devices),
            python_ml_backends=self._detect_python_ml_backends(),
        )

    @staticmethod
    def _run(
        command: list[str],
        timeout: float = 2.0,
    ) -> str:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""

        if result.returncode != 0:
            return ""

        return result.stdout.strip()

    def _detect_nvidia(self) -> list[DeviceInfo]:
        if shutil.which("nvidia-smi") is None:
            return []

        output = self._run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ]
        )

        devices: list[DeviceInfo] = []

        for line in output.splitlines():
            parts = [part.strip() for part in line.split(",")]

            if len(parts) != 4:
                continue

            index, name, total, free = parts

            try:
                total_mib = int(float(total))
                free_mib = int(float(free))
            except ValueError:
                total_mib = None
                free_mib = None

            devices.append(
                DeviceInfo(
                    device_id=f"CUDA{index}",
                    accelerator=AcceleratorKind.CUDA,
                    name=name,
                    total_memory_mib=total_mib,
                    free_memory_mib=free_mib,
                    metadata={"index": index},
                )
            )

        return devices

    def _detect_rocm(self) -> list[DeviceInfo]:
        command = None

        if shutil.which("rocm-smi"):
            command = ["rocm-smi", "--showproductname"]
        elif shutil.which("rocminfo"):
            command = ["rocminfo"]

        if command is None:
            return []

        output = self._run(command, timeout=4.0)

        if not output:
            return []

        matches = []

        for line in output.splitlines():
            text = line.strip()
            lowered = text.lower()

            if "gpu" in lowered or "gfx" in lowered:
                matches.append(text)

        if not matches:
            return []

        return [
            DeviceInfo(
                device_id="ROCM0",
                accelerator=AcceleratorKind.ROCM,
                name=matches[0][:160],
            )
        ]

    def _detect_torch_accelerators(self) -> list[DeviceInfo]:
        if importlib.util.find_spec("torch") is None:
            return []

        try:
            import torch
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return []

        devices: list[DeviceInfo] = []

        try:
            xpu = getattr(torch, "xpu", None)

            if xpu is not None and xpu.is_available():
                for index in range(xpu.device_count()):
                    devices.append(
                        DeviceInfo(
                            device_id=f"XPU{index}",
                            accelerator=AcceleratorKind.XPU,
                            name=f"Intel XPU {index}",
                        )
                    )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/compute/capabilities.py: %s", exc)

        try:
            mps = getattr(torch.backends, "mps", None)

            if mps is not None and mps.is_available():
                devices.append(
                    DeviceInfo(
                        device_id="MPS0",
                        accelerator=AcceleratorKind.METAL,
                        name="Apple Metal (MPS)",
                    )
                )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/compute/capabilities.py: %s", exc)

        return devices

    @staticmethod
    def _detect_python_ml_backends() -> tuple[str, ...]:
        available = []

        if importlib.util.find_spec("torch") is not None:
            available.append("pytorch")

        if importlib.util.find_spec("ray") is not None:
            available.append("ray")

        return tuple(available)

    @staticmethod
    def _deduplicate(
        devices: Iterable[DeviceInfo],
    ) -> tuple[DeviceInfo, ...]:
        result: list[DeviceInfo] = []
        seen: set[str] = set()

        for device in devices:
            if device.device_id in seen:
                continue

            seen.add(device.device_id)
            result.append(device)

        return tuple(result)
