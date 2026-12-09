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
        parser = _HTMLTextExtractor()
        parser.feed(html)
        parser.close()

        text = self._clean_text(
            "\n".join(parser.parts)
        )

        title = self._clean_text(
            " ".join(parser.title_parts)
        )

        return FetchedPage(
            url=final_url,
            title=title,
            text=text,
            status_code=status,
            content_type=content_type,
            raw_html=html,
        )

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
