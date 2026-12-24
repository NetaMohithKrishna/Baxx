"""Unit tests for Approach 5: MiniLM Semantic Router (Tier 2)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.deterministic_handlers import dispatch_by_category
from core.semantic_router import SemanticRouter


def _bag_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic lightweight bag-of-keywords embedder for unit testing."""
    vocab = [
        "privacy", "cloud", "fallback", "local", "openai", "anthropic",
        "mcp", "server", "connected", "offline", "protocol",
        "git", "repo", "provenance", "head", "commit", "branch",
        "debug", "report", "reports", "open", "pending",
        "obsidian", "notes", "markdown", "vault", "account",
        "toolgate", "approval", "confirm_interactive", "bwrap", "sandbox",
    ]
    out: list[list[float]] = []
    for t in texts:
        low = t.lower()
        out.append([1.0 if kw in low else 0.0 for kw in vocab])
    return out


def test_semantic_router_dispatch_and_margin():
    router = SemanticRouter(embed_fn=_bag_embed, high_threshold=0.55, clarify_threshold=0.35, min_margin=0.08)

    m_priv = router.route("is my privacy restricted to local inference or cloud fallback?")
    assert m_priv.category == "privacy_and_cloud"
    assert m_priv.decision == "dispatch"

    m_mcp = router.route("which mcp server protocol tools are connected right now?")
    assert m_mcp.category == "mcp_status"
    assert m_mcp.decision == "dispatch"

    m_none = router.route("write me a poem about autumn rain")
    assert m_none.decision == "none"


def test_semantic_router_graceful_fallback_on_error():
    def _boom(_texts: list[str]):
        raise RuntimeError("model missing")

    router = SemanticRouter(embed_fn=_boom)
    m = router.route("check my privacy")
    assert m.decision == "none" and m.score == 0.0


def test_dispatch_by_category_executes_live_handler(tmp_path: Path):
    fake_baxx = SimpleNamespace(
        base_dir=ROOT,
        account_paths=SimpleNamespace(data_dir=tmp_path, vault_dir=tmp_path / "vault"),
        mcp_manager=SimpleNamespace(list_servers=lambda: [], is_connected=lambda _n: False),
        tool_gate=SimpleNamespace(mode="enforce"),
    )
    res = dispatch_by_category(fake_baxx, "privacy_and_cloud", "am I restricted to local mode?")
    assert res is not None and res.handler == "privacy_and_cloud"
    assert "privacy_level: local_only" in res.text

    res_repo = dispatch_by_category(fake_baxx, "repo_provenance", "what commit am I on?")
    assert res_repo is not None and res_repo.handler == "repo_provenance"
    assert res_repo.facts["head"] != "unknown"
