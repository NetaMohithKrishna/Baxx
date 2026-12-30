"""Unit tests for Mem0-style StructuredMemoryStore and whole-expression div_by_zero."""

from __future__ import annotations

from pathlib import Path

from core.deterministic_handlers.math_date_handlers import _handle_div_by_zero
from core.memory_graph import StructuredMemoryStore, extract_ops_with_gbnf


def test_structured_memory_add_update_delete_and_history(tmp_path: Path) -> None:
    store = StructuredMemoryStore(db_path=tmp_path / "facts.db")
    c1 = store.apply_ops([
        {"op": "ADD", "entity": "billing_v2", "field": "owner", "value": "Priya"},
        {"op": "ADD", "entity": "billing_v2", "field": "port", "value": "18400"},
        {"op": "ADD", "entity": "identity", "field": "user_name", "value": "user"},  # junk blocked
    ])
    assert c1["added"] == 2 and c1["skipped"] == 1

    c2 = store.apply_ops([
        {"op": "UPDATE", "entity": "billing_v2", "field": "port", "value": "19401"},
        {"op": "DELETE", "entity": "billing_v2", "field": "owner", "value": ""},
    ])
    assert c2["updated"] == 1 and c2["deleted"] == 1

    active = store.query(entity="billing_v2")
    assert [(r["field"], r["value"]) for r in active] == [("port", "19401")]
    assert store.format_entity("billing_v2") == "billing_v2: port=19401."

    hist = store.query(entity="billing_v2", field="port", include_history=True)
    assert [r["value"] for r in hist] == ["18400", "19401"]
    assert hist[0]["superseded_by"] == "19401"


def test_extract_ops_with_gbnf_parses_array() -> None:
    ops = extract_ops_with_gbnf(
        None,
        "Update billing_v2 port to 19401.",
        complete_fn=lambda _p: '[{"op":"UPDATE","entity":"billing_v2","field":"port","value":"19401"}]',
    )
    assert ops == [{"op": "UPDATE", "entity": "billing_v2", "field": "port", "value": "19401"}]


def test_div_by_zero_structural_whole_expression_rule() -> None:
    assert _handle_div_by_zero(None, "5/0") is not None
    assert _handle_div_by_zero(None, "What is 10 / 0?") is not None
    assert _handle_div_by_zero(None, "calculate 0/0") is not None
    assert _handle_div_by_zero(None, "In my telemetry, sensor read 0/0. How many lines in core/memory.py?") is None
    assert _handle_div_by_zero(None, "In my log, uptime dropped to 0/0 right as the server hit Hyderabad.") is None


def test_coalesce_ops_keeps_only_latest_value_per_slot(tmp_path: Path) -> None:
    from core.memory_graph import coalesce_ops

    raw = [
        {"op": "ADD", "entity": "billing_v2", "field": "port", "value": "1000"},
        {"op": "DELETE", "entity": "billing_v2", "field": "port", "value": ""},
        {"op": "ADD", "entity": "billing_v2", "field": "port", "value": "2000"},
        {"op": "ADD", "entity": "billing_v2", "field": "owner", "value": "Priya"},
    ]
    coalesced = coalesce_ops(raw)
    assert len(coalesced) == 2
    assert coalesced == [
        {"op": "ADD", "entity": "billing_v2", "field": "port", "value": "2000"},
        {"op": "ADD", "entity": "billing_v2", "field": "owner", "value": "Priya"},
    ]

    store = StructuredMemoryStore(db_path=tmp_path / "coalesce.db")
    counts = store.apply_ops(coalesced)
    assert counts["added"] == 2 and counts["updated"] == 0 and counts["deleted"] == 0
    assert store.format_entity("billing_v2") == "billing_v2: port=2000, owner=Priya."


def test_store_for_baxx_isolates_accounts_and_feeds_recall(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from core.dispatcher_memory import recall_memory_entries
    from core.memory_graph import store_for_baxx

    acct1 = SimpleNamespace(memory=SimpleNamespace(long_path=tmp_path / "acct1" / "mem.json", current=lambda: {"long": []}), persona=None)
    acct2 = SimpleNamespace(memory=SimpleNamespace(long_path=tmp_path / "acct2" / "mem.json", current=lambda: {"long": []}), persona=None)

    store_for_baxx(acct1).apply_ops([{"op": "ADD", "entity": "billing_v2", "field": "port", "value": "19401"}])
    assert "19401" in recall_memory_entries(acct1, "what is billing_v2 port?")
    assert "19401" in store_for_baxx(acct1).format_compact_context()
    # Account 2 stays strictly isolated
    assert "19401" not in recall_memory_entries(acct2, "what is billing_v2 port?")
    assert store_for_baxx(acct2).format_compact_context() == ""


def test_parse_structured_kv_ops_handles_all_real_chat_prompts() -> None:
    from core.memory_graph import parse_structured_kv_ops

    ops1 = parse_structured_kv_ops("Save: token_alpha is ZETA-7741, region is ap-south-1, and freeze_window is off.")
    assert [(o["field"], o["value"]) for o in ops1] == [
        ("token_alpha", "ZETA-7741"),
        ("region", "ap-south-1"),
        ("freeze_window", "off"),
    ]
    ops2 = parse_structured_kv_ops("Store release_tag = v4.0.0-rc1.")
    assert ops2 == [{"op": "ADD", "entity": "kv", "field": "release_tag", "value": "v4.0.0-rc1", "category": "project"}]

    ops3 = parse_structured_kv_ops("Actually, release_tag is now v4.0.0-rc2; also set rollback_enabled = false.")
    assert [(o["field"], o["value"]) for o in ops3] == [
        ("release_tag", "v4.0.0-rc2"),
        ("rollback_enabled", "false"),
    ]
    ops4 = parse_structured_kv_ops("Update billing_v2 port to 19401.")
    assert ops4 == [{"op": "UPDATE", "entity": "billing_v2", "field": "port", "value": "19401"}]

    ops5 = parse_structured_kv_ops("Forget the owner of billing_v2 completely.")
    assert ops5 == [{"op": "DELETE", "entity": "billing_v2", "field": "owner", "value": ""}]

    # Normal questions must NOT produce write ops
    assert parse_structured_kv_ops("What is the current release_tag?") == []
