"""Document text extraction and scoping helpers for LocalRAG."""

from __future__ import annotations

import io
import logging
import math
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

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
        joined = ""
        import os
        if os.environ.get("BAXX_PDF_ENGINE", "").strip().lower() == "docling":
            try:
                from tools.rag_docling import extract_pdf_with_docling
                dl_md = extract_pdf_with_docling(raw_bytes, filename=filename)
                if dl_md:
                    return dl_md
            except Exception as exc:
                logger.debug("Docling extraction skipped, falling back to pymupdf4llm: %s", exc)
        try:
            # Cap CPU threads so RapidOCR/ONNX Runtime never starves the desktop UI/mouse.
            os.environ.setdefault("OMP_NUM_THREADS", "4")
            os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")
            os.environ.setdefault("ORT_INTRA_OP_NUM_THREADS", "4")
            os.environ.setdefault("ORT_INTER_OP_NUM_THREADS", "1")
            import pymupdf  # type: ignore
            import pymupdf4llm  # type: ignore

            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
            try:
                md_text = pymupdf4llm.to_markdown(doc)
            finally:
                doc.close()
            if isinstance(md_text, str) and len(md_text.strip()) >= 40:
                return md_text.strip()
            joined = (md_text or "").strip() if isinstance(md_text, str) else ""
        except ImportError:
            pass
        except Exception as exc:
            logger.debug("pymupdf4llm extraction skipped, falling back to pypdf: %s", exc)
        if len(joined) < 40:
            try:
                import pypdf  # type: ignore
            except ImportError as exc:
                if joined:
                    return joined
                raise ValueError("PDF upload requires 'pymupdf4llm' or 'pypdf' in the active Python environment.") from exc
            try:
                reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
                pages = [(pg.extract_text() or "").strip() for pg in reader.pages]
                pypdf_joined = "\n\n".join(p for p in pages if p)
                if len(pypdf_joined.strip()) > len(joined):
                    joined = pypdf_joined
            except Exception as exc:
                if not joined:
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

