"""Local SQLite-backed Vector & Hybrid RAG Engine for Baxx.

Stores documents and chunk embeddings locally in SQLite (data/rag/baxx_rag.db).
Embeddings are computed with all-MiniLM-L6-v2 (cached locally).
Zero external network calls; 100% private.
"""

from __future__ import annotations

import array
import math
import os
import sqlite3
import threading
import time
from pathlib import Path


from core.config import BASE_DIR

DEFAULT_DB_PATH = str(BASE_DIR / "data" / "rag" / "baxx_rag.db")
_RAG_MODEL_LOCK = threading.Lock()
_SHARED_RAG_MODEL = None


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


class LocalRAG:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path or DEFAULT_DB_PATH).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._model = None
        self._init_db()

    def _get_model(self):
        global _SHARED_RAG_MODEL
        if self._model is not None:
            return self._model
        with _RAG_MODEL_LOCK:
            if _SHARED_RAG_MODEL is None:
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                from sentence_transformers import SentenceTransformer

                want_cuda = os.environ.get("BAXX_RAG_DEVICE", "").strip().lower() == "cuda"
                device = "cuda" if want_cuda else "cpu"
                try:
                    _SHARED_RAG_MODEL = SentenceTransformer(
                        "all-MiniLM-L6-v2",
                        device=device,
                        model_kwargs={"low_cpu_mem_usage": False},
                    )
                except (RuntimeError, NotImplementedError, TypeError):
                    _SHARED_RAG_MODEL = SentenceTransformer("all-MiniLM-L6-v2", device="cpu")
            self._model = _SHARED_RAG_MODEL
        return self._model

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT UNIQUE NOT NULL,
                    title TEXT,
                    char_count INTEGER,
                    created_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id INTEGER NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding BLOB,
                    FOREIGN KEY(doc_id) REFERENCES documents(id) ON DELETE CASCADE
                );
            """)
            conn.commit()
        # Ensure 0600 permissions
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _embed(self, texts: list[str]) -> list[list[float]]:
        model = self._get_model()
        vectors = model.encode(texts, convert_to_numpy=True, show_progress_bar=False)
        return [v.tolist() for v in vectors]

    def _chunk_text(self, text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
        words = text.split()
        if not words:
            return []
        chunks = []
        i = 0
        while i < len(words):
            chunk = " ".join(words[i:i + chunk_size])
            chunks.append(chunk)
            i += (chunk_size - overlap)
        return chunks

    def index_text(self, text: str, source: str, title: str = "") -> int:
        """Index a text body under a source identifier."""
        clean_text = text.strip()
        if not clean_text:
            return 0
        chunks = self._chunk_text(clean_text)
        if not chunks:
            return 0

        embeddings = self._embed(chunks)

        with sqlite3.connect(self.db_path) as conn:
            # Delete old doc if re-indexing
            conn.execute("DELETE FROM documents WHERE source = ?", (source,))
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO documents (source, title, char_count, created_at) VALUES (?, ?, ?, ?)",
                (source, title or source, len(clean_text), time.time()),
            )
            doc_id = cursor.lastrowid

            for idx, (chunk, emb) in enumerate(zip(chunks, embeddings)):
                emb_blob = array.array("f", emb).tobytes()
                cursor.execute(
                    "INSERT INTO chunks (doc_id, chunk_index, content, embedding) VALUES (?, ?, ?, ?)",
                    (doc_id, idx, chunk, emb_blob),
                )
            conn.commit()
        return len(chunks)

    def index_file(
        self,
        file_path: str | Path,
        allowed_roots: list[Path] | None = None,
    ) -> int:
        """Read and index a single document file after sensitive-path validation."""
        from core.integration.security import validate_safe_read_path
        p = validate_safe_read_path(file_path, allowed_roots=allowed_roots)
        if not p.exists() or not p.is_file():
            return 0
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 0
        return self.index_text(text, source=str(p), title=p.name)

    def index_directory(
        self,
        dir_path: str | Path,
        extensions: tuple = (".md", ".txt"),
        allowed_roots: list[Path] | None = None,
    ) -> dict[str, int]:
        """Index all matching files in a directory after path validation."""
        from core.integration.security import validate_safe_read_path
        root = validate_safe_read_path(dir_path, allowed_roots=allowed_roots)
        if not root.exists() or not root.is_dir():
            return {"indexed_files": 0, "total_chunks": 0}

        indexed = 0
        total_chunks = 0
        for ext in extensions:
            for f in root.rglob(f"*{ext}"):
                try:
                    c = self.index_file(f, allowed_roots=allowed_roots)
                except PermissionError:
                    continue
                if c > 0:
                    indexed += 1
                    total_chunks += c
        return {"indexed_files": indexed, "total_chunks": total_chunks}

    def query(self, query_text: str, top_k: int = 3, source_prefix: str | None = None) -> list[dict]:
        """Perform semantic vector retrieval over indexed chunks (optionally scoped by source prefix)."""
        q = query_text.strip()
        if not q:
            return []

        q_emb = self._embed([q])[0]

        results = []
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            if source_prefix:
                cursor.execute(
                    """
                    SELECT c.id, c.content, c.embedding, d.source, d.title
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE d.source LIKE ?
                    """,
                    (f"{source_prefix}%",),
                )
            else:
                cursor.execute("""
                    SELECT c.id, c.content, c.embedding, d.source, d.title
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                """)
            rows = cursor.fetchall()

            for chunk_id, content, emb_blob, source, title in rows:
                if not emb_blob:
                    continue
                emb_arr = array.array("f")
                emb_arr.frombytes(emb_blob)
                score = _cosine_similarity(q_emb, emb_arr.tolist())
                results.append({
                    "chunk_id": chunk_id,
                    "content": content,
                    "score": round(score, 4),
                    "source": source,
                    "title": title,
                })

        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]

    def list_documents(self, source_prefix: str | None = None) -> list[dict]:
        """List indexed documents (optionally filtered by source prefix)."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            if source_prefix:
                cursor.execute(
                    """
                    SELECT d.source, d.title, d.char_count, d.created_at, COUNT(c.id) AS chunk_count
                    FROM documents d
                    LEFT JOIN chunks c ON c.doc_id = d.id
                    WHERE d.source LIKE ?
                    GROUP BY d.id
                    ORDER BY d.created_at DESC
                    """,
                    (f"{source_prefix}%",),
                )
            else:
                cursor.execute(
                    """
                    SELECT d.source, d.title, d.char_count, d.created_at, COUNT(c.id) AS chunk_count
                    FROM documents d
                    LEFT JOIN chunks c ON c.doc_id = d.id
                    GROUP BY d.id
                    ORDER BY d.created_at DESC
                    """
                )
            rows = cursor.fetchall()
        return [
            {"source": s, "title": t, "char_count": c, "created_at": ts, "chunks": cnt}
            for s, t, c, ts, cnt in rows
        ]

    def delete_document(self, source: str) -> bool:
        """Delete an indexed document and its chunks by source identifier."""
        clean = str(source or "").strip()
        if not clean:
            return False
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            rows = conn.execute(
                "SELECT id FROM documents WHERE source = ? OR title = ?",
                (clean, clean),
            ).fetchall()
            if not rows:
                return False
            for (doc_id,) in rows:
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
                conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            conn.commit()
        return True

    def status(self) -> dict[str, int]:
        """Return counts of indexed documents and chunks."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM documents")
            docs = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM chunks")
            chunks = cursor.fetchone()[0]
        return {"documents": docs, "chunks": chunks}
