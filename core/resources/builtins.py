from __future__ import annotations

import os
import shutil
from pathlib import Path

from core.config import BASE_DIR
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry

from .capabilities import CapabilityRegistry
from .llama import LlamaModelAdapter, LlamaRouterAdapter
from .manager import ResourceManager
from .models import ResourceSpec
from .registry import ResourceRegistry


def _ensure_builtin_tool(
    registry: IntegrationRegistry,
    name: str,
    description: str,
    capabilities: list[str],
) -> None:

    record = registry.get(name)

    if record is None:
        registry.discover(
            name=name,
            version="builtin",
            description=description,
        )
        registry.create_proposal(name)
        registry.approve(
            name,
            capabilities,
        )
        registry.mark_integrated(name)
        return

    if record.state == IntegrationState.DISABLED:
        raise RuntimeError(
            f"Built-in resource is disabled: {name}"
        )

    if record.state == IntegrationState.APPROVED:
        registry.mark_integrated(name)
        return

    if record.state != IntegrationState.INTEGRATED:
        registry.create_proposal(name)
        registry.approve(
            name,
            capabilities,
        )
        registry.mark_integrated(name)


def build_default_resource_manager(
    router_port: int = 18080,
) -> ResourceManager:

    root = BASE_DIR

    integration_registry = (
        IntegrationRegistry()
    )

    _ensure_builtin_tool(
        integration_registry,
        "baxx_qwen7b",
        "Built-in Qwen 2.5 7B local reasoning model.",
        [
            "large_model_synthesis",
            "complex_reasoning",
            "coding",
            "summarization",
        ],
    )

    capability_registry = CapabilityRegistry(
        integration_registry
    )

    capability_registry.register(
        capability="large_model_synthesis",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    capability_registry.register(
        capability="complex_reasoning",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    capability_registry.register(
        capability="coding",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    capability_registry.register(
        capability="summarization",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    resources = ResourceRegistry()

    manager = ResourceManager(
        registry=resources,
        capability_registry=capability_registry,
    )

    candidates = [
        BASE_DIR.parent / "llama.cpp" / "build" / "bin" / "llama-server",
        BASE_DIR.parent / "llama.cpp" / "build-popos-cuda" / "bin" / "llama-server",
        BASE_DIR.parent / "llama.cpp" / "build-popos" / "bin" / "llama-server",
    ]
    llama_bin = shutil.which("llama-server")
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            llama_bin = str(cand)
            break
    if not llama_bin:
        llama_bin = str(candidates[0])

    router = LlamaRouterAdapter(
        llama_bin=llama_bin,
        models_dir=str(
            root / "models"
        ),
        port=router_port,
        models_max=1,
        sleep_idle_seconds=180,
        log_path=str(
            root
            / "logs"
            / "llama-router.log"
        ),
    )

    qwen = LlamaModelAdapter(
        router=router,
        model_id="baxx-qwen2.5-7b",
    )

    manager.register_resource(
        ResourceSpec(
            name="llama_router",
            capabilities=frozenset({
                "model_hosting",
            }),
            idle_prompt_limit=3,
            idle_timeout_seconds=180,
            memory_estimate_mb=300,
        ),
        router,
    )

    manager.register_resource(
        ResourceSpec(
            name="qwen7b",
            capabilities=frozenset({
                "large_model_synthesis",
                "complex_reasoning",
                "coding",
                "summarization",
            }),
            idle_prompt_limit=3,
            idle_timeout_seconds=180,
            memory_estimate_mb=5000,
            dependencies=(
                "llama_router",
            ),
        ),
        qwen,
    )

    return manager
