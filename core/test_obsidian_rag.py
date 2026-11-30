"""Tests for Obsidian Vault and Local RAG tools."""

from __future__ import annotations

import tempfile
from pathlib import Path
import pytest

from tools.obsidian import ObsidianVault
from tools.rag import LocalRAG


def test_obsidian_vault_lifecycle():
    with tempfile.TemporaryDirectory() as tmpdir:
        vault = ObsidianVault(vault_path=tmpdir)

        # 1. Write note
        res = vault.write_note("test_note", "Hello from Obsidian!")
        assert "Saved note" in res
        note_path = Path(tmpdir) / "test_note.md"
        assert note_path.exists()

        # Check permissions (0600)
        mode = oct(note_path.stat().st_mode & 0o777)
        assert mode == "0o600"

        # 2. Read note
        content = vault.read_note("test_note")
        assert content == "Hello from Obsidian!"

        # 3. List notes
        notes = vault.list_notes()
        assert "test_note.md" in notes

        # 4. Search notes
        matches = vault.search_notes("Obsidian")
        assert len(matches) == 1
        assert matches[0]["note"] == "test_note.md"

        # 5. Daily note
        res_daily = vault.daily_note("Log meeting notes.")
        assert "Appended to note" in res_daily or "Saved note" in res_daily

        # 6. Path traversal rejection
        with pytest.raises(PermissionError):
            vault.write_note("../../outside.md", "danger")


def test_local_rag_lifecycle():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "rag.db"
        rag = LocalRAG(db_path=db_path)

        # 1. Index document
        doc1 = "Python is a high-level, general-purpose programming language known for readability."
        chunks1 = rag.index_text(doc1, source="python_intro.txt", title="Python Overview")
        assert chunks1 > 0

        doc2 = "STM32 and ESP32 are popular 32-bit microcontrollers used in embedded IoT hardware systems."
        chunks2 = rag.index_text(doc2, source="mcu_hardware.txt", title="Microcontrollers")
        assert chunks2 > 0

        # 2. Status
        status = rag.status()
        assert status["documents"] == 2
        assert status["chunks"] >= 2

        # 3. Semantic query
        results = rag.query("microcontroller chips and IoT embedded boards", top_k=2)
        assert len(results) > 0
        assert "Microcontrollers" in results[0]["title"] or "ESP32" in results[0]["content"]

        results_py = rag.query("programming language syntax and code", top_k=2)
        assert len(results_py) > 0
        assert "Python" in results_py[0]["content"] or "Python" in results_py[0]["title"]


def test_baxx_commands_obsidian_and_rag(capsys):
    from baxx import Baxx
    b = Baxx()

    # /tools includes obsidian and rag capabilities
    b.handle("/tools")
    captured = capsys.readouterr().out
    assert "obsidian_read" in captured
    assert "rag_query" in captured

    # /obsidian command
    b.handle("/obsidian list")
    captured = capsys.readouterr().out
    assert "OBSIDIAN VAULT" in captured

    # /rag command
    b.handle("/rag status")
    captured = capsys.readouterr().out
    assert "LOCAL RAG & DATABASE" in captured
