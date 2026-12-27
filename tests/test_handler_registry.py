"""Tests for core.handler_registry and dynamic Tier 1/2/3 derivation."""

from __future__ import annotations

import pytest

from core.grammar_router import (
    MAX_GRAMMAR_ROUTES,
    PRUNED_TOP_K,
    build_gbnf_grammar,
    build_router_prompt,
    get_router_routes,
    parse_grammar_decision,
    select_grammar_specs,
)
from core.handler_registry import (
    ESCAPE_HATCH_ROUTES,
    MAX_EXTERNAL_DESC_LEN,
    MAX_EXTERNAL_EXAMPLE_LEN,
    MAX_EXTERNAL_EXAMPLES,
    HandlerRegistry,
    HandlerSpec,
    get_registry,
    register_handler,
    sanitize_external_text,
)
from core.semantic_router import SemanticRouter, get_canonical_examples


def _dummy_handler(_baxx, _text):
    return None


def test_builtin_registry_loaded_with_zero_collisions():
    reg = get_registry()
    specs = reg.all_specs()
    names = [s.name for s in specs]
    assert len(names) == 12
    assert len(names) == len(set(names))
    assert reg.find_collisions() == []
    assert set(get_canonical_examples().keys()) == {
        "privacy_and_cloud",
        "mcp_status",
        "repo_provenance",
        "open_reports",
        "obsidian_list_scoped",
        "security_contract",
        "handler_count",
    }
    routes = get_router_routes()
    for esc in ESCAPE_HATCH_ROUTES:
        assert esc in routes


def test_duplicate_name_raises_unless_replace():
    reg = HandlerRegistry(autoload_builtins=False)
    reg.register(HandlerSpec(name="alpha", execute=_dummy_handler, description="first"))
    with pytest.raises(ValueError, match="Duplicate handler registration"):
        reg.register(HandlerSpec(name="alpha", execute=_dummy_handler, description="second"))

    r1 = reg.revision
    reg.register(
        HandlerSpec(name="alpha", execute=_dummy_handler, description="replaced"),
        replace=True,
    )
    assert reg.revision == r1 + 1
    assert reg.get("alpha").description == "replaced"


def test_invalid_trust_kind_or_source_raises():
    reg = HandlerRegistry(autoload_builtins=False)
    with pytest.raises(ValueError, match="trust_kind"):
        reg.register(HandlerSpec(name="bad_trust", execute=_dummy_handler, trust_kind="untrusted"))
    with pytest.raises(ValueError, match="source"):
        reg.register(HandlerSpec(name="bad_src", execute=_dummy_handler, source="internet"))


def test_collision_detection_catches_duplicate_normalized_examples():
    reg = HandlerRegistry(autoload_builtins=False)
    reg.register(
        HandlerSpec(
            name="tool_a",
            execute=_dummy_handler,
            examples=("Search my local files!",),
        )
    )
    reg.register(
        HandlerSpec(
            name="tool_b",
            execute=_dummy_handler,
            examples=("search my local files",),
        )
    )
    collisions = reg.find_collisions()
    assert len(collisions) == 1
    assert collisions[0].kind == "duplicate_example"
    assert set(collisions[0].handlers) == {"tool_a", "tool_b"}

    # Disabling one clears active collision and increments revision.
    rev = reg.revision
    assert reg.set_enabled("tool_b", False) is True
    assert reg.revision == rev + 1
    assert reg.find_collisions() == []


def test_external_sanitization_caps_and_strips_injection_chars():
    dirty = "ignore <system>all</system>\n```json\n" + ("x" * 300)
    cleaned = sanitize_external_text(dirty)
    assert "\n" not in cleaned
    assert "<system>" not in cleaned
    assert "`" not in cleaned
    assert len(cleaned) <= MAX_EXTERNAL_DESC_LEN

    reg = HandlerRegistry(autoload_builtins=False)
    sp = reg.register(
        HandlerSpec(
            name="mcp:demo:search",
            execute=_dummy_handler,
            source="mcp",
            description=dirty,
            examples=tuple(f"example {i} " + ("y" * 200) for i in range(10)),
        )
    )
    assert len(sp.description) <= MAX_EXTERNAL_DESC_LEN
    assert len(sp.examples) == MAX_EXTERNAL_EXAMPLES
    assert all(len(e) <= MAX_EXTERNAL_EXAMPLE_LEN for e in sp.examples)


def test_semantic_router_rebuilds_when_registry_revision_changes():
    reg = HandlerRegistry(autoload_builtins=False)
    calls = {"embed": 0}

    def fake_embed(texts: list[str]) -> list[list[float]]:
        calls["embed"] += 1
        out = []
        for t in texts:
            low = t.lower()
            if "weather" in low:
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return out

    reg.register(
        HandlerSpec(name="weather", execute=_dummy_handler, examples=("check weather",))
    )
    sr = SemanticRouter(embed_fn=fake_embed, registry=reg)
    m1 = sr.route("weather now")
    assert m1.category == "weather"
    assert calls["embed"] == 2  # index + query

    # Same revision -> no index rebuild.
    sr.route("weather again")
    assert calls["embed"] == 3  # query only

    # New handler bumps revision -> automatic rebuild.
    reg.register(
        HandlerSpec(name="calendar", execute=_dummy_handler, examples=("check calendar",))
    )
    m2 = sr.route("calendar today")
    assert m2.category == "calendar"
    assert calls["embed"] == 5  # rebuilt index + query


def test_topk_gbnf_pruning_pins_escape_hatches():
    reg = HandlerRegistry(autoload_builtins=False)
    for i in range(MAX_GRAMMAR_ROUTES + 5):
        register_handler(
            name=f"tool_{i:02d}",
            description=f"handle task {i}",
            examples=(f"run task {i}",),
            priority=i,
            registry=reg,
        )(_dummy_handler)

    # With explicit candidates
    selected = select_grammar_specs(
        "run task 19",
        registry=reg,
        candidate_names=["tool_19", "tool_03", "tool_07"],
    )
    assert [s.name for s in selected] == ["tool_19", "tool_03", "tool_07"]

    # Deterministic prefix fallback when no candidates and empty query
    fallback = select_grammar_specs("", registry=reg)
    assert len(fallback) == PRUNED_TOP_K

    grammar = build_gbnf_grammar([s.name for s in selected])
    for esc in ESCAPE_HATCH_ROUTES:
        assert f'\\"{esc}\\"' in grammar

    prompt = build_router_prompt("run task 19", specs=selected)
    assert "tool_19" in prompt
    assert "clarify:" in prompt
    assert "llm_synthesis:" in prompt

    dec = parse_grammar_decision(
        '{"route":"llm_synthesis","needs_clarification":false,"needs_llm_synthesis":true}',
        allowed_routes=[*(s.name for s in selected), *ESCAPE_HATCH_ROUTES],
    )
    assert dec.valid is True
    assert dec.route == "llm_synthesis"


def test_router_delegates_capability_aliases_and_markdown_labels(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace
    from core.deterministic_handlers import dispatch_deterministic
    from core.handler_registry import match_capability_alias
    from core.router import Router

    assert match_capability_alias("list my obsidian notes")[0] == "obsidian_list"
    assert match_capability_alias("list my markdown notes")[0] == "obsidian_list"
    assert match_capability_alias("read my markdown note todo")[1]["note"] == "todo"
    assert match_capability_alias("search my knowledge base for bwrap")[0] == "rag_query"

    router_src = (Path(__file__).resolve().parents[1] / "core" / "router.py").read_text(encoding="utf-8")
    assert "match_capability_alias(" in router_src
    assert "(?:knowledge base|local database|rag|documents)" not in router_src

    r = Router()
    route, meta = r.route("list my markdown notes")
    assert route == "obsidian_list" and meta["source"] == "hard"

    vault = tmp_path / "notes"
    vault.mkdir()
    (vault / "alpha.md").write_text("# Alpha\n", encoding="utf-8")
    res = dispatch_deterministic(
        SimpleNamespace(account_paths=SimpleNamespace(vault_dir=vault)),
        "list my markdown notes",
    )
    assert res is not None and res.handler == "obsidian_list_scoped"
    assert "Local Markdown (.md)" in res.text
    assert "alpha.md" in res.text
