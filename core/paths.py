"""Centralized repository-anchored data paths for Baxx.

Prevents cwd-dependent relative `Path("data/...")` bugs and provides one
canonical place for modules and tests to import or monkeypatch data paths.
"""

from __future__ import annotations

from pathlib import Path

from core.config import BASE_DIR

DATA_DIR: Path = BASE_DIR / "data"

# Management / package lifecycle
MANAGEMENT_DIR: Path = DATA_DIR / "management"
PACKAGES_FILE: Path = MANAGEMENT_DIR / "packages.json"

# Provider registry, quotas, and chains
PROVIDERS_DIR: Path = DATA_DIR / "providers"
PROVIDERS_REGISTRY_FILE: Path = PROVIDERS_DIR / "registry.json"
QUOTA_FILE: Path = PROVIDERS_DIR / "quota.json"
CHAINS_FILE: Path = PROVIDERS_DIR / "chains.json"

# Databases & traces
DATABASES_DIR: Path = DATA_DIR / "databases"
TRACES_DIR: Path = DATA_DIR / "traces"
