"""Curated directory of pre-vetted open-source Git tools for one-click inspection in Baxx."""

from __future__ import annotations

from typing import Any

CURATED_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "art",
        "name": "art",
        "title": "ASCII Art Studio",
        "category": "creative",
        "repo_url": "https://github.com/sepandhaghighi/art",
        "description": "Generate stylized ASCII banners, decorations, and text art completely offline.",
        "trust_tier": "offline_ro",
        "tags": ["ascii", "text", "banners", "creative", "offline"],
        "recommended_functions": ["text2art", "decor", "randart"],
    },
    {
        "id": "tabulate",
        "name": "tabulate",
        "title": "Pretty Table Formatter",
        "category": "data",
        "repo_url": "https://github.com/astanin/python-tabulate",
        "description": "Format lists and structured data into clean Markdown, grid, or plain tables.",
        "trust_tier": "offline_ro",
        "tags": ["tables", "csv", "markdown", "formatting", "data"],
        "recommended_functions": ["tabulate"],
    },
    {
        "id": "humanize",
        "name": "humanize",
        "title": "Human-Readable Numbers & Dates",
        "category": "data",
        "repo_url": "https://github.com/python-humanize/humanize",
        "description": "Convert raw file sizes, timestamps, durations, and numbers into readable English.",
        "trust_tier": "offline_ro",
        "tags": ["numbers", "dates", "sizes", "time", "formatting"],
        "recommended_functions": ["naturalsize", "naturaltime", "intword"],
    },
    {
        "id": "markdown",
        "name": "markdown",
        "title": "Markdown to HTML Converter",
        "category": "documents",
        "repo_url": "https://github.com/Python-Markdown/markdown",
        "description": "Convert Markdown documents cleanly into sanitized HTML snippets offline.",
        "trust_tier": "offline_ro",
        "tags": ["markdown", "html", "documents", "writing"],
        "recommended_functions": ["markdown"],
    },
    {
        "id": "qrcode",
        "name": "qrcode",
        "title": "QR Code Generator",
        "category": "creative",
        "repo_url": "https://github.com/lincolnloop/python-qrcode",
        "description": "Create ASCII or image QR codes from links and text without external APIs.",
        "trust_tier": "offline_ro",
        "tags": ["qr", "barcode", "links", "offline"],
        "recommended_functions": ["make"],
    },
    {
        "id": "pypdf",
        "name": "pypdf",
        "title": "PDF Reader & Splitter",
        "category": "documents",
        "repo_url": "https://github.com/py-pdf/pypdf",
        "description": "Read text, page counts, and metadata from PDF files safely in the sandbox.",
        "trust_tier": "workspace_rw",
        "tags": ["pdf", "documents", "study", "tutor", "reading"],
        "recommended_functions": ["PdfReader.extract_text"],
    },
    {
        "id": "markitdown",
        "name": "markitdown",
        "title": "Document to Markdown Converter",
        "category": "documents",
        "repo_url": "https://github.com/microsoft/markitdown",
        "description": "Convert Office files, PDFs, HTML, and text files into clean Markdown for notes or RAG.",
        "trust_tier": "workspace_rw",
        "tags": ["pdf", "docx", "xlsx", "markdown", "rag", "documents"],
        "recommended_functions": ["MarkItDown.convert"],
    },
    {
        "id": "rich",
        "name": "rich",
        "title": "Rich Text & Syntax Formatter",
        "category": "dev",
        "repo_url": "https://github.com/Textualize/rich",
        "description": "Format terminal trees, syntax blocks, and structured reports offline.",
        "trust_tier": "offline_ro",
        "tags": ["formatting", "syntax", "dev", "reports"],
        "recommended_functions": [],
    },
    {
        "id": "yt-dlp",
        "name": "yt-dlp",
        "title": "Media Metadata & Link Inspector",
        "category": "web",
        "repo_url": "https://github.com/yt-dlp/yt-dlp",
        "description": "Fetch video/audio metadata, titles, and captions from public media URLs.",
        "trust_tier": "network",
        "tags": ["video", "audio", "media", "web", "network"],
        "recommended_functions": [],
    },
)


def search_catalog(query: str = "", category: str = "") -> list[dict[str, Any]]:
    """Filter curated open-source tools by keyword and optional category."""
    q = (query or "").strip().lower()
    cat = (category or "").strip().lower()
    out: list[dict[str, Any]] = []
    for item in CURATED_CATALOG:
        if cat and cat != "all" and item["category"].lower() != cat:
            continue
        if q:
            hay = " ".join([
                item["name"],
                item["title"],
                item["description"],
                item["category"],
                " ".join(item.get("tags") or ()),
            ]).lower()
            if q not in hay:
                continue
        out.append(dict(item))
    return out


def get_catalog_entry(entry_id: str) -> dict[str, Any] | None:
    target = (entry_id or "").strip().lower()
    for item in CURATED_CATALOG:
        if item["id"].lower() == target or item["name"].lower() == target:
            return dict(item)
    return None
