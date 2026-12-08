"""Per-account Excel (.xlsx) and Document (.docx) attachment generation for large tables (>20 rows)."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from core.config import BASE_DIR

TABLE_ROW_INLINE_LIMIT = 20
DEFAULT_ATTACHMENTS_DIR = BASE_DIR / "data" / "attachments"

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")
_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean_xml(value: Any) -> str:
    txt = "" if value is None else str(value)
    return _XML_CTRL_RE.sub("", txt)


def _col_letter(idx_zero_based: int) -> str:
    n = idx_zero_based + 1
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars)) or "A"


def _flatten_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, dict):
        if "text" in val:
            return str(val["text"])
        return ", ".join(f"{k}: {_flatten_cell(v)}" for k, v in val.items())
    if isinstance(val, list):
        return ", ".join(_flatten_cell(v) for v in val)
    return str(val)


def write_xlsx(path: Path, sheet_title: str, headers: list[str], rows: list[list[Any]]) -> Path:
    """Write a valid OOXML .xlsx spreadsheet using Python stdlib only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_sheet = re.sub(r"[\\/*?:\[\]]+", " ", _clean_xml(sheet_title or "Data")).strip()[:31] or "Data"

    row_xml: list[str] = []
    all_rows = [list(headers)] + [list(r) for r in rows]
    for r_idx, row in enumerate(all_rows, start=1):
        cells: list[str] = []
        style = ' s="1"' if r_idx == 1 else ""
        for c_idx in range(len(headers)):
            raw = row[c_idx] if c_idx < len(row) else ""
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if r_idx > 1 and isinstance(raw, (int, float)) and not isinstance(raw, bool):
                cells.append(f'<c r="{ref}" t="n"><v>{raw}</v></c>')
            else:
                text = xml_escape(_clean_xml(_flatten_cell(raw)))
                cells.append(f'<c r="{ref}" t="inlineStr"{style}><is><t xml:space="preserve">{text}</t></is></c>')
        row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-packages.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{xml_escape(safe_sheet)}" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '</cellXfs>'
        '</styleSheet>'
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData>'
        '</worksheet>'
    )

    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/styles.xml", styles)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def write_docx(
    path: Path,
    title: str,
    headers: list[str],
    rows: list[list[Any]],
    *,
    notes: str = "",
) -> Path:
    """Write a valid OOXML .docx document with a formatted table using Python stdlib only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    heading = xml_escape(_clean_xml(title or "Baxx Data Export"))
    note_txt = xml_escape(_clean_xml(notes or f"{len(rows)} row(s), {len(headers)} column(s)."))

    tr_xml: list[str] = []
    for r_idx, row in enumerate([list(headers)] + [list(r) for r in rows]):
        is_hdr = r_idx == 0
        tcs: list[str] = []
        for c_idx in range(len(headers)):
            val = row[c_idx] if c_idx < len(row) else ""
            text = xml_escape(_clean_xml(_flatten_cell(val)))
            rpr = "<w:rPr><w:b/></w:rPr>" if is_hdr else ""
            tcs.append(
                "<w:tc><w:p><w:r>"
                f'{rpr}<w:t xml:space="preserve">{text}</w:t>'
                "</w:r></w:p></w:tc>"
            )
        tr_xml.append(f"<w:tr>{''.join(tcs)}</w:tr>")

    tbl_borders = (
        "<w:tblBorders>"
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CCCCCC"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CCCCCC"/>'
        "</w:tblBorders>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        f'<w:p><w:r><w:rPr><w:b/><w:sz val="28"/></w:rPr><w:t xml:space="preserve">{heading}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t xml:space="preserve">{note_txt}</w:t></w:r></w:p>'
        f"<w:tbl><w:tblPr>{tbl_borders}</w:tblPr>{''.join(tr_xml)}</w:tbl>"
        "<w:sectPr/>"
        "</w:body>"
        "</w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-packages.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )

    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def extract_tables_from_reply(reply_text: str) -> list[tuple[str, list[str], list[list[Any]]]]:
    """Extract structured tables from JSON MCP outputs or Markdown tables."""
    s = str(reply_text or "").strip()
    tables: list[tuple[str, list[str], list[list[Any]]]] = []

    if s.startswith("{") or s.startswith("["):
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            if isinstance(obj.get("columns"), list) and isinstance(obj.get("rows"), list):
                cols = [str(c) for c in obj["columns"]]
                rows = [
                    [r[i] if i < len(r) else "" for i in range(len(cols))]
                    if isinstance(r, list)
                    else [r.get(c, "") if isinstance(r, dict) else str(r) for c in cols]
                    for r in obj["rows"]
                ]
                if cols:
                    title = f"{obj.get('db_name') or 'query'}_results"
                    tables.append((title, cols, rows))
            if isinstance(obj.get("databases"), list) and obj["databases"]:
                rows = [
                    [d.get("name", ""), d.get("size_bytes", 0), d.get("tables", 0)]
                    for d in obj["databases"]
                    if isinstance(d, dict)
                ]
                if rows:
                    tables.append(("sqlite_databases", ["Database", "Size (bytes)", "Tables"], rows))
            if isinstance(obj.get("tables"), list) and obj["tables"]:
                tbls = obj["tables"]
                if isinstance(tbls[0], dict):
                    cols = list(tbls[0].keys())
                    rows = [[r.get(c, "") for c in cols] for r in tbls]
                else:
                    cols = ["Table"]
                    rows = [[t] for t in tbls]
                tables.append((f"{obj.get('db_name') or 'sqlite'}_tables", cols, rows))
            if isinstance(obj.get("symbols"), list) and obj["symbols"]:
                rows = []
                for sym in obj["symbols"]:
                    if not isinstance(sym, dict):
                        continue
                    span = f"L{sym.get('line', '')}–L{sym.get('end_line', '')}" if sym.get("end_line") else f"L{sym.get('line', '')}"
                    sig = f"{sym.get('name', '')}({', '.join(sym.get('args') or [])})"
                    rows.append([sym.get("kind", ""), sig, span, sym.get("doc", "")])
                    for m in sym.get("methods") or []:
                        if isinstance(m, dict):
                            msig = f"{sym.get('name', '')}.{m.get('name', '')}({', '.join(m.get('args') or [])})"
                            mline = f"L{m.get('line', '')}–L{m.get('end_line', '')}" if m.get("end_line") else f"L{m.get('line', '')}"
                            rows.append(["method", msig, mline, m.get("doc", "")])
                if rows:
                    fname = Path(str(obj.get("path") or "symbols")).name
                    tables.append((f"{fname}_symbols", ["Kind", "Symbol", "Line", "Doc"], rows))
            if not tables:
                for k, v in obj.items():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        cols = list(v[0].keys())
                        rows = [[r.get(c, "") if isinstance(r, dict) else "" for c in cols] for r in v]
                        tables.append((str(k), cols, rows))
            return tables
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            cols = list(obj[0].keys())
            rows = [[r.get(c, "") if isinstance(r, dict) else "" for c in cols] for r in obj]
            tables.append(("records", cols, rows))
            return tables

    lines = s.splitlines()
    i = 0
    tbl_idx = 0
    while i + 1 < len(lines):
        ln = lines[i].strip()
        nxt = lines[i + 1].strip()
        if ln.startswith("|") and re.match(r"^\|[\s:|-]+\|?$", nxt):
            headers = [c.strip() for c in ln.strip("|").split("|")]
            i += 2
            md_rows: list[list[Any]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                vals = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                md_rows.append([vals[c] if c < len(vals) else "" for c in range(len(headers))])
                i += 1
            if headers:
                tbl_idx += 1
                tables.append((f"table_{tbl_idx}", headers, md_rows))
            continue
        i += 1

    return tables


class AttachmentManager:
    """Manages per-account Excel (.xlsx) and Doc (.docx) file attachments."""

    def __init__(self, attachments_dir: str | Path | None = None) -> None:
        env_dir = os.environ.get("BAXX_ATTACHMENTS_DIR")
        self.attachments_dir = (
            Path(attachments_dir)
            if attachments_dir
            else (Path(env_dir) if env_dir else DEFAULT_ATTACHMENTS_DIR)
        )
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.attachments_dir.chmod(0o700)
        except OSError:
            pass

    def create_table_attachment(
        self,
        title: str,
        headers: list[str],
        rows: list[list[Any]],
        *,
        fmt: str = "xlsx",
        summary: str = "",
    ) -> dict[str, Any]:
        clean_fmt = (fmt or "xlsx").strip().lower()
        if clean_fmt not in ("xlsx", "docx"):
            raise ValueError(f"Unsupported attachment format: {fmt!r}")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", (title or "data").lower()).strip("_")[:36] or "data"
        fname = f"baxx_{slug}_{int(time.time() * 1000)}_{secrets.token_hex(2)}.{clean_fmt}"
        out_path = self.attachments_dir / fname
        if clean_fmt == "xlsx":
            write_xlsx(out_path, title or "Data", headers, rows)
        else:
            write_docx(out_path, title or "Data", headers, rows, notes=summary)
        return {
            "id": fname,
            "filename": fname,
            "format": clean_fmt,
            "title": title or "Data Export",
            "row_count": len(rows),
            "col_count": len(headers),
            "size_bytes": out_path.stat().st_size if out_path.exists() else 0,
            "url": f"/api/attachments/{fname}",
        }

    def maybe_export_from_reply(
        self,
        reply_text: str,
        *,
        user_prompt: str = "",
        threshold: int = TABLE_ROW_INLINE_LIMIT,
    ) -> list[dict[str, Any]]:
        """Auto-create an attachment whenever a reply contains a table with > `threshold` rows."""
        extracted = extract_tables_from_reply(reply_text)
        prompt_l = str(user_prompt or "").lower()
        prefer_doc = any(w in prompt_l for w in ("docx", "word doc", "as a doc", "export doc", "document"))
        fmt = "docx" if prefer_doc else "xlsx"
        out: list[dict[str, Any]] = []
        for title, headers, rows in extracted:
            if len(rows) > threshold and headers:
                out.append(self.create_table_attachment(title, headers, rows, fmt=fmt))
        return out

    def get_path(self, filename: str) -> Path | None:
        name = str(filename or "").strip()
        if not _SAFE_NAME_RE.match(name) or ".." in name:
            return None
        root = self.attachments_dir.resolve()
        candidate = (self.attachments_dir / name).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            return None
        return candidate

    def list_attachments(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.attachments_dir.exists():
            return []
        files = [
            p
            for p in self.attachments_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".xlsx", ".docx")
        ]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        out: list[dict[str, Any]] = []
        for p in files[:limit]:
            out.append({
                "id": p.name,
                "filename": p.name,
                "format": p.suffix.lstrip(".").lower(),
                "size_bytes": p.stat().st_size,
                "url": f"/api/attachments/{p.name}",
            })
        return out
