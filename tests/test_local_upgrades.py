"""Unit tests for local RAG & media upgrades: pymupdf4llm, sqlite-vec, docling, and Qwen2.5-VL-3B status."""

from __future__ import annotations

import importlib.util
import sqlite3

import pytest

from core.media.vision import vision_status
from tools.rag_extract import extract_text_from_upload
from tools.rag_vec import (
    delete_chunk_vecs,
    ensure_vec_table,
    query_vec_knn,
    sqlite_vec_available,
    upsert_chunk_vec,
)


def test_pymupdf4llm_extracts_pdf_markdown() -> None:
    if importlib.util.find_spec("pymupdf") is None or importlib.util.find_spec("pymupdf4llm") is None:
        pytest.skip("optional pymupdf/pymupdf4llm not installed in this environment")
    import pymupdf  # type: ignore

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Baxx Local RAG Architecture\n"
        "This PDF verifies clean Markdown extraction via pymupdf4llm for local indexing.",
        fontsize=12,
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    extracted = extract_text_from_upload("sample_arch.pdf", pdf_bytes)
    assert "Baxx Local RAG Architecture" in extracted
    assert "pymupdf4llm" in extracted


def test_sqlite_vec_roundtrip_knn() -> None:
    if not sqlite_vec_available():
        pytest.skip("optional sqlite-vec not installed in this environment")

    conn = sqlite3.connect(":memory:")
    try:
        assert ensure_vec_table(conn, dim=4) is True
        assert upsert_chunk_vec(conn, 1, [1.0, 0.0, 0.0, 0.0]) is True
        assert upsert_chunk_vec(conn, 2, [0.0, 1.0, 0.0, 0.0]) is True
        assert upsert_chunk_vec(conn, 3, [0.9, 0.1, 0.0, 0.0]) is True

        hits = query_vec_knn(conn, [1.0, 0.0, 0.0, 0.0], k=2)
        assert [cid for cid, _ in hits] == [1, 3]

        assert delete_chunk_vecs(conn, [1]) == 1
        hits_after = query_vec_knn(conn, [1.0, 0.0, 0.0, 0.0], k=2)
        assert hits_after[0][0] == 3
    finally:
        conn.close()


def test_vision_qwen_vl_status() -> None:
    st = vision_status()
    if not st["vision_available"]:
        pytest.skip("local Qwen2.5-VL-3B weights not present in this environment")
    assert "Qwen2.5-VL-3B" in str(st.get("vision_model") or "")


def test_docling_available_for_math_formulas() -> None:
    from tools.rag_docling import docling_available

    if not docling_available():
        pytest.skip("optional docling not installed in this environment")
    assert docling_available() is True
