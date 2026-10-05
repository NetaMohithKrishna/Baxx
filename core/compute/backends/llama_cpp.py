from __future__ import annotations

from ..types import ComputePlan


def server_arguments(
    plan: ComputePlan,
    explicit_gpu_layers: str | int | None = None,
) -> list[str]:
    """
    Convert a Baxx compute plan into llama.cpp arguments.

    Baxx decides the preferred execution class.
    llama.cpp decides the actual GPU/CPU memory split.
    """

    if plan.accelerator.value == "cpu":
        return [
            "--gpu-layers",
            "0",
            "--fit",
            "off",
        ]

    gpu_layers = (
        explicit_gpu_layers
        if explicit_gpu_layers is not None
        else "auto"
    )

    return [
        "--gpu-layers",
        str(gpu_layers),
        "--fit",
        "on",
    ]
