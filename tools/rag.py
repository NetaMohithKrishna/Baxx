"""Local SQLite-backed Vector & Hybrid RAG Engine for Baxx.

Stores documents and chunk embeddings locally in SQLite (data/rag/baxx_rag.db).
Embeddings are computed with all-MiniLM-L6-v2 (cached locally).
Zero external network calls; 100% private.
"""

from __future__ import annotations

import array
import io
import math
import os
import re
import sqlite3
import threading
import time
import zipfile
import xml.etree.ElementTree as ET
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


def extract_text_from_upload(filename: str, raw_bytes: bytes) -> str:
    """Extract readable text from uploaded TXT, MD, code, CSV, HTML, DOCX, or PDF bytes."""
    ext = Path(filename or "upload.txt").suffix.lower()
    if ext in (".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".py", ".js", ".ts", ".log", ".yaml", ".yml", ".toml", ".ini", ".sh"):
        return raw_bytes.decode("utf-8", errors="replace")
    if ext in (".html", ".htm", ".xhtml"):
        from core.research.fetcher import html_to_markdown
        return html_to_markdown(raw_bytes.decode("utf-8", errors="replace"))
    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            paras: list[str] = []
            for p_el in root.iter():
                if p_el.tag.endswith("}p"):
                    runs = [t_el.text for t_el in p_el.iter() if t_el.tag.endswith("}t") and t_el.text]
                    line = "".join(runs).strip()
                    if line:
                        paras.append(line)
            return "\n".join(paras)
        except Exception as exc:
            raise ValueError(f"Could not parse DOCX file: {exc}") from exc
    if ext == ".pdf":
        try:
            import pypdf  # type: ignore
        except ImportError as exc:
            raise ValueError("PDF upload requires 'pypdf' in the active Python environment.") from exc
        try:
            reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
            pages = [(pg.extract_text() or "").strip() for pg in reader.pages]
            return "\n\n".join(p for p in pages if p)
        except Exception as exc:
            raise ValueError(f"Could not parse PDF file: {exc}") from exc
    if b"\x00" in raw_bytes[:4096]:
        raise ValueError(f"Unsupported binary file type: {ext or 'unknown'}")
    return raw_bytes.decode("utf-8", errors="replace")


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
            self._has_fts5 = False
            try:
                conn.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
                    USING fts5(chunk_id UNINDEXED, doc_id UNINDEXED, title, content, tokenize='unicode61');
                """)
                self._has_fts5 = True
                # Migrate any pre-existing chunks into chunks_fts automatically
                missing = conn.execute(
                    """
                    SELECT c.id, c.doc_id, COALESCE(d.title, ''), c.content
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE NOT EXISTS (
                        SELECT 1 FROM chunks_fts f WHERE CAST(f.chunk_id AS INTEGER) = c.id
                    )
                    """
                ).fetchall()
                if missing:
                    conn.executemany(
                        "INSERT INTO chunks_fts (chunk_id, doc_id, title, content) VALUES (?, ?, ?, ?)",
                        missing,
                    )
            except sqlite3.OperationalError:
                self._has_fts5 = False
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
            # Delete old doc + FTS entries if re-indexing
            old_ids = [r[0] for r in conn.execute("SELECT id FROM documents WHERE source = ?", (source,)).fetchall()]
            if old_ids and getattr(self, "_has_fts5", False):
                for oid in old_ids:
                    conn.execute("DELETE FROM chunks_fts WHERE CAST(doc_id AS INTEGER) = ?", (oid,))
            conn.execute("DELETE FROM documents WHERE source = ?", (source,))
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO documents (source, title, char_count, created_at) VALUES (?, ?, ?, ?)",
                (source, title or source, len(clean_text), time.time()),
            )
            doc_id = cursor.lastrowid
            doc_title = title or source

            for idx, (chunk, emb) in enumerate(zip(chunks, embeddings)):
                emb_blob = array.array("f", emb).tobytes()
                cursor.execute(
                    "INSERT INTO chunks (doc_id, chunk_index, content, embedding) VALUES (?, ?, ?, ?)",
                    (doc_id, idx, chunk, emb_blob),
                )
                chunk_row_id = cursor.lastrowid
                if getattr(self, "_has_fts5", False):
                    cursor.execute(
                        "INSERT INTO chunks_fts (chunk_id, doc_id, title, content) VALUES (?, ?, ?, ?)",
                        (chunk_row_id, doc_id, doc_title, chunk),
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
        """Perform hybrid (SQLite FTS5 BM25 + semantic MiniLM vector RRF) retrieval over indexed chunks."""
        q = query_text.strip()
        if not q:
            return []

        q_emb = self._embed([q])[0]
        q_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.-]{2,}", q)]

        results: list[dict] = []
        fts_ranks: dict[int, int] = {}
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            if getattr(self, "_has_fts5", False) and q_tokens:
                fts_terms = [f'"{tok.replace(chr(34), "")}"' for tok in dict.fromkeys(q_tokens[:10])]
                fts_query = " OR ".join(fts_terms)
                try:
                    if source_prefix:
                        fts_rows = cursor.execute(
                            """
                            SELECT CAST(f.chunk_id AS INTEGER)
                            FROM chunks_fts f
                            JOIN documents d ON CAST(f.doc_id AS INTEGER) = d.id
                            WHERE chunks_fts MATCH ? AND d.source LIKE ?
                            ORDER BY bm25(chunks_fts)
                            LIMIT ?
                            """,
                            (fts_query, f"{source_prefix}%", max(20, top_k * 5)),
                        ).fetchall()
                    else:
                        fts_rows = cursor.execute(
                            """
                            SELECT CAST(f.chunk_id AS INTEGER)
                            FROM chunks_fts f
                            WHERE chunks_fts MATCH ?
                            ORDER BY bm25(chunks_fts)
                            LIMIT ?
                            """,
                            (fts_query, max(20, top_k * 5)),
                        ).fetchall()
                    for r_idx, (cid,) in enumerate(fts_rows, start=1):
                        fts_ranks[int(cid)] = r_idx
                except sqlite3.OperationalError:
                    fts_ranks = {}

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

            vec_items: list[tuple[int, str, float, str, str]] = []
            for chunk_id, content, emb_blob, source, title in rows:
                if not emb_blob:
                    continue
                emb_arr = array.array("f")
                emb_arr.frombytes(emb_blob)
                cos_score = max(0.0, _cosine_similarity(q_emb, emb_arr.tolist()))
                vec_items.append((int(chunk_id), content, cos_score, source, title))

        vec_items.sort(key=lambda x: x[2], reverse=True)
        vec_ranks = {cid: idx for idx, (cid, _, _, _, _) in enumerate(vec_items, start=1)}

        q_low = q.lower()
        for cid, content, cos_score, source, title in vec_items:
            v_rank = vec_ranks.get(cid, 999)
            f_rank = fts_ranks.get(cid)
            # Hybrid RRF blend normalized into [0, 1] alongside cosine similarity & exact identifier match
            rrf_vec = 1.0 / (40.0 + v_rank)
            rrf_fts = (1.0 / (40.0 + f_rank)) if f_rank is not None else 0.0
            rrf_norm = (rrf_vec + rrf_fts) / (2.0 / 41.0)
            hay_low = (str(title or "") + " " + content).lower()
            exact_hits = sum(1 for tok in set(q_tokens) if len(tok) >= 3 and tok in hay_low)
            lex_ratio = (exact_hits / max(1, len(set(q_tokens)))) if q_tokens else 0.0
            exact_phrase_bonus = 0.08 if (len(q_low) >= 4 and q_low in hay_low) else 0.0
            blended = min(1.0, 0.55 * cos_score + 0.30 * rrf_norm + 0.15 * lex_ratio + exact_phrase_bonus)
            results.append({
                "chunk_id": cid,
                "content": content,
                "score": round(blended, 4),
                "semantic_score": round(cos_score, 4),
                "lexical_rank": f_rank,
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
                if getattr(self, "_has_fts5", False):
                    conn.execute("DELETE FROM chunks_fts WHERE CAST(doc_id AS INTEGER) = ?", (doc_id,))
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
