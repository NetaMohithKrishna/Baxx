"""Tests for opt-in SHA-256 hash-pinned plugins loader and mutating command ToolResult wrapper."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from core.handler_registry import HandlerRegistry
from core.mutating_commands import is_mutating_command, run_mutating_command
from core.plugins import inspect_plugins, load_verified_plugins


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_plugins_disabled_by_default_and_require_matching_hash(tmp_path: Path):
    pdir = tmp_path / "plugins"
    pdir.mkdir()
    good_code = (
        "from core.handler_registry import HandlerSpec\n"
        "def _run(b, t): return None\n"
        "def register(reg):\n"
        "    reg.register(HandlerSpec(name='plug_ok', execute=_run, source='plugin', description='ok'), replace=True)\n"
    )
    bad_code = "raise RuntimeError('should never execute')\n"
    unpinned_code = "raise RuntimeError('unpinned should never execute')\n"

    (pdir / "good.py").write_text(good_code, encoding="utf-8")
    (pdir / "bad.py").write_text(bad_code, encoding="utf-8")
    (pdir / "unpinned.py").write_text(unpinned_code, encoding="utf-8")
    (pdir / "manifest.json").write_text(
        json.dumps({"good.py": _sha256(good_code), "bad.py": "0" * 64}),
        encoding="utf-8",
    )

    statuses = {s.filename: s.status for s in inspect_plugins(pdir)}
    assert statuses == {
        "good.py": "verified",
        "bad.py": "hash_mismatch",
        "unpinned.py": "unpinned",
    }

    reg = HandlerRegistry(autoload_builtins=False)
    # Disabled by default -> nothing loads.
    loaded_off, _ = load_verified_plugins(pdir, allow_local_plugins=False, registry=reg)
    assert loaded_off == []
    assert reg.get("plug_ok") is None

    # Explicitly enabled -> ONLY hash-verified good.py loads.
    loaded_on, final_statuses = load_verified_plugins(pdir, allow_local_plugins=True, registry=reg)
    assert loaded_on == ["good.py"]
    assert reg.get("plug_ok") is not None
    by_name = {s.filename: s.status for s in final_statuses}
    assert by_name["good.py"] == "loaded"
    assert by_name["bad.py"] == "hash_mismatch"
    assert by_name["unpinned.py"] == "unpinned"


def test_plugins_reject_symlinks(tmp_path: Path):
    pdir = tmp_path / "plugins"
    pdir.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("X = 1\n", encoding="utf-8")
    (pdir / "link.py").symlink_to(outside)

    statuses = inspect_plugins(pdir)
    assert len(statuses) == 1
    assert statuses[0].status == "symlink_blocked"


def test_mutating_command_tool_result_envelopes():
    assert is_mutating_command("/mcp approve demo") is True
    assert is_mutating_command("/activate foo") is True
    assert is_mutating_command("/deactivate foo") is True
    assert is_mutating_command("/vault status") is True
    assert is_mutating_command("/account list") is True
    assert is_mutating_command("/help") is False

    r_non = run_mutating_command(object(), "/help")
    assert r_non.ok is False and r_non.code == "NOT_MUTATING"

    with patch("core.mutating_commands.run_subsystem_command", return_value=(True, "Baxx: Execution blocked: mcp (deny)")):
        r_deny = run_mutating_command(object(), "/mcp approve demo")
        assert r_deny.ok is False and r_deny.code == "POLICY_DENIED"
        assert r_deny.gate_decision == "deny" and r_deny.retryable is False

    with patch("core.mutating_commands.run_subsystem_command", return_value=(True, "[/activate] error: ValueError: missing")):
        r_err = run_mutating_command(object(), "/activate foo")
        assert r_err.ok is False and r_err.code == "COMMAND_ERROR" and r_err.retryable is False

    with patch("core.mutating_commands.run_subsystem_command", return_value=(True, "Activated foo.")):
        r_ok = run_mutating_command(object(), "/activate foo")
        assert r_ok.ok is True and r_ok.gate_decision == "allow"
        assert r_ok.data["command"] == "/activate"
        assert "Activated foo." in r_ok.data["output"]
