"""Unit tests for Phase 1 P0/P1 hardening (ephemeral browser context & Baxx lifecycle)."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from baxx import Baxx
from core.browser import BrowserProfileManager


def test_surf_and_extract_defaults_to_ephemeral_no_storage_state():
    sig = inspect.signature(BrowserProfileManager.surf_and_extract)
    assert "use_storage_state" in sig.parameters
    assert sig.parameters["use_storage_state"].default is False
    src = inspect.getsource(BrowserProfileManager.surf_and_extract)
    assert "self._load_effective_storage_state() if use_storage_state else None" in src


def test_baxx_context_manager_and_stop_delegate_to_shutdown():
    fake = object.__new__(Baxx)
    fake.shutdown = MagicMock()
    assert fake.__enter__() is fake
    assert fake.__exit__(None, None, None) is False
    fake.shutdown.assert_called_once()
    fake.stop()
    assert fake.shutdown.call_count == 2
