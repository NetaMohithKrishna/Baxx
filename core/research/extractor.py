from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import html


@dataclass(frozen=True)
class ExtractedContent:
    title: str
    text: str
    source_selector: str
    word_count: int


class ContentExtractor:
    """
    Extract readable document content from fetched HTML.

    This is deliberately separate from PageFetcher:
    PageFetcher = network
    ContentExtractor = document structure
    """

    REMOVE_XPATH = (
        "//script",
        "//style",
        "//noscript",
        "//svg",
        "//canvas",
        "//template",
        "//nav",
        "//footer",
        "//header",
        "//aside",
        "//form",
    )

    CANDIDATE_XPATHS = (
        ("article", "//article"),
        ("markdown-body", '//*[contains(concat(" ", normalize-space(@class), " "), " markdown-body ")]'),
        ("main", "//main"),
        ("role-main", '//*[@role="main"]'),
        ("post-content", '//*[contains(@class, "post-content")]'),
        ("article-content", '//*[contains(@class, "article-content")]'),
        ("content", '//*[contains(@class, "content")]'),
    )

    def extract(
        self,
        raw_html: str,
        fallback_title: str = "",
        max_chars: int = 60_000,
    ) -> ExtractedContent:

        if not raw_html.strip():
            return ExtractedContent(
                title=fallback_title,
                text="",
                source_selector="empty",
                word_count=0,
            )

        document = html.fromstring(raw_html)

        for xpath in self.REMOVE_XPATH:
            for node in document.xpath(xpath):
                parent = node.getparent()

                if parent is not None:
                    parent.remove(node)

        title = self._extract_title(
            document,
            fallback_title,
        )

        candidate = None
        selector_name = "document"

        for name, xpath in self.CANDIDATE_XPATHS:
            matches = document.xpath(xpath)

            if not matches:
                continue

            best = max(
                matches,
                key=lambda node: len(
                    " ".join(node.itertext())
                ),
            )

            text = self._clean(
                " ".join(best.itertext())
            )

            if len(text) > 200:
                candidate = text
                selector_name = name
                break

        if candidate is None:
            candidate = self._clean(
                " ".join(document.itertext())
            )
            selector_name = "document"

        if len(candidate) > max_chars:
            candidate = candidate[:max_chars]

            # Avoid returning half a word/URL where possible.
            candidate = candidate.rsplit(
                " ",
                1,
            )[0]

        return ExtractedContent(
            title=title,
            text=candidate,
            source_selector=selector_name,
            word_count=len(
                candidate.split()
            ),
        )

    @staticmethod
    def _extract_title(
        document,
        fallback: str,
    ) -> str:

        headings = document.xpath(
            "//h1"
        )

        if headings:
            text = ContentExtractor._clean(
                " ".join(
                    headings[0].itertext()
                )
            )

            if text:
                return text

        titles = document.xpath(
            "//title"
        )

        if titles:
            text = ContentExtractor._clean(
                " ".join(
                    titles[0].itertext()
                )
            )

            if text:
                return text

        return fallback.strip()

    @staticmethod
    def _clean(text: str) -> str:
        text = text.replace("\xa0", " ")

        text = re.sub(
            r"[ \t\r\f\v]+",
            " ",
            text,
        )

        text = re.sub(
            r"\n\s*\n+",
            "\n\n",
            text,
        )

        return text.strip()
