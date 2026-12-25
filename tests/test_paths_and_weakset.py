"""Tests for centralized repo-anchored core.paths and WeakSet TraceLiveBus cleanup."""

from __future__ import annotations

import gc
import weakref
from pathlib import Path

from core.config import BASE_DIR
from core.paths import (
    CHAINS_FILE,
    DATA_DIR,
    DATABASES_DIR,
    PACKAGES_FILE,
    PROVIDERS_DIR,
    PROVIDERS_REGISTRY_FILE,
    QUOTA_FILE,
    TRACES_DIR,
)


def test_all_central_paths_are_absolute_under_base_dir():
    expected_root = BASE_DIR / "data"
    assert DATA_DIR == expected_root
    for p in (
        DATA_DIR,
        PROVIDERS_DIR,
        PROVIDERS_REGISTRY_FILE,
        QUOTA_FILE,
        CHAINS_FILE,
        PACKAGES_FILE,
        DATABASES_DIR,
        TRACES_DIR,
    ):
        assert p.is_absolute()
        assert expected_root in (p, *p.parents)


def test_provider_and_management_defaults_are_cwd_independent(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from core.providers import chains, quota, registry

    assert quota.DEFAULT_PATH == QUOTA_FILE
    assert registry.DEFAULT_PATH == PROVIDERS_REGISTRY_FILE
    assert chains.DEFAULT_PATH == CHAINS_FILE
    assert quota.DEFAULT_PATH.is_absolute()
    assert registry.DEFAULT_PATH.is_absolute()
    assert chains.DEFAULT_PATH.is_absolute()


def test_trace_live_buses_use_weakset_and_gc_abandoned_bus():
    import core.trace_store as ts

    assert isinstance(ts._ACTIVE_BUSES, weakref.WeakSet)
    before = len(ts._ACTIVE_BUSES)

    bus = ts.TraceLiveBus()
    ref = weakref.ref(bus)
    assert len(ts._ACTIVE_BUSES) >= before + 1

    # Explicit drop without close() must still allow GC reclamation.
    del bus
    gc.collect()
    assert ref() is None


def test_ui_app_request_shutdown_closes_fallback_trace_bus():
    import core.trace_store as ts
    from core.ui.server import BaxxUIApp

    app = object.__new__(BaxxUIApp)
    import threading
    app._closed = threading.Event()
    app._account_vaults = {}
    app.baxx = None
    app.httpd = None
    app._fallback_trace_bus = ts.TraceLiveBus()
    app.revoke_all_remote_sessions = lambda: None
    app.revoke_all_ai_profile_sessions = lambda: None

    bus = app._fallback_trace_bus
    assert bus in ts._ACTIVE_BUSES

    app.request_shutdown()
    assert app._fallback_trace_bus is None
    assert bus not in ts._ACTIVE_BUSES
