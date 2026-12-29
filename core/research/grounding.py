from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .evidence import EvidencePassage
from .types import SearchResult
from core.turn_telemetry import record_guard_event


_AI_LORA_CTX_RE = re.compile(
    r"\b(?:vram|fine[- ]?tun(?:e|ed|ing)?|llm|weights?|adapter|gguf|qlora|peft|transformers?|gpu|model)\b",
    re.IGNORECASE,
)
_RATIO_ZERO_CTX_RE = re.compile(
    r"\b(?:count|ratchet|bare\s+except|stays?|score|passed|failing|errors?|warnings?)\b",
    re.IGNORECASE,
)
_SHADOW_LIB_NOISE_RE = re.compile(
    r"\b(?:library\s+genesis|libgen|sci-?hub|shadow\s+librar(?:y|ies)|z-?library)\b",
    re.IGNORECASE,
)
_BAXX_SELF_TOPIC_RE = re.compile(
    r"\b(?:searxng|privacy|local_only|cloud\s+fallback|cookies?|browser(?:\s+state)?|"
    r"sandbox(?:ing)?|bwrap|ssrf|redirect|captcha|bot[- ]?wall|toolgate|env(?:ironment)?\s+var|"
    r"config(?:uration)?|isolated|account|vault|search\s+backend)\b",
    re.IGNORECASE,
)
_COMPARISON_OTHER_RE = re.compile(r"\b(?:vs\.?|versus|compare(?:d\s+to)?|contrast)\b", re.IGNORECASE)

_METRIC_SPEC_RE: tuple[tuple[str, re.Pattern[str], re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "star count",
        re.compile(r"\b(?:star\s+count|how\s+many\s+stars|github\s+stars?|stargazers?)\b", re.IGNORECASE),
        re.compile(r"(?:\b(?:is|are|at|shows?|has|have|currently)\s+0(?:\s+stars?)?\b|\b0\s+stars?\b)", re.IGNORECASE),
        re.compile(r'(?:"stargazers_count"\s*:\s*0\b|\bstargazers_count\s*[:=]\s*0\b|\bstars\s*[:=]\s*0\b)', re.IGNORECASE),
    ),
    (
        "fork count",
        re.compile(r"\b(?:fork\s+count|how\s+many\s+forks|github\s+forks?)\b", re.IGNORECASE),
        re.compile(r"(?:\b(?:is|are|at|shows?|has|have|currently)\s+0(?:\s+forks?)?\b|\b0\s+forks?\b)", re.IGNORECASE),
        re.compile(r'(?:"forks_count"\s*:\s*0\b|\bforks_count\s*[:=]\s*0\b|\bforks\s*[:=]\s*0\b)', re.IGNORECASE),
    ),
)


def is_pure_baxx_self_query(query: str) -> bool:
    """True for questions solely about Baxx's own config/security/browser (not comparisons)."""
    text = (query or "").strip()
    if not text or not re.search(r"\bbaxx\b", text, re.IGNORECASE):
        return False
    if _COMPARISON_OTHER_RE.search(text):
        return False
    return bool(_BAXX_SELF_TOPIC_RE.search(text))


def build_baxx_self_answer(query: str) -> str:
    """Return a concise, verified runtime-facts answer without citing third-party repos."""
    low = (query or "").lower()
    if "searxng" in low:
        return (
            "Yes — Baxx supports an optional local SearXNG instance via the "
            "`BAXX_SEARXNG_URL` environment variable (configured in Baxx's runtime environment, "
            "not third-party config files). It stays local-first and never enables cloud fallback."
        )
    if "ssrf" in low or "redirect" in low:
        return (
            "Baxx validates URLs with `validate_public_url()` (blocking loopback, link-local "
            "`169.254.169.254`, and private IPs) and re-checks redirect hops before fetching."
        )
    if "captcha" in low or "bot-wall" in low or "bot wall" in low:
        return (
            "Baxx fails closed on CAPTCHAs and bot-walls by raising `CaptchaChallengeError` "
            "and asking the user directly instead of bypassing challenges."
        )
    if "cookie" in low or "isolated" in low or "account" in low:
        return (
            "Baxx isolates cookies, browser profile directories, memory, chats, and traces "
            "per account under each account's own directory."
        )
    return (
        "Baxx enforces `privacy_level=local_only` (blocking cloud fallbacks), "
        "fail-closed `ToolGate` approvals, URL SSRF checks (`validate_public_url()`), "
        "and optional local SearXNG via `BAXX_SEARXNG_URL`."
    )


def domain_disambiguation_note(query: str) -> str:
    """Return a short deterministic disambiguation hint for known ambiguous tokens."""
    text = (query or "").strip()
    if not text:
        return ""
    notes: list[str] = []
    if re.search(r"\bLoRA\b", text) and _AI_LORA_CTX_RE.search(text):
        record_guard_event("lora_disambiguated")
        notes.append(
            "Domain note: 'LoRA' here means Low-Rank Adaptation for neural network fine-tuning (NOT LoRa wireless radio)."
        )
    if re.search(r"(?<!\d)0\s*/\s*0(?!\d)", text) and _RATIO_ZERO_CTX_RE.search(text):
        record_guard_event("ratio_zero_disambiguated")
        notes.append(
            "Notation note: '0/0' here is a literal count ratio (0 out of 0), NOT arithmetic division by zero."
        )
    return "\n".join(notes)


def filter_relevant_evidence(query: str, evidence: list[Any]) -> list[Any]:
    """Drop clearly off-topic shadow-library noise unless the query explicitly asks about it."""
    if not evidence:
        return evidence
    q = (query or "").strip()
    if _SHADOW_LIB_NOISE_RE.search(q):
        return evidence
    filtered = [
        item for item in evidence
        if not _SHADOW_LIB_NOISE_RE.search(
            f"{getattr(item, 'title', '')} {getattr(item, 'content', '')}"
        )
    ]
    if len(filtered) < len(evidence):
        record_guard_event(f"noise_dropped:shadow_library:{len(evidence) - len(filtered)}")
    return filtered


_LIVE_EVIDENCE_GATES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "live_repo_metric",
        re.compile(
            r"\b(?:how\s+many\s+(?:github\s+)?(?:stars?|forks?)|"
            r"(?:github\s+)?(?:star|fork)\s+count|"
            r"stars?\s+and\s+forks?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cve_registry_fact",
        re.compile(
            r"\bCVE-\d{4}-\d{4,}\b",
            re.IGNORECASE,
        ),
    ),
    (
        "rfc_section_fact",
        re.compile(
            r"\bsection\s+\d+(?:\.\d+)*\s+of\s+RFC\s*\d{3,5}\b|\bRFC\s*\d{4,5}\b.{0,40}\b(?:section|must|normative)\b",
            re.IGNORECASE,
        ),
    ),
)


def needs_verified_live_evidence(query: str) -> str | None:
    """Return an evidence-gate label if the query asks for a live/registry fact.

    Used as a pre-generation gate so an ungrounded LLM never fabricates live
    repo counts, CVE scores, or specific RFC clauses regardless of phrasing.
    Conceptual questions ('what is a CVE?', 'what is an RFC?') return None.
    """
    text = (query or "").strip()
    if not text:
        return None
    if re.match(r"^\s*(?:what\s+is|explain|define)\s+(?:a|an|the)?\s*(?:cve|rfc|github\s+star)\b", text, re.IGNORECASE):
        return None
    for label, pattern in _LIVE_EVIDENCE_GATES:
        if pattern.search(text):
            return label
    return None


def _has_structured_source(item: Any) -> bool:
    """True when an evidence item comes from a structured API rather than raw HTML scraping."""
    ev_level = str(getattr(item, "evidence_level", "") or "").lower()
    src = str(getattr(item, "source", "") or "").lower()
    url = str(getattr(item, "url", "") or getattr(item, "href", "") or "").lower()
    return ev_level == "api" or src in ("api", "github_api", "api_json") or "api.github.com" in url


def guard_ungrounded_zero_metrics(query: str, answer: str, evidence: list[Any]) -> str:
    """Block fabricated '0 stars' / '0 forks' claims unless structured API evidence confirms 0."""
    q = (query or "").strip()
    a = (answer or "").strip()
    if not q or not a:
        return answer
    structured_corpus = "\n".join(
        f"{getattr(item, 'title', '')} {getattr(item, 'content', '')}"
        for item in (evidence or [])
        if _has_structured_source(item) or re.search(
            r'(?:"(?:stargazers_count|forks_count)"\s*:\s*0\b|\b(?:stargazers_count|forks_count)\s*[:=]\s*0\b)',
            f"{getattr(item, 'title', '')} {getattr(item, 'content', '')}",
            re.IGNORECASE,
        )
    )
    for label, q_re, a_zero_re, ev_zero_re in _METRIC_SPEC_RE:
        if q_re.search(q) and a_zero_re.search(a) and not (structured_corpus and ev_zero_re.search(structured_corpus)):
            record_guard_event(f"zero_metric_blocked:{label.replace(' ', '_')}")
            return (
                f"The fetched sources did not expose a verified structured {label} for this query, "
                "so I cannot verify it without guessing."
            )
    return answer


@dataclass(frozen=True)
class GroundedSource:
    source: SearchResult
    passages: tuple[EvidencePassage, ...]


@dataclass(frozen=True)
class GroundedResearch:
    query: str
    sources: tuple[GroundedSource, ...]
    search_from_cache: bool

    @property
    def empty(self) -> bool:
        return not self.sources

    def context(
        self,
        max_chars: int = 12_000,
    ) -> str:
        lines = [
            "GROUNDED RESEARCH EVIDENCE",
            f"Question: {self.query}",
            "",
        ]

        used_chars = 0

        for source_index, grounded in enumerate(
            self.sources,
            1,
        ):
            source = grounded.source

            lines.extend(
                [
                    f"[SOURCE {source_index}]",
                    f"Title: {source.title}",
                    f"URL: {source.url}",
                    f"Evidence level: {source.evidence_level}",
                    f"Source score: {source.relevance_score:.3f}",
                    "",
                ]
            )

            for passage_index, passage in enumerate(
                grounded.passages,
                1,
            ):
                block = (
                    f"[PASSAGE {source_index}.{passage_index}] "
                    f"score={passage.score:.3f}\n"
                    f"{passage.text}\n\n"
                )

                if (
                    used_chars
                    + len(block)
                    > max_chars
                ):
                    return "\n".join(lines)

                lines.append(block)
                used_chars += len(block)

        return "\n".join(lines)
