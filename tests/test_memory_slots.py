"""Unit tests for singular-slot memory upsert, superseded history, and placeholder guards."""

from __future__ import annotations

from pathlib import Path

from core.memory import Memory
from core.persona import PersonaManager


def test_upsert_slot_supersedes_old_and_preserves_history(tmp_path: Path) -> None:
    mem = Memory(path=tmp_path / "mem.json")
    mem.long = [{"text": "User's name is user", "category": "identity"}]  # legacy row

    mem.upsert_slot(
        "identity:user_name",
        "User's name is Mohith",
        category="identity",
        legacy_prefixes=("User's name is ",),
    )

    active = [m["text"] for m in mem.current()["long"]]
    assert active == ["User's name is Mohith"]

    hist = mem.slot_history("identity:user_name")
    assert len(hist) == 2
    assert hist[0]["superseded_by"] == "User's name is Mohith"
    assert "superseded_at" in hist[0]


def test_persona_blocks_placeholder_names_and_upserts_location(tmp_path: Path) -> None:
    mem = Memory(path=tmp_path / "mem.json")
    pm = PersonaManager(path=tmp_path / "persona.json")

    pm.learn_from_message("my name is user", memory=mem)
    assert mem.current()["long"] == []

    pm.learn_from_message("my name is Mohith", memory=mem)
    pm.learn_from_message("i live in Kurnool", memory=mem)
    pm.learn_from_message("i live in Hyderabad", memory=mem)

    active = [m["text"] for m in mem.current()["long"]]
    assert "User's name is Mohith" in active
    assert "User lives in Hyderabad" in active
    assert "User lives in Kurnool" not in active
    assert len(mem.slot_history("identity:location")) == 2


def test_recall_memory_entries_dedupes_legacy_and_sounds_natural() -> None:
    from types import SimpleNamespace
    from core.dispatcher_memory import recall_memory_entries

    fake_baxx = SimpleNamespace(
        memory=SimpleNamespace(
            current=lambda: {
                "long": [
                    {"text": "User's name is user", "category": "identity"},
                    {"text": "User's name is mohith", "category": "identity"},
                ]
            }
        ),
        persona=None,
    )
    out = recall_memory_entries(fake_baxx, "what is my name?")
    assert out == "Your name is Mohith."
    assert "Memory (" not in out
    assert "I remember:" not in out
