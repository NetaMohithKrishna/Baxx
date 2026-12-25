"""Pytest-wide runtime isolation so tests never mutate user data/ files."""

from __future__ import annotations

from pathlib import Path
import pytest


_OVERRIDE_VARS = (
    "BAXX_MEMORY_FILE",
    "BAXX_PERSONA_FILE",
    "BAXX_REPORTS_FILE",
    "BAXX_CHATS_DIR",
    "BAXX_SECRET_VAULT_FILE",
    "BAXX_WEB_APIS_FILE",
    "BAXX_BROWSER_PROFILE_DIR",
    "BAXX_ADAPTIVE_DIR",
    "BAXX_RESOURCE_MODE",
)


@pytest.fixture(autouse=True)
def _isolate_baxx_test_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect AccountManager primary storage and lessons store to tmp_path per test."""
    iso = tmp_path / "baxx_test_state"
    iso.mkdir(parents=True, exist_ok=True)
    for var in _OVERRIDE_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("BAXX_ACCOUNTS_FILE", str(iso / "accounts.json"))
    monkeypatch.setenv("BAXX_ACCOUNTS_ROOT", str(iso / "accounts"))
    monkeypatch.setenv("BAXX_ACCOUNTS_ISOLATE_PRIMARY", "1")
    monkeypatch.setenv("BAXX_CODING_LESSONS_FILE", str(iso / "coding_lessons.jsonl"))
    monkeypatch.setenv("BAXX_TRACES_DIR", str(iso / "traces"))
    monkeypatch.setenv("BAXX_RESOURCE_MODE_FILE", str(iso / "resource_mode.json"))
    monkeypatch.setattr("core.reports.DEFAULT_REPORTS_PATH", iso / "reports.jsonl")
    monkeypatch.setattr("core.agents.lessons.DEFAULT_LESSONS_PATH", iso / "coding_lessons.jsonl")
    monkeypatch.setattr("core.trace_store.DEFAULT_TRACES_DIR", iso / "traces")
    yield
    from core.handler_registry import get_registry

    reg = get_registry()
    reg.clear(source="mcp")
    reg.clear(source="plugin")
