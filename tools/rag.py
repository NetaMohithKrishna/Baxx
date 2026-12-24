"""Local SQLite-backed Vector & Hybrid RAG Engine for Baxx.

Stores documents and chunk embeddings locally in SQLite (data/rag/baxx_rag.db).
Each account has its own database file, and documents can also be strictly
scoped per `chat_id` within an account so chats never leak documents to each other.
Embeddings are computed with all-MiniLM-L6-v2 (cached locally).
Zero external network calls; 100% private.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import array
import io
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path


from core.config import BASE_DIR

DEFAULT_DB_PATH = str(BASE_DIR / "data" / "rag" / "baxx_rag.db")
_RAG_MODEL_LOCK = threading.Lock()
_SHARED_RAG_MODEL = None


def _scoped_source(source: str, chat_id: str | None) -> str:
    """Build a collision-free storage key scoped to `chat_id` when provided."""
    clean_src = str(source or "").strip()
    cid = str(chat_id or "").strip()
    if not cid:
        return clean_src
    prefix = f"chat:{cid}::"
    if clean_src.startswith(prefix):
        return clean_src
    return f"{prefix}{clean_src}"


def _display_source(stored_source: str, chat_id: str = "") -> str:
    """Strip internal `chat:<id>::` prefix for user-facing display."""
    s = str(stored_source or "")
    cid = str(chat_id or "").strip()
    if cid:
        prefix = f"chat:{cid}::"
        if s.startswith(prefix):
            return s[len(prefix):]
    return s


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


def _extract_pptx_text(raw_bytes: bytes) -> str:
    """Pure-Python ZIP/XML text extractor for PowerPoint `.pptx` slides and speaker notes."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = zf.namelist()
            slide_files = sorted(
                (n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                key=lambda n: int(re.search(r"(\d+)", n).group(1)),  # type: ignore[union-attr]
            )
            notes_map: dict[int, str] = {}
            for nn in names:
                m = re.fullmatch(r"ppt/notesSlides/notesSlide(\d+)\.xml", nn)
                if not m:
                    continue
                n_root = ET.fromstring(zf.read(nn))
                n_runs = [el.text.strip() for el in n_root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
                if n_runs:
                    notes_map[int(m.group(1))] = " ".join(n_runs)
            sections: list[str] = []
            for sname in slide_files:
                snum = int(re.search(r"(\d+)", sname).group(1))  # type: ignore[union-attr]
                s_root = ET.fromstring(zf.read(sname))
                lines: list[str] = []
                for p_el in s_root.iter():
                    if p_el.tag.endswith("}p"):
                        runs = [t_el.text for t_el in p_el.iter() if t_el.tag.endswith("}t") and t_el.text]
                        line = "".join(runs).strip()
                        if line:
                            lines.append(line)
                if notes_map.get(snum):
                    lines.append(f"Notes: {notes_map[snum]}")
                if lines:
                    sections.append(f"## Slide {snum}\n" + "\n".join(lines))
            return "\n\n".join(sections)
    except Exception as exc:
        raise ValueError(f"Could not parse PPTX file: {exc}") from exc


def _extract_xlsx_text(raw_bytes: bytes, *, max_rows_per_sheet: int = 200) -> str:
    """Pure-Python ZIP/XML text extractor for Excel `.xlsx` workbooks."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = set(zf.namelist())
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.iter():
                    if si.tag.endswith("}si"):
                        parts = [t.text for t in si.iter() if t.tag.endswith("}t") and t.text]
                        shared.append("".join(parts))

            sheet_names: list[str] = []
            if "xl/workbook.xml" in names:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for sh in wb_root.iter():
                    if sh.tag.endswith("}sheet") and sh.attrib.get("name"):
                        sheet_names.append(sh.attrib["name"])

            sheet_files = sorted(
                (n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                key=lambda n: int(re.search(r"(\d+)", n).group(1)),  # type: ignore[union-attr]
            )
            sections: list[str] = []
            for idx, sfile in enumerate(sheet_files):
                label = sheet_names[idx] if idx < len(sheet_names) else f"Sheet {idx + 1}"
                s_root = ET.fromstring(zf.read(sfile))
                rows_out: list[str] = []
                for row_el in s_root.iter():
                    if not row_el.tag.endswith("}row"):
                        continue
                    vals: list[str] = []
                    for c_el in row_el:
                        if not c_el.tag.endswith("}c"):
                            continue
                        ctype = c_el.attrib.get("t", "")
                        if ctype == "inlineStr":
                            txt = "".join(t.text for t in c_el.iter() if t.tag.endswith("}t") and t.text)
                        else:
                            v_el = next((ch for ch in c_el if ch.tag.endswith("}v")), None)
                            raw_v = v_el.text if (v_el is not None and v_el.text is not None) else ""
                            if ctype == "s" and raw_v.isdigit():
                                sidx = int(raw_v)
                                txt = shared[sidx] if 0 <= sidx < len(shared) else raw_v
                            elif ctype == "b":
                                txt = "TRUE" if raw_v == "1" else "FALSE"
                            else:
                                txt = raw_v
                        vals.append(txt.strip())
                    if any(vals):
                        rows_out.append(" | ".join(vals))
                    if len(rows_out) >= max_rows_per_sheet:
                        break
                if rows_out:
                    sections.append(f"## Sheet: {label}\n" + "\n".join(rows_out))
            return "\n\n".join(sections)
    except Exception as exc:
        raise ValueError(f"Could not parse XLSX file: {exc}") from exc


def extract_text_from_upload(filename: str, raw_bytes: bytes) -> str:
    """Extract readable text from TXT, MD, code, CSV, HTML, DOCX, PPTX, XLSX, PDF (with OCR fallback), or image bytes."""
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
    if ext == ".pptx":
        return _extract_pptx_text(raw_bytes)
    if ext == ".xlsx":
        return _extract_xlsx_text(raw_bytes)
    if ext == ".pdf":
        try:
            import pypdf  # type: ignore
        except ImportError as exc:
            raise ValueError("PDF upload requires 'pypdf' in the active Python environment.") from exc
        try:
            reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
            pages = [(pg.extract_text() or "").strip() for pg in reader.pages]
            joined = "\n\n".join(p for p in pages if p)
        except Exception as exc:
            raise ValueError(f"Could not parse PDF file: {exc}") from exc
        # Automatic local OCR fallback for scanned PDFs with little/no embedded text
        if len(joined.strip()) < 40:
            try:
                from core.media.vision import detect_ocr_backend, ocr_image_file, render_pdf_pages_to_png
                if detect_ocr_backend():
                    tmp_dir, page_imgs = render_pdf_pages_to_png(raw_bytes, max_pages=8, dpi=150)
                    if tmp_dir is not None:
                        try:
                            ocr_pages: list[str] = []
                            for p_idx, p_img in enumerate(page_imgs, start=1):
                                txt = ocr_image_file(p_img)
                                if txt:
                                    ocr_pages.append(f"## Page {p_idx} (OCR)\n{txt}")
                            if ocr_pages:
                                return "\n\n".join(ocr_pages)
                        finally:
                            tmp_dir.cleanup()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in tools/rag.py: %s", exc)
        return joined
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".gif"):
        try:
            from core.media.vision import ocr_image_file
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = Path(tf.name)
            try:
                return ocr_image_file(tmp_path)
            finally:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return ""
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

                env_rag_dev = os.environ.get("BAXX_RAG_DEVICE", "").strip().lower()
                if env_rag_dev in ("cuda", "cpu"):
                    device = env_rag_dev
                else:
                    try:
                        import torch
                        from core.compute.resource_mode import get_resource_profile
                        device = get_resource_profile(has_gpu=bool(torch.cuda.is_available())).get("rag_device", "cpu")
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                        device = "cpu"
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
                    created_at REAL,
                    chat_id TEXT NOT NULL DEFAULT ''
                );
            """)
            # Migrate existing DBs that predate per-chat isolation.
            cols = {row[1] for row in conn.execute("PRAGMA table_info(documents)").fetchall()}
            if "chat_id" not in cols:
                conn.execute("ALTER TABLE documents ADD COLUMN chat_id TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_chat_id ON documents(chat_id)")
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

    def index_text(
        self,
        text: str,
        source: str,
        title: str = "",
        *,
        chat_id: str | None = None,
    ) -> int:
        """Index a text body under a source identifier (strictly scoped to `chat_id` when given)."""
        clean_text = text.strip()
        if not clean_text:
            return 0
        chunks = self._chunk_text(clean_text)
        if not chunks:
            return 0

        cid = str(chat_id or "").strip()
        stored_source = _scoped_source(source, cid)
        doc_title = (title or source).strip()
        embeddings = self._embed(chunks)

        with sqlite3.connect(self.db_path) as conn:
            # Delete old doc + FTS entries if re-indexing within the same scope
            old_ids = [
                r[0]
                for r in conn.execute("SELECT id FROM documents WHERE source = ?", (stored_source,)).fetchall()
            ]
            if old_ids and getattr(self, "_has_fts5", False):
                for oid in old_ids:
                    conn.execute("DELETE FROM chunks_fts WHERE CAST(doc_id AS INTEGER) = ?", (oid,))
            conn.execute("DELETE FROM documents WHERE source = ?", (stored_source,))
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO documents (source, title, char_count, created_at, chat_id) VALUES (?, ?, ?, ?, ?)",
                (stored_source, doc_title, len(clean_text), time.time(), cid),
            )
            doc_id = cursor.lastrowid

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
        *,
        chat_id: str | None = None,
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
        return self.index_text(text, source=str(p), title=p.name, chat_id=chat_id)

    def index_directory(
        self,
        dir_path: str | Path,
        extensions: tuple = (".md", ".txt"),
        allowed_roots: list[Path] | None = None,
        *,
        chat_id: str | None = None,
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
                    c = self.index_file(f, allowed_roots=allowed_roots, chat_id=chat_id)
                except PermissionError:
                    continue
                if c > 0:
                    indexed += 1
                    total_chunks += c
        return {"indexed_files": indexed, "total_chunks": total_chunks}

    def query(
        self,
        query_text: str,
        top_k: int = 3,
        source_prefix: str | None = None,
        *,
        chat_id: str | None = None,
        titles: list[str] | None = None,
    ) -> list[dict]:
        """Perform hybrid (SQLite FTS5 BM25 + semantic MiniLM vector RRF) retrieval over indexed chunks.

        When `chat_id` is passed (even `""`), retrieval is strictly scoped to documents matching that `chat_id`.
        When `chat_id` is `None`, searches across all documents in this account DB.
        """
        q = query_text.strip()
        if not q:
            return []

        q_emb = self._embed([q])[0]
        q_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.-]{2,}", q)]

        where_parts: list[str] = []
        where_params: list[object] = []
        if source_prefix:
            where_parts.append("d.source LIKE ?")
            where_params.append(f"{source_prefix}%")
        if chat_id is not None:
            where_parts.append("d.chat_id = ?")
            where_params.append(str(chat_id).strip())
        if titles:
            t_list = [str(t).strip() for t in titles if str(t).strip()]
            if t_list:
                placeholders = ",".join("?" for _ in t_list)
                where_parts.append(f"d.title IN ({placeholders})")
                where_params.extend(t_list)
        where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

        results: list[dict] = []
        fts_ranks: dict[int, int] = {}
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            if getattr(self, "_has_fts5", False) and q_tokens:
                fts_terms = [f'"{tok.replace(chr(34), "")}"' for tok in dict.fromkeys(q_tokens[:10])]
                fts_query = " OR ".join(fts_terms)
                try:
                    fts_where = ["chunks_fts MATCH ?"]
                    fts_params: list[object] = [fts_query]
                    if source_prefix:
                        fts_where.append("d.source LIKE ?")
                        fts_params.append(f"{source_prefix}%")
                    if chat_id is not None:
                        fts_where.append("d.chat_id = ?")
                        fts_params.append(str(chat_id).strip())
                    if titles:
                        t_list = [str(t).strip() for t in titles if str(t).strip()]
                        if t_list:
                            placeholders = ",".join("?" for _ in t_list)
                            fts_where.append(f"d.title IN ({placeholders})")
                            fts_params.extend(t_list)
                    fts_params.append(max(20, top_k * 5))
                    fts_rows = cursor.execute(
                        f"""
                        SELECT CAST(f.chunk_id AS INTEGER)
                        FROM chunks_fts f
                        JOIN documents d ON CAST(f.doc_id AS INTEGER) = d.id
                        WHERE {' AND '.join(fts_where)}
                        ORDER BY bm25(chunks_fts)
                        LIMIT ?
                        """,
                        tuple(fts_params),
                    ).fetchall()
                    for r_idx, (cid,) in enumerate(fts_rows, start=1):
                        fts_ranks[int(cid)] = r_idx
                except sqlite3.OperationalError:
                    fts_ranks = {}

            cursor.execute(
                f"""
                SELECT c.id, c.content, c.embedding, d.source, d.title, d.chat_id
                FROM chunks c
                JOIN documents d ON c.doc_id = d.id
                {where_sql}
                """,
                tuple(where_params),
            )
            rows = cursor.fetchall()

            vec_items: list[tuple[int, str, float, str, str, str]] = []
            for chunk_id, content, emb_blob, source, title, row_chat_id in rows:
                if not emb_blob:
                    continue
                emb_arr = array.array("f")
                emb_arr.frombytes(emb_blob)
                cos_score = max(0.0, _cosine_similarity(q_emb, emb_arr.tolist()))
                vec_items.append((int(chunk_id), content, cos_score, source, title, str(row_chat_id or "")))

        vec_items.sort(key=lambda x: x[2], reverse=True)
        vec_ranks = {cid: idx for idx, (cid, _, _, _, _, _) in enumerate(vec_items, start=1)}

        q_low = q.lower()
        for cid, content, cos_score, source, title, row_chat_id in vec_items:
            v_rank = vec_ranks.get(cid, 999)
            f_rank = fts_ranks.get(cid)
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
                "display_source": _display_source(source, row_chat_id),
                "chat_id": row_chat_id,
                "title": title,
            })

        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]

    def list_documents(
        self,
        source_prefix: str | None = None,
        *,
        chat_id: str | None = None,
    ) -> list[dict]:
        """List indexed documents (optionally filtered by source prefix and/or exact `chat_id`)."""
        where_parts: list[str] = []
        params: list[object] = []
        if source_prefix:
            where_parts.append("d.source LIKE ?")
            params.append(f"{source_prefix}%")
        if chat_id is not None:
            where_parts.append("d.chat_id = ?")
            params.append(str(chat_id).strip())
        where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                SELECT d.source, d.title, d.char_count, d.created_at, d.chat_id, COUNT(c.id) AS chunk_count
                FROM documents d
                LEFT JOIN chunks c ON c.doc_id = d.id
                {where_sql}
                GROUP BY d.id
                ORDER BY d.created_at DESC
                """,
                tuple(params),
            )
            rows = cursor.fetchall()
        return [
            {
                "source": s,
                "display_source": _display_source(s, str(rcid or "")),
                "title": t,
                "char_count": c,
                "created_at": ts,
                "chat_id": str(rcid or ""),
                "chunks": cnt,
            }
            for s, t, c, ts, rcid, cnt in rows
        ]

    def delete_document(self, source: str, *, chat_id: str | None = None) -> bool:
        """Delete an indexed document and its chunks by source/title (optionally scoped to `chat_id`)."""
        clean = str(source or "").strip()
        if not clean:
            return False
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            if chat_id is not None:
                cid = str(chat_id).strip()
                scoped = _scoped_source(clean, cid)
                rows = conn.execute(
                    "SELECT id FROM documents WHERE (source = ? OR source = ? OR title = ?) AND chat_id = ?",
                    (clean, scoped, clean, cid),
                ).fetchall()
            else:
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

    def delete_chat_documents(self, chat_id: str) -> int:
        """Delete all documents belonging strictly to `chat_id`."""
        cid = str(chat_id or "").strip()
        if not cid:
            return 0
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            rows = conn.execute("SELECT id FROM documents WHERE chat_id = ?", (cid,)).fetchall()
            for (doc_id,) in rows:
                if getattr(self, "_has_fts5", False):
                    conn.execute("DELETE FROM chunks_fts WHERE CAST(doc_id AS INTEGER) = ?", (doc_id,))
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
                conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            conn.commit()
        return len(rows)

    def get_ordered_chunks(
        self,
        *,
        chat_id: str,
        limit_per_doc: int = 4,
        titles: list[str] | None = None,
    ) -> list[dict]:
        """Return ordered chunks (starting from chunk_index=0) strictly scoped to `chat_id` (and optional `titles`)."""
        cid = str(chat_id or "").strip()
        if not cid:
            return []
        t_list = [str(t).strip() for t in (titles or []) if str(t).strip()]
        with sqlite3.connect(self.db_path) as conn:
            if t_list:
                placeholders = ",".join("?" for _ in t_list)
                docs = conn.execute(
                    f"SELECT id, source, title, chat_id FROM documents WHERE chat_id = ? AND title IN ({placeholders}) ORDER BY created_at DESC",
                    (cid, *t_list),
                ).fetchall()
            else:
                docs = conn.execute(
                    "SELECT id, source, title, chat_id FROM documents WHERE chat_id = ? ORDER BY created_at DESC",
                    (cid,),
                ).fetchall()
            out: list[dict] = []
            for doc_id, src, title, rcid in docs:
                rows = conn.execute(
                    "SELECT id, chunk_index, content FROM chunks WHERE doc_id = ? ORDER BY chunk_index ASC LIMIT ?",
                    (doc_id, max(1, int(limit_per_doc))),
                ).fetchall()
                for chunk_id, chunk_index, content in rows:
                    out.append({
                        "chunk_id": int(chunk_id),
                        "chunk_index": int(chunk_index),
                        "content": str(content or ""),
                        "source": str(src or ""),
                        "display_source": _display_source(str(src or ""), str(rcid or "")),
                        "chat_id": str(rcid or ""),
                        "title": str(title or src or ""),
                    })
        return out

    def status(self, *, chat_id: str | None = None) -> dict[str, int]:
        """Return counts of indexed documents and chunks (optionally scoped to `chat_id`)."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            if chat_id is not None:
                cid = str(chat_id).strip()
                docs = cursor.execute("SELECT COUNT(*) FROM documents WHERE chat_id = ?", (cid,)).fetchone()[0]
                chunks = cursor.execute(
                    "SELECT COUNT(*) FROM chunks c JOIN documents d ON c.doc_id = d.id WHERE d.chat_id = ?",
                    (cid,),
                ).fetchone()[0]
            else:
                docs = cursor.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                chunks = cursor.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"documents": docs, "chunks": chunks}
