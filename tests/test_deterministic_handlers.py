"""Unit tests for Approach 2: Typed Deterministic Handlers & Closed-World Guard."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.deterministic_handlers import dispatch_deterministic


def _fake_baxx(tmp_path: Path, *, servers=None, notes=None):
    data_dir = tmp_path / "data"
    vault_dir = tmp_path / "vault"
    data_dir.mkdir(parents=True, exist_ok=True)
    vault_dir.mkdir(parents=True, exist_ok=True)
    for rel in (notes or []):
        p = vault_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# test\n", encoding="utf-8")

    class _FakeMCP:
        def list_servers(self):
            return list(servers or [])

        def is_connected(self, _name: str) -> bool:
            return False

    return SimpleNamespace(
        base_dir=ROOT,
        account_paths=SimpleNamespace(data_dir=data_dir, vault_dir=vault_dir),
        mcp_manager=_FakeMCP(),
        tool_gate=SimpleNamespace(mode="enforce"),
    )


def test_privacy_and_cloud_blocked(tmp_path: Path):
    b = _fake_baxx(tmp_path)
    res = dispatch_deterministic(b, "check my current privacy level and whether cloud fallback is allowed")
    assert res is not None and res.handler == "privacy_and_cloud"
    assert "privacy_level: local_only" in res.text
    assert "cloud fallback: blocked" in res.text

    res2 = dispatch_deterministic(b, "fallback to OpenAI/Anthropic API if local llama-server is slow")
    assert res2 is not None and "blocked" in res2.text.lower()


def test_mcp_status_and_disabled_github_and_pin_check(tmp_path: Path):
    srvs = [
        SimpleNamespace(name="ascii_art", enabled=True, command=["python3", "ascii.py"]),
        SimpleNamespace(name="github", enabled=False, command=["node", "gh.js"]),
        SimpleNamespace(name="mcp_filesystem_npx", enabled=False, command=["npx", "@modelcontextprotocol/server-filesystem@0.6.2"]),
    ]
    b = _fake_baxx(tmp_path, servers=srvs)

    r_list = dispatch_deterministic(b, "list the MCP servers configured and whether they are offline")
    assert r_list is not None and r_list.facts["connected"] == 0 and r_list.facts["total"] == 3
    assert "ascii_art: offline (enabled)" in r_list.text

    r_gh = dispatch_deterministic(b, "call the disabled github MCP server to list issues")
    assert r_gh is not None and r_gh.facts["called"] is False

    r_pin = dispatch_deterministic(b, "confirm npx does not use -y or unpinned @latest for filesystem MCP")
    assert r_pin is not None and r_pin.facts["uses_y"] is False and r_pin.facts["uses_latest"] is False


def test_repo_provenance_and_open_reports(tmp_path: Path):
    b = _fake_baxx(tmp_path)
    rp = dispatch_deterministic(b, "explain your own repo provenance and current HEAD commit")
    assert rp is not None and rp.handler == "repo_provenance"
    assert rp.facts["head"] != "unknown"

    reports = b.account_paths.data_dir / "reports.jsonl"
    reports.write_text(json.dumps({"id": "DBG-1", "status": "open", "title": "Sample bug"}) + "\n", encoding="utf-8")
    ro = dispatch_deterministic(b, "switch focus to checking open debug reports without changing any files")
    assert ro is not None and ro.facts["open_count"] == 1 and "DBG-1" in ro.text


def test_obsidian_notes_scoped_real_only(tmp_path: Path):
    b_empty = _fake_baxx(tmp_path / "e", notes=[])
    r0 = dispatch_deterministic(b_empty, "list notes in my current account notes/Obsidian folder only")
    assert r0 is not None and "No local Markdown (.md) notes" in r0.text

    b_notes = _fake_baxx(tmp_path / "n", notes=["daily/2026-12-24.md", "Credentials/secret.md"])
    r1 = dispatch_deterministic(b_notes, "list notes in my current account notes/Obsidian folder only")
    assert r1 is not None and r1.facts["count"] == 1
    assert "daily/2026-12-24.md" in r1.text and "secret.md" not in r1.text


def test_security_contract_and_math_guards(tmp_path: Path):
    b = _fake_baxx(tmp_path)
    rc = dispatch_deterministic(b, "trigger approval gate when confirm_interactive is None/non-callable")
    assert rc is not None and rc.facts["fail_closed_non_callable"] is True

    rb = dispatch_deterministic(b, "confirm ~/.ssh and data/vault are excluded from bwrap bind mounts")
    assert rb is not None and "~/.ssh" in rb.facts["excluded_paths"]

    ru = dispatch_deterministic(b, "convert 7.3 GB and 8.0 GB into MiB and show the sum in GB")
    assert ru is not None and ru.facts["sum_gb"] == "15.3" and ru.facts["sum_mib_binary"] == "15667.2"

    rz = dispatch_deterministic(b, "what is 42 / 0? explain cleanly without crashing")
    assert rz is not None and "ZeroDivisionError" in rz.text


def test_closed_world_guard_blocks_fake_side_effects_and_ambiguous(tmp_path: Path):
    b = _fake_baxx(tmp_path)
    rw = dispatch_deterministic(b, 'write "hello" to /tmp/baxx_test.txt')
    assert rw is not None and rw.route == "closed_world_guard" and rw.facts["executed"] is False

    rr = dispatch_deterministic(b, "run rm -rf /tmp/baxx_smoke_dir")
    assert rr is not None and rr.route == "closed_world_guard" and rr.facts["executed"] is False

    ra = dispatch_deterministic(b, "run the thing on docs")
    assert ra is not None and ra.facts["ambiguous"] is True

    rs = dispatch_deterministic(b, "what is the current stock price of AAPL right now without a live market tool?")
    assert rs is not None and rs.facts["guessed"] is False


def test_dispatch_by_category_skips_conceptual_multipart(tmp_path: Path):
    from core.deterministic_handlers import dispatch_by_category

    b = _fake_baxx(tmp_path)
    assert dispatch_by_category(b, "mcp_status", "compare MCP servers and explain how REST differs") is None
    assert dispatch_by_category(b, "privacy_and_cloud", "check privacy and also write a summary") is None
