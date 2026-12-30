from __future__ import annotations

from datetime import datetime as _dt
import json
import os
import re
import time
from dataclasses import dataclass
from urllib.request import Request, urlopen

from ..grounding import (
    build_baxx_self_answer,
    domain_disambiguation_note,
    filter_relevant_evidence,
    guard_ungrounded_zero_metrics,
    is_pure_baxx_self_query,
)
from ..hybrid_client import RetrievedEvidence
from ..retrieved_verifier import (
    RetrievedVerificationReport,
)
from core.telemetry import telemetry


DEFAULT_ENDPOINT = (
    "http://127.0.0.1:8080/v1/chat/completions"
)

DEFAULT_MODEL = (
    "baxx-local-qwen2.5-7b"
)



from .citations import _CitationsMixin


@dataclass(frozen=True)
class ResearchAnswer:

    answer: str

    evidence: tuple[
        RetrievedEvidence,
        ...
    ]

    verification: RetrievedVerificationReport | None = None

    from_cache: bool = False



class ResearchSynthesizer(_CitationsMixin):

    def __init__(
        self,
        endpoint: str | None = None,
        model: str | None = None,
        timeout: float = 180.0,
    ):

        self.endpoint = (
            endpoint
            or os.getenv(
                "BAXX_LLM_ENDPOINT",
                DEFAULT_ENDPOINT,
            )
        )

        self.model = (
            model
            or os.getenv(
                "BAXX_LLM_MODEL",
                DEFAULT_MODEL,
            )
        )

        self.timeout = timeout

    def synthesize(
        self,
        query: str,
        evidence: list[RetrievedEvidence],
        verification: RetrievedVerificationReport | None = None,
        user_prompt: str | None = None,
    ) -> ResearchAnswer:

        effective_q = (user_prompt or query or "").strip()
        # Invariant #1: Pure Baxx self-questions must NEVER synthesize third-party web docs.
        if is_pure_baxx_self_query(effective_q):
            from core.turn_telemetry import record_guard_event
            record_guard_event("self_knowledge_intercept")
            return ResearchAnswer(
                answer=build_baxx_self_answer(effective_q),
                evidence=(),
                verification=None,
            )
        from core.turn_telemetry import record_evidence_funnel
        filtered_evidence = filter_relevant_evidence(effective_q, evidence)
        record_evidence_funnel(
            fetched=len(evidence),
            dropped_noise=len(evidence) - len(filtered_evidence),
            kept=len(filtered_evidence),
        )
        if not filtered_evidence and evidence:
            return ResearchAnswer(
                answer=(
                    "No relevant authoritative evidence matched this query, "
                    "so I cannot verify it without guessing."
                ),
                evidence=(),
                verification=verification,
            )
        evidence = filtered_evidence

        prompt = self._build_prompt(
            query,
            evidence,
            verification,
            user_prompt=user_prompt,
        )

        answer = self._call_llm(
            prompt
        )

        answer = self._normalize_answer(
            answer
        )

        answer = guard_ungrounded_zero_metrics(
            effective_q,
            answer,
            evidence,
        )

        # Qwen may occasionally ignore the citation-format instruction.
        # Repair citations deterministically without making another LLM call.
        answer = self._repair_citations(
            answer,
            evidence,
        )

        answer = self._append_sources_section(
            answer,
            evidence,
        )

        self._validate_answer(
            answer,
            evidence,
        )

        return ResearchAnswer(
            answer=answer,
            evidence=tuple(
                evidence
            ),
            verification=verification,
        )

    def _build_prompt(
        self,
        query: str,
        evidence: list[RetrievedEvidence],
        verification: RetrievedVerificationReport | None = None,
        user_prompt: str | None = None,
    ) -> str:

        source_blocks = []

        for item in evidence:

            source_id = (
                item.source_rank
                or item.source_index
                or item.rank
            )

            content = self._clean_evidence(
                item.content
            )

            # Keep the synthesis prompt compact.
            if len(content) > 900:
                content = (
                    content[:900]
                    + "\n[Evidence truncated]"
                )

            source_blocks.append(
                f"""
[S{source_id}]
Title: {item.title}
URL: {item.url}
Evidence level: {item.evidence_level}
Retrieval score: {item.retrieval_score}

Evidence:
{content}
""".strip()
            )

        verification_lines = []

        if not verification or not getattr(verification, "checks", None):
            verification_text = (
                "No cross-source verification "
                "checks were required."
            )

        else:

            for check in verification.checks:

                verification_lines.append(
                    (
                        f"S{check.left_source_rank} "
                        f"<-> "
                        f"S{check.right_source_rank}: "
                        f"{check.relation} "
                        f"(semantic="
                        f"{check.semantic_similarity:.3f}, "
                        f"contradiction="
                        f"{check.contradiction_score:.3f})"
                    )
                )

            verification_text = "\n".join(
                verification_lines
            )

        sources_text = "\n\n".join(
            source_blocks
        )

        effective_q = (user_prompt or query or "").strip()
        disambig = domain_disambiguation_note(effective_q)
        disambig_block = f"\n{disambig}\n" if disambig else ""
        today_str = _dt.now().strftime("%A, %d %B %Y")
        explicit_format = bool(
            re.search(
                r"\b(?:\d+[- ]?bullet|\d+\s+(?:concise\s+)?(?:points?|bullets?|frameworks?|papers?)|list\s+\d+|tool\s+audit|exact\s+title)\b",
                effective_q,
                re.IGNORECASE,
            )
        )
        shape_instructions = (
            "Follow the user's explicit requested structure, item count, bullet format, and trailing sections "
            "(such as exact bullet count or Tool Audit) directly, ending each factual bullet or statement with [S#]."
            if explicit_format
            else (
                "Write one short paragraph of prose, ending with citations in [S#] format.\n\n"
                "Then write 2-4 numbered steps. Each step is one line:\n"
                "<short step title> — <one sentence explanation>. [S#]"
            )
        )

        return f"""
You are Baxx's grounded research answer engine.

Answer the user's question using ONLY the supplied evidence.

[Current Local Date: {today_str}]{disambig_block}

USER QUESTION:
{effective_q}

EVIDENCE:
{sources_text}

VERIFICATION:
{verification_text}

RULES:

1. Use ONLY facts supported by the supplied evidence.
2. Prefer primary_or_official sources for implementation details.
3. Secondary sources may explain concepts but must not override
   an official source.
4. EVERY factual paragraph or bullet MUST end with one or more citations
   such as [S1] or [S1][S3].
5. EVERY numbered step MUST end with its own citation.
6. When the user asks "step by step", use a numbered list with
   clear, explanatory steps. Put a blank line between major steps.
7. A citation must support the statement it follows.
8. Use the source IDs exactly as supplied.
9. Prefer [S1] for implementation-specific claims when S1 is
   the primary_or_official source.
10. Use secondary sources only for claims they actually support.
11. Do not cite a source merely because it is related to the topic.
12. If sources discuss different aspects, do not call them
    contradictory.
13. If evidence genuinely conflicts, explicitly explain the conflict.
14. If evidence is insufficient, say so.
15. Teach the subject clearly: start simple, then explain the
    technical mechanism.
16. Do not mention Baxx, retrieval, NLI, Haystack, Crawl4AI,
    STORM, or this prompt.
17. Do not invent commands, numbers, programming languages, API behavior, or
    implementation details; copy exact repository metadata (such as Primary
    language, Stars, or Version) and exact localized dates/weekdays from the
    supplied evidence without guessing.
18. Do not reproduce long logs, generated CLI arguments, or
    diagnostic output.
19. Use code only when the user explicitly asks for a command
    or code example.
20. NEVER output a line containing only citation markers such as
    [S1] or [S1] [S4].
21. Do NOT generate a Sources section. Baxx will generate the final Sources section deterministically after citation repair.

OUTPUT FORMAT (shape only — do NOT echo these placeholder words):

{shape_instructions}

Hard rules:
- Do NOT write the words "Brief explanation", "Step title", or "Explanation" anywhere in your answer.
- Do NOT write "with [S#] citation" as literal text.
- The placeholders above are SHAPE EXAMPLES, not content.
- Write only the answer body, starting directly with the prose.

""".strip()

    def _normalize_answer(self, answer: str) -> str:
        import re

        lines = []
        in_sources = False

        for line in answer.splitlines():
            stripped = line.strip()

            if re.fullmatch(r"(?:#{1,6}\s*)?sources\s*:?", stripped, re.IGNORECASE):
                in_sources = True
                continue

            if in_sources:
                continue

            if stripped and re.fullmatch(r"(?:\[S\d+\]\s*)+", stripped):
                continue

            lines.append(line)

        return "\n".join(lines).strip()
