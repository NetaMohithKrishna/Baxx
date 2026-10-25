"""Provider registry — multi-model routing for Baxx.

A ProviderSpec describes a source of LLM completions (local llama-server,
cloud API, etc.). Secrets are never stored — only the env-var name.
"""

from .models import (
    CAPABILITIES,
    COST_TIERS,
    ModelSpec,
    ProviderSpec,
    validate_provider,
)
from .registry import (
    ProviderRegistry,
    RegistryError,
    default_registry,
)
from .quota import QuotaTracker
from .chains import (
    ChainManager,
    ChainResolver,
    ChainResolution,
    ResolutionEntry,
    Rejection,
)
from .health import HealthChecker, HealthReport
from .commands import _cmd_providers, _cmd_chains

__all__ = [
    "CAPABILITIES",
    "COST_TIERS",
    "ModelSpec",
    "ProviderSpec",
    "validate_provider",
    "ProviderRegistry",
    "RegistryError",
    "default_registry",
    "QuotaTracker",
    "ChainManager",
    "ChainResolver",
    "ChainResolution",
    "ResolutionEntry",
    "Rejection",
    "HealthChecker",
    "HealthReport",
    "_cmd_providers",
    "_cmd_chains",
]
