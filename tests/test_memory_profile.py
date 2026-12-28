"""Unit tests for zero-LLM Compact Profile Summary and Lazy Cross-Chat Recall."""

from __future__ import annotations

from types import SimpleNamespace

from core.chats import ChatStore
from core.memory import Memory
from core.memory_profile import (
    build_compact_profile_summary,
    clear_profile_cache,
    recall_cross_chat,
    should_recall_cross_chat,
)


def test_compact_profile_summary_dedups_and_caches(tmp_path):
    clear_profile_cache()
    mem = Memory(path=tmp_path / "memory.json")
    mem.remember("Project codename is ProjectKestrel")
    mem.remember("Target port is 9091")
    mem.remember("Target port is 9091")  # duplicate should be deduped

    persona = SimpleNamespace(
        path=tmp_path / "persona.json",
        state=SimpleNamespace(
            user_name="Mohith",
            location="Kurnool",
            learned_preferences=["Concise answers", "Concise answers"],
        ),
    )
    baxx = SimpleNamespace(memory=mem, persona=persona)

    summary = build_compact_profile_summary(baxx)
    assert "User: Mohith" in summary
    assert "Location: Kurnool" in summary
    assert "ProjectKestrel" in summary
    assert "9091" in summary
    assert summary.count("9091") == 1
    assert summary.count("Concise answers") == 1
    assert len(summary) <= 420

    # Cache invalidates automatically when a new fact is added
    mem.remember("Primary language is Python")
    summary2 = build_compact_profile_summary(baxx)
    assert "Primary language is Python" in summary2


def test_lazy_cross_chat_recall_only_triggers_on_explicit_cue(tmp_path):
    store = ChatStore(chats_dir=tmp_path / "chats")
    first = store.get_active_chat()
    store.append_turn("Remember our target port is 9091 for ProjectKestrel.", "Got it, port 9091 noted.")
    store.start_new_chat(require_feedback=False)

    baxx = SimpleNamespace(chat_store=store)

    # Normal prompt: never triggers cross-chat scan
    assert should_recall_cross_chat("What is Python?") is False
    assert recall_cross_chat(baxx, "What is Python?") == ""

    # Explicit past-chat cue: finds exact older chat snippet
    assert should_recall_cross_chat("What port did we pick in our last chat for ProjectKestrel?") is True
    ctx = recall_cross_chat(baxx, "What port did we pick in our last chat for ProjectKestrel?")
    assert "9091" in ctx
    assert "ProjectKestrel" in ctx
    assert first["id"] in ctx
