"""Local evidence extraction — replaces the :8091 HTTP retriever.

RetrievedEvidence dataclass is UNCHANGED (imported by 5 modules).
HybridResearchClient keeps the same public methods (health, retrieve,
retrieve_evidence) but fetches and extracts in-process using PageFetcher.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


DEFAULT_ENDPOINT = "http://127.0.0.1:8091/retrieve"  # kept for compat, unused


# ----------------------------------------------------------------
# RetrievedEvidence — UNCHANGED
# ----------------------------------------------------------------
@dataclass(frozen=True)
class RetrievedEvidence:
    rank: int
    score: float | None
    final_score: float | None
    retrieval_score: float | None
    authority_score: float | None

    source_index: int | None
    source_rank: int | None

    title: str
    url: str
    domain: str

    evidence_level: str

    header: str | None
    parent_headers: list[str]

    content: str


# ----------------------------------------------------------------
# Passage helpers
# ----------------------------------------------------------------
_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "into",
    "using", "use", "used", "are", "was", "were", "has", "have",
    "will", "can", "may", "not", "but", "its", "their", "they",
    "then", "than", "also", "more", "most", "such", "only",
    "when", "where", "which", "what", "how", "why", "about",
    "through", "between", "each", "these", "those", "your",
    "you", "our", "all", "any", "one", "two", "three",
}


def _terms(text: str) -> set[str]:
    words = re.findall(r"[A-Za-z0-9_./-]{3,}", str(text).lower())
    return {w for w in words if w not in _STOPWORDS and not w.isdigit()}


def _split_passages(text: str, target_chars: int = 600) -> list[str]:
    if not text:
        return []

    paragraphs = re.split(r"\n\s*\n", text)
    passages: list[str] = []

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        while len(para) > target_chars * 1.5:
            cut = para.rfind(" ", 0, target_chars)
            if cut < target_chars // 2:
                cut = target_chars
            passages.append(para[:cut].strip())
            para = para[cut:].strip()

        if para:
            passages.append(para)

    return [p for p in passages if len(p) >= 60]


# ----------------------------------------------------------------
# HybridResearchClient — local implementation
# ----------------------------------------------------------------
class HybridResearchClient:
    """Local evidence extractor.

    Same public API as the previous :8091 HTTP client:
      - health() -> dict
      - retrieve(query, sources, top_k) -> dict
      - retrieve_evidence(query, sources, top_k) -> list[RetrievedEvidence]

    The endpoint and timeout attributes are stored for compatibility
    but are not used for network I/O.
    """

    def __init__(
        self,
        endpoint: str = DEFAULT_ENDPOINT,
        timeout: float = 90.0,
        browser_manager=None,
    ):
        self.endpoint = endpoint  # stored for compat
        self.timeout = timeout    # stored for compat
        self.browser_manager = browser_manager
        self.last_captcha_block: dict | None = None
        self._fetcher = None

    def _get_fetcher(self):
        if self._fetcher is None:
            from .fetcher import PageFetcher
            self._fetcher = PageFetcher()
        return self._fetcher

    # ----------------------------------------------------------------
    # health()
    # ----------------------------------------------------------------
    def health(self):
        return {"ok": True, "mode": "local"}

    # ----------------------------------------------------------------
    # retrieve() — legacy dict form, kept for compatibility
    # ----------------------------------------------------------------
    def retrieve(
        self,
        query: str,
        sources: list[dict],
        top_k: int = 5,
    ):
        evidence = self.retrieve_evidence(query, sources, top_k)
        return {
            "documents": [
                {
                    "rank": e.rank,
                    "score": e.score,
                    "final_score": e.final_score,
                    "retrieval_score": e.retrieval_score,
                    "authority_score": e.authority_score,
                    "source_index": e.source_index,
                    "source_rank": e.source_rank,
                    "title": e.title,
                    "url": e.url,
                    "domain": e.domain,
                    "evidence_level": e.evidence_level,
                    "header": e.header,
                    "parent_headers": e.parent_headers,
                    "content": e.content,
                }
                for e in evidence
            ],
        }

    # ----------------------------------------------------------------
    # retrieve_evidence() — main method used by hybrid_pipeline
    # ----------------------------------------------------------------
    def retrieve_evidence(
        self,
        query: str,
        sources: list[dict],
        top_k: int = 5,
    ) -> list[RetrievedEvidence]:
        query_terms = _terms(query)
        if not query_terms:
            query_terms = {"research", "information"}

        fetcher = self._get_fetcher()
        candidates: list[RetrievedEvidence] = []
        self.last_captcha_block = None
        captcha_hits: list[dict[str, str]] = []

        def _is_direct_api_source(src: dict) -> bool:
            s_tag = str(src.get("source") or "").lower()
            u_low = str(src.get("url") or "").lower()
            snip = str(src.get("snippet") or "").strip()
            if len(snip) < 30:
                return False
            return s_tag.endswith("_api") or any(
                h in u_low for h in ("api.open-meteo.com", "export.arxiv.org", "finnhub.io/api")
            )

        valid_sources = [
            (idx, source)
            for idx, source in enumerate(sources)
            if source.get("url") and not _is_direct_api_source(source)
        ]
        direct_api_rows = [
            (idx, source, None)
            for idx, source in enumerate(sources)
            if _is_direct_api_source(source)
        ]

        def _fetch_one(pair: tuple[int, dict]):
            idx, source = pair
            url = source.get("url", "")
            try:
                return idx, source, fetcher.fetch(url)
            except Exception as exc:
                logger.debug("fetch failed for %s: %s", url, exc)
                return idx, source, None

        from core.trace_store import emit_trace_step
        emit_trace_step(
            "http_fetch",
            "core/research/hybrid_client.py:HybridResearchClient.retrieve_evidence",
            f"Fetching {len(valid_sources)} candidate source URL(s) via HTTP PageFetcher",
            why="Collecting full page text before passage extraction",
            details={"urls": [s.get("url", "") for _, s in valid_sources]},
        )

        fetched_rows: list[tuple[int, dict, object | None]] = []
        if len(valid_sources) > 1:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=min(4, len(valid_sources))) as pool:
                fetched_rows = list(pool.map(_fetch_one, valid_sources))
        elif valid_sources:
            fetched_rows = [_fetch_one(valid_sources[0])]

        # Browser fallback (serially via Playwright) when static HTTP failed or returned empty JS shell
        bm = getattr(self, "browser_manager", None)
        if bm is not None and callable(getattr(bm, "fetch_rendered", None)):
            from types import SimpleNamespace
            from core.browser import BrowserProfileManager

            upgraded_rows: list[tuple[int, dict, object | None]] = []
            browser_tries = 0
            for idx, source, page in fetched_rows:
                raw_txt = (getattr(page, "text", "") or "").strip() if page is not None else ""
                raw_ttl = (getattr(page, "title", "") or "") if page is not None else ""
                if page is not None and BrowserProfileManager._has_captcha_gate(raw_ttl, raw_txt):
                    captcha_hits.append({"url": source.get("url", ""), "title": raw_ttl})
                    upgraded_rows.append((idx, source, None))
                    continue
                if (page is None or len(raw_txt) < 40) and browser_tries < 1:
                    src_url = str(source.get("url", "") or "")
                    src_low = src_url.lower()
                    page_ct = str(getattr(page, "content_type", "") or "").lower() if page is not None else ""
                    page_status = int(getattr(page, "status_code", 0) or 0) if page is not None else 0
                    _bot_markers = (
                        "just a moment", "attention required", "access denied",
                        "enable cookies", "verify you are human", "cloudflare", "captcha",
                    )
                    _hay = f"{raw_ttl} {raw_txt}".lower()
                    if page_status in (401, 403, 429, 451) or (
                        len(raw_txt) < 2000 and any(m in _hay for m in _bot_markers)
                    ):
                        emit_trace_step(
                            "http_fetch",
                            "core/research/hybrid_client.py",
                            f"Skipped Playwright escalation for auth/bot-wall URL {src_url}",
                            why=f"HTTP status={page_status} or challenge marker detected",
                            details={"url": src_url, "status_code": page_status},
                        )
                        upgraded_rows.append((idx, source, page))
                        continue
                    if (
                        any(src_low.split("?", 1)[0].endswith(ext) for ext in (".pdf", ".zip", ".tar", ".gz", ".tgz", ".sh", ".exe", ".bin", ".dmg"))
                        or "/pdf/" in src_low
                        or (page_ct and not any(t in page_ct for t in ("html", "xml", "text/plain")))
                    ):
                        emit_trace_step(
                            "http_fetch",
                            "core/research/hybrid_client.py",
                            f"Skipped Playwright escalation for non-HTML URL {src_url}",
                            why="PDF/binary/non-HTML URL cannot be rendered as a JS webpage",
                            details={"url": src_url, "content_type": page_ct},
                        )
                        upgraded_rows.append((idx, source, page))
                        continue
                    browser_tries += 1
                    emit_trace_step(
                        "http_fetch",
                        "core/research/hybrid_client.py -> core/browser.py:fetch_rendered",
                        f"Escalating {source.get('url', '')} to Playwright browser",
                        why="Static HTTP fetch failed or returned a thin/empty JS shell (<40 chars)",
                        details={"url": source.get("url", ""), "static_chars": len(raw_txt)},
                    )
                    try:
                        bres = bm.fetch_rendered(source.get("url", ""))
                        if isinstance(bres, dict) and bres.get("captcha_blocked"):
                            captcha_hits.append({
                                "url": str(bres.get("url") or source.get("url", "")),
                                "title": str(bres.get("title") or ""),
                            })
                            upgraded_rows.append((idx, source, None))
                            continue
                        if isinstance(bres, dict) and bres.get("ok") and bres.get("text"):
                            page = SimpleNamespace(
                                url=str(bres.get("url") or source.get("url", "")),
                                title=str(bres.get("title") or source.get("title", "")),
                                text=str(bres.get("text") or ""),
                            )
                    except Exception as exc:
                        logger.debug("browser fetch fallback skipped for %s: %s", source.get("url", ""), exc)
                upgraded_rows.append((idx, source, page))
            fetched_rows = upgraded_rows

        all_rows = list(fetched_rows) + list(direct_api_rows)
        all_rows.sort(key=lambda r: r[0])

        for idx, source, page in all_rows:
            url = source.get("url", "")
            source_rank = source.get("source_rank", idx + 1)
            domain = source.get("domain", "") or urlparse(url).netloc.lower()
            evidence_level = source.get("evidence_level", "secondary")
            authority_score = source.get("relevance_score")

            text = (page.text or "") if page is not None else str(source.get("snippet") or "")
            title = (page.title if page is not None else "") or source.get("title", "")
            if page is not None:
                from core.browser import BrowserProfileManager
                if BrowserProfileManager._has_captcha_gate(title, text):
                    captcha_hits.append({"url": url, "title": title})
                    text = ""
            passages = _split_passages(text) if text else []

            matched_for_source = 0
            for passage in passages:
                passage_terms = _terms(passage)
                if not passage_terms:
                    continue
                overlap = len(query_terms & passage_terms)
                if overlap == 0:
                    continue

                score = overlap / max(len(query_terms), 1)
                matched_for_source += 1

                candidates.append(RetrievedEvidence(
                    rank=0,  # assigned after global ranking
                    score=float(score),
                    final_score=float(score),
                    retrieval_score=float(score),
                    authority_score=(
                        float(authority_score)
                        if authority_score is not None
                        else None
                    ),
                    source_index=idx,
                    source_rank=(
                        int(source_rank)
                        if source_rank
                        else idx + 1
                    ),
                    title=title,
                    url=url,
                    domain=domain,
                    evidence_level=evidence_level,
                    header=None,
                    parent_headers=[],
                    content=passage,
                ))

            # Fallback to search snippet if page couldn't be fetched (e.g. 403/JS)
            if matched_for_source == 0:
                snippet = str(source.get("snippet") or "").strip()
                if len(snippet) >= 25:
                    s_terms = _terms(f"{title} {snippet}")
                    overlap = len(query_terms & s_terms)
                    score = (overlap / max(len(query_terms), 1)) * 0.65 if overlap else 0.1
                    candidates.append(RetrievedEvidence(
                        rank=0,
                        score=float(score),
                        final_score=float(score),
                        retrieval_score=float(score),
                        authority_score=(
                            float(authority_score)
                            if authority_score is not None
                            else None
                        ),
                        source_index=idx,
                        source_rank=(
                            int(source_rank)
                            if source_rank
                            else idx + 1
                        ),
                        title=title,
                        url=url,
                        domain=domain,
                        evidence_level=evidence_level,
                        header=None,
                        parent_headers=[],
                        content=snippet,
                    ))

        if not candidates:
            if captcha_hits:
                from core.browser import CaptchaChallengeError
                self.last_captcha_block = dict(captcha_hits[0])
                raise CaptchaChallengeError(
                    url=captcha_hits[0]["url"],
                    title=captcha_hits[0].get("title", ""),
                )
            raise RuntimeError(
                "Local retrieval produced no evidence "
                "(sources could not be fetched or none matched the query)."
            )

        # Global ranking
        candidates.sort(
            key=lambda e: e.final_score or 0.0,
            reverse=True,
        )
        candidates = candidates[:top_k]

        # Assign final rank 1..N
        return [
            RetrievedEvidence(
                rank=i + 1,
                score=e.score,
                final_score=e.final_score,
                retrieval_score=e.retrieval_score,
                authority_score=e.authority_score,
                source_index=e.source_index,
                source_rank=e.source_rank,
                title=e.title,
                url=e.url,
                domain=e.domain,
                evidence_level=e.evidence_level,
                header=e.header,
                parent_headers=e.parent_headers,
                content=e.content,
            )
            for i, e in enumerate(candidates)
        ]
