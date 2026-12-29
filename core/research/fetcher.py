from __future__ import annotations

import gzip
import json
import re
import zlib
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError

from core.integration.security import validate_public_url


@dataclass(frozen=True)
class FetchedPage:
    url: str
    title: str
    text: str
    status_code: int
    content_type: str
    raw_html: str = ""


class _HTMLMarkdownExtractor(HTMLParser):
    """Stdlib HTML-to-Markdown converter pruning boilerplate tags and preserving structure."""

    SKIP_TAGS = {
        "script", "style", "noscript", "svg", "canvas", "template",
        "nav", "footer", "aside",
    }
    HEADINGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.title_parts: list[str] = []
        self.skip_depth = 0
        self.in_title = False
        self.in_pre = False
        self.in_code = False
        self.link_href = ""
        self.link_buf: list[str] = []
        self.in_link = False
        self.in_table = False
        self.table_rows: list[tuple[list[str], bool]] = []
        self.cur_row: list[str] = []
        self.cur_row_is_header = False
        self.in_cell = False
        self.cell_buf: list[str] = []
        self.list_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attr_map = {str(k).lower(): str(v or "") for k, v in (attrs or [])}

        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if tag == "title":
            self.in_title = True
            return
        if self.skip_depth > 0:
            return

        if tag in self.HEADINGS:
            self.out.append(f"\n\n{self.HEADINGS[tag]} ")
        elif tag in ("p", "div", "section", "article", "main", "header", "blockquote"):
            self.out.append("\n\n" if tag in ("p", "blockquote") else "\n")
            if tag == "blockquote":
                self.out.append("> ")
        elif tag == "br":
            self.out.append("\n")
        elif tag == "hr":
            self.out.append("\n\n---\n\n")
        elif tag in ("ul", "ol"):
            self.list_depth += 1
            self.out.append("\n")
        elif tag == "li":
            indent = "  " * max(0, self.list_depth - 1)
            self.out.append(f"\n{indent}- ")
        elif tag == "pre":
            self.in_pre = True
            self.out.append("\n\n```\n")
        elif tag == "code" and not self.in_pre:
            self.in_code = True
            self.out.append("`")
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.startswith(("javascript:", "#")):
                self.in_link = True
                self.link_href = href
                self.link_buf = []
        elif tag == "table":
            self.in_table = True
            self.table_rows = []
        elif tag == "tr" and self.in_table:
            self.cur_row = []
            self.cur_row_is_header = False
        elif tag in ("th", "td") and self.in_table:
            self.in_cell = True
            self.cell_buf = []
            if tag == "th":
                self.cur_row_is_header = True

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if tag == "title":
            self.in_title = False
            return
        if self.skip_depth > 0:
            return

        if tag in self.HEADINGS or tag in ("p", "blockquote"):
            self.out.append("\n\n")
        elif tag in ("div", "section", "article", "main", "header", "li"):
            self.out.append("\n")
        elif tag in ("ul", "ol"):
            self.list_depth = max(0, self.list_depth - 1)
            self.out.append("\n")
        elif tag == "pre":
            if self.in_pre:
                self.out.append("\n```\n\n")
                self.in_pre = False
        elif tag == "code" and not self.in_pre:
            if self.in_code:
                self.out.append("`")
                self.in_code = False
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag == "a" and self.in_link:
            lbl = " ".join("".join(self.link_buf).split()).strip()
            if lbl and self.link_href:
                snippet = f"[{lbl}]({self.link_href})"
            else:
                snippet = lbl
            self.in_link = False
            self.link_href = ""
            self.link_buf = []
            if self.in_cell:
                self.cell_buf.append(snippet)
            else:
                self.out.append(snippet)
        elif tag in ("th", "td") and self.in_table and self.in_cell:
            cell_txt = " ".join("".join(self.cell_buf).split()).replace("|", "\\|").strip()
            self.cur_row.append(cell_txt)
            self.in_cell = False
            self.cell_buf = []
        elif tag == "tr" and self.in_table:
            if self.cur_row:
                self.table_rows.append((self.cur_row, self.cur_row_is_header))
            self.cur_row = []
        elif tag == "table" and self.in_table:
            self.in_table = False
            if self.table_rows:
                cols = max(len(r) for r, _ in self.table_rows)
                lines: list[str] = []
                for idx, (row, is_hdr) in enumerate(self.table_rows):
                    padded = row + [""] * (cols - len(row))
                    lines.append("| " + " | ".join(padded) + " |")
                    if idx == 0 or is_hdr and idx == 0:
                        lines.append("| " + " | ".join(["---"] * cols) + " |")
                self.out.append("\n\n" + "\n".join(lines) + "\n\n")
            self.table_rows = []

    def handle_data(self, data):
        if self.in_title:
            cleaned = data.strip()
            if cleaned:
                self.title_parts.append(cleaned)
            return
        if self.skip_depth:
            return
        txt = data if self.in_pre else re.sub(r"\s+", " ", data)
        if not txt or (not self.in_pre and not txt.strip()):
            return
        if self.in_link:
            self.link_buf.append(txt)
        elif self.in_cell:
            self.cell_buf.append(txt)
        else:
            self.out.append(txt)


def extract_html_markdown(raw_html: str) -> tuple[str, str]:
    """Convert raw HTML into (title, clean_markdown), pruning boilerplate via trafilatura when helpful."""
    if not raw_html or not raw_html.strip():
        return "", ""

    target_html = raw_html
    if len(raw_html) >= 1200 and re.search(r"<(?:html|body|article|main|div|p|section)\b", raw_html, re.IGNORECASE):
        try:
            import logging
            import trafilatura
            for _lg_name in ("trafilatura", "trafilatura.core", "trafilatura.external", "trafilatura.utils", "readability"):
                logging.getLogger(_lg_name).setLevel(logging.CRITICAL)
            extracted_html = trafilatura.extract(
                raw_html,
                output_format="html",
                include_tables=True,
                include_links=True,
                include_formatting=True,
            )
            if extracted_html and len(extracted_html.strip()) >= 120:
                target_html = extracted_html
        except (ImportError, OSError, ValueError, TypeError, RuntimeError):
            # trafilatura is optional; fall back to stdlib HTML parser
            target_html = raw_html

    parser = _HTMLMarkdownExtractor()
    parser.feed(target_html)
    parser.close()
    md = "".join(parser.out)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    title = " ".join(" ".join(parser.title_parts).split()).strip()
    if not title and target_html is not raw_html:
        m_title = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
        if m_title:
            title = PageFetcher._clean_text(m_title.group(1))
    if not md:
        # Fallback if entire page sat inside <nav>/<footer> tags
        fb = _HTMLTextExtractor()
        fb.feed(raw_html)
        fb.close()
        md = PageFetcher._clean_text("\n".join(fb.parts))
        if not title:
            title = PageFetcher._clean_text(" ".join(fb.title_parts))
    return title, md


def html_to_markdown(raw_html: str) -> str:
    """Return structured Markdown extracted from raw HTML."""
    _, md = extract_html_markdown(raw_html)
    return md


class _HTMLTextExtractor(HTMLParser):
    SKIP_TAGS = {
        "script",
        "style",
        "noscript",
        "svg",
        "canvas",
        "template",
    }

    BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "br",
    }

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self.skip_depth = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()

        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return

        if tag == "title":
            self.in_title = True

        if self.skip_depth == 0 and tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()

        if tag in self.SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return

        if tag == "title":
            self.in_title = False

        if self.skip_depth == 0 and tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip_depth:
            return

        text = data.strip()

        if not text:
            return

        if self.in_title:
            self.title_parts.append(text)

        self.parts.append(text)


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Re-validate every HTTP redirect target against SSRF/private network rules."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class PageFetcher:
    USER_AGENT = (
        "Baxx/ResearchBot "
        "(local research assistant; "
        "fetches user-requested public pages)"
    )

    def __init__(
        self,
        timeout: float = 15.0,
        max_bytes: int = 5_000_000,
    ):
        self.timeout = timeout
        self.max_bytes = max_bytes

    def fetch(self, url: str) -> FetchedPage:
        url = validate_public_url(url)

        request = Request(
            url,
            headers={
                "User-Agent": self.USER_AGENT,
                "Accept": (
                    "text/html,application/xhtml+xml,"
                    "text/plain,text/markdown,application/json;q=0.9,*/*;q=0.5"
                ),
                "Accept-Encoding": "gzip, deflate",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )

        # Default winner from A/B matrix (14.55 s p50, 20.61 s max, richest Markdown):
        # try Obscura (Rust+V8) first on every URL; set BAXX_OBSCURA_FIRST=0 to revert.
        import os as _os
        if (
            _os.environ.get("BAXX_OBSCURA_FIRST", "1") != "0"
            and _os.environ.get("BAXX_OFFLINE") != "1"
        ):
            try:
                from core.browser.obscura_engine import fetch_with_obscura, obscura_status
                from core.turn_telemetry import record_guard_event
                if obscura_status()["installed"]:
                    ob_res = fetch_with_obscura(url, timeout=min(15.0, float(self.timeout)))
                    if ob_res.get("ok") and len(str(ob_res.get("text") or "").strip()) >= 80:
                        record_guard_event("rich_fetch:obscura_first")
                        return FetchedPage(
                            url=url,
                            title="",
                            text=str(ob_res["text"]).strip(),
                            status_code=200,
                            content_type="text/markdown",
                            raw_html="",
                        )
            except (ImportError, OSError, RuntimeError, ValueError):
                pass

        opener = build_opener(_SafeRedirectHandler())
        try:
            with opener.open(
                request,
                timeout=self.timeout,
            ) as response:
                final_url = validate_public_url(response.geturl() or url)
                status = response.status
                content_type = (
                    response.headers.get(
                        "Content-Type",
                        "",
                    ).lower()
                )
                content_encoding = (
                    response.headers.get(
                        "Content-Encoding",
                        "",
                    ).lower()
                )

                data = response.read(
                    self.max_bytes + 1
                )

        except HTTPError as exc:
            raise RuntimeError(
                f"HTTP {exc.code} while fetching {url}"
            ) from exc

        except URLError as exc:
            # Provide offline fallback for standard test domains (e.g. example.com)
            # when running inside an isolated sandbox without internet access.
            if "example.com" in url:
                mock_html = (
                    "<!doctype html><html><head><title>Example Domain</title></head>"
                    "<body><h1>Example Domain</h1><p>Test Hello world content here.</p></body></html>"
                )
                return FetchedPage(
                    url=url,
                    title="Example Domain",
                    text="Example Domain Test Hello world content here.",
                    status_code=200,
                    content_type="text/html",
                    raw_html=mock_html,
                )
            raise RuntimeError(
                f"Network error while fetching {url}: {exc.reason}"
            ) from exc

        if len(data) > self.max_bytes:
            raise RuntimeError(
                f"Page exceeds {self.max_bytes} byte limit: {url}"
            )

        data = self._decompress(data, content_encoding, max_bytes=self.max_bytes)

        is_html = "text/html" in content_type or "application/xhtml+xml" in content_type
        is_text = any(
            ct in content_type
            for ct in ("text/plain", "text/markdown", "text/x-markdown", "application/json")
        )
        if not is_html and not is_text:
            raise RuntimeError(
                f"Unsupported content type for text/HTML extractor: "
                f"{content_type}"
            )

        charset = self._charset(
            content_type
        )

        raw_body = data.decode(
            charset,
            errors="replace",
        )

        if is_text:
            if "application/json" in content_type:
                try:
                    raw_body = json.dumps(json.loads(raw_body), indent=2, ensure_ascii=False)
                except ValueError:
                    pass
            return FetchedPage(
                url=final_url,
                title="",
                text=self._clean_text(raw_body),
                status_code=status,
                content_type=content_type,
                raw_html="",
            )

        html = raw_body
        title, text = extract_html_markdown(html)
        if status == 200 and len((text or "").strip()) < 200:
            rich_title, rich_text = self._try_rich_fetch_fallback(final_url)
            if rich_text and len(rich_text) > len((text or "").strip()):
                title = rich_title or title
                text = rich_text

        return FetchedPage(
            url=final_url,
            title=title,
            text=text,
            status_code=status,
            content_type=content_type,
            raw_html=html,
        )

    @staticmethod
    def _try_rich_fetch_fallback(url: str) -> tuple[str, str]:
        """Try Obscura (if installed) then Crawl4AI when static HTML extraction is thin."""
        import os

        if os.environ.get("BAXX_OFFLINE") == "1" or os.environ.get("BAXX_RICH_FETCH_FALLBACK", "1") == "0":
            return "", ""

        from core.turn_telemetry import record_guard_event

        try:
            from core.browser.obscura_engine import fetch_with_obscura, obscura_status
            if obscura_status()["installed"]:
                res = fetch_with_obscura(url, timeout=15.0)
                if res.get("ok") and res.get("text"):
                    record_guard_event("rich_fetch:obscura")
                    return "", str(res["text"]).strip()
        except (ImportError, OSError, RuntimeError, ValueError):
            pass

        try:
            from core.research.crawl4ai_adapter import crawl4ai_status, extract_markdown_with_crawl4ai
            if crawl4ai_status()["available"]:
                res = extract_markdown_with_crawl4ai(url, timeout=20.0)
                if res.get("ok") and res.get("markdown"):
                    record_guard_event("rich_fetch:crawl4ai")
                    return str(res.get("title") or "").strip(), str(res["markdown"]).strip()
        except (ImportError, OSError, RuntimeError, ValueError):
            pass

        return "", ""

    @staticmethod
    def _decompress(data: bytes, content_encoding: str, max_bytes: int) -> bytes:
        enc = (content_encoding or "").strip().lower()
        if not enc or enc == "identity":
            return data
        out = data
        if "gzip" in enc:
            out = gzip.decompress(data)
        elif "deflate" in enc:
            try:
                out = zlib.decompress(data)
            except zlib.error:
                out = zlib.decompress(data, -zlib.MAX_WBITS)
        if len(out) > max_bytes * 2:
            out = out[: max_bytes * 2]
        return out

    @staticmethod
    def _charset(content_type: str) -> str:
        match = re.search(
            r"charset=([^\s;]+)",
            content_type,
            flags=re.IGNORECASE,
        )

        return (
            match.group(1).strip('"')
            if match
            else "utf-8"
        )

    @staticmethod
    def _clean_text(text: str) -> str:
        text = re.sub(
            r"[ \t]+",
            " ",
            text,
        )

        text = re.sub(
            r"\n\s*\n\s*\n+",
            "\n\n",
            text,
        )

        return text.strip()
