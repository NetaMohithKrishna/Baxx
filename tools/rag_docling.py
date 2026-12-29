"""Optional Docling academic/math-formula PDF extractor for Baxx RAG.

Opt-in via `BAXX_PDF_ENGINE=docling` (keeps `pymupdf4llm` as the fast default).
Caps CPU threads so layout/formula models never starve the desktop UI/mouse.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


def docling_available() -> bool:
    """Return True if `docling` is importable in the active environment."""
    try:
        import docling  # type: ignore # noqa: F401
        return True
    except ImportError:
        return False


def extract_pdf_with_docling(
    raw_bytes: bytes,
    *,
    filename: str = "document.pdf",
    do_formula_enrichment: bool = True,
) -> str:
    """Extract PDF bytes to Markdown with optional LaTeX math-formula enrichment."""
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")
    os.environ.setdefault("ORT_INTRA_OP_NUM_THREADS", "4")
    os.environ.setdefault("ORT_INTER_OP_NUM_THREADS", "1")

    from docling.datamodel.base_models import InputFormat  # type: ignore
    from docling.datamodel.pipeline_options import PdfPipelineOptions  # type: ignore
    from docling.document_converter import DocumentConverter, PdfFormatOption  # type: ignore

    opts = PdfPipelineOptions()
    opts.do_formula_enrichment = bool(do_formula_enrichment)
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
    )

    suffix = Path(filename or "document.pdf").suffix or ".pdf"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
        tf.write(raw_bytes)
        tmp_path = Path(tf.name)
    try:
        res = converter.convert(str(tmp_path))
        md = res.document.export_to_markdown() if res and getattr(res, "document", None) else ""
        return str(md or "").strip()
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass
