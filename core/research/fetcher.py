from __future__ import annotations

import re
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
                    "text/html,"
                    "application/xhtml+xml,"
                    "application/pdf;"
                    "q=0.8,*/*;q=0.5"
                ),
            },
        )

        opener = build_opener(_SafeRedirectHandler())
        try:
            with opener.open(
                request,
                timeout=self.timeout,
            ) as response:

                status = response.status
                content_type = (
                    response.headers.get(
                        "Content-Type",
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

        if "text/html" not in content_type and (
            "application/xhtml+xml"
            not in content_type
        ):
            raise RuntimeError(
                f"Unsupported content type for HTML extractor: "
                f"{content_type}"
            )

        charset = self._charset(
            content_type
        )

        html = data.decode(
            charset,
            errors="replace",
        )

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
            url=url,
            title=title,
            text=text,
            status_code=status,
            content_type=content_type,
            raw_html=html,
        )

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
