from __future__ import annotations

import json
import os
from dataclasses import dataclass
from urllib.request import Request, urlopen

from .hybrid_client import RetrievedEvidence
from .retrieved_verifier import (
    RetrievedVerificationReport,
)


DEFAULT_ENDPOINT = (
    "http://127.0.0.1:8080/v1/chat/completions"
)

DEFAULT_MODEL = (
    "baxx-local-qwen2.5-7b"
)


@dataclass(frozen=True)
class ResearchAnswer:

    answer: str

    evidence: tuple[
        RetrievedEvidence,
        ...
    ]

    verification: RetrievedVerificationReport


class ResearchSynthesizer:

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
        verification: RetrievedVerificationReport,
    ) -> ResearchAnswer:

        prompt = self._build_prompt(
            query,
            evidence,
            verification,
        )

        answer = self._call_llm(
            prompt
        )

        answer = self._normalize_answer(
            answer
        )

        # Qwen may occasionally ignore the citation-format instruction.
        # Repair citations deterministically without making another LLM call.
        answer = self._repair_citations(answer, evidence)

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
        verification: RetrievedVerificationReport,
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
            if len(content) > 1600:
                content = (
                    content[:1600]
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

        if not verification.checks:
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

        return f"""
You are Baxx's grounded research answer engine.

Answer the user's question using ONLY the supplied evidence.

USER QUESTION:
{query}

EVIDENCE:
{sources_text}

VERIFICATION:
{verification_text}

RULES:

1. Use ONLY facts supported by the supplied evidence.
2. Prefer primary_or_official sources for implementation details.
3. Secondary sources may explain concepts but must not override
   an official source.
4. EVERY factual paragraph MUST end with one or more citations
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
17. Do not invent commands, numbers, API behavior, or
    implementation details.
18. Do not reproduce long logs, generated CLI arguments, or
    diagnostic output.
19. Use code only when the user explicitly asks for a command
    or code example.
20. NEVER output a line containing only citation markers such as
    [S1] or [S1] [S4].
21. End with exactly this structure:

### Sources
- [S1] URL
- [S2] URL

Do not output a separate "Sources:" line before the Sources section.

OUTPUT FORMAT:

Brief explanation with [S#] citation.

1. Step title — explanation. [S#]

2. Step title — explanation. [S#]

3. Step title — explanation. [S#]

### Sources
- [S1] URL
- [S2] URL

Return only the final answer.
""".strip()

    def _normalize_answer(self, answer: str) -> str:
        """Remove malformed citation-only lines before citation repair."""

        import re

        lines = []

        for line in answer.splitlines():
            stripped = line.strip()

            # Remove lines such as:
            # [S1]
            # [S1] [S4]
            # [S2][S3]
            if stripped and re.fullmatch(
                r"(?:\[S\d+\]\s*)+",
                stripped,
            ):
                continue

            # Normalize an old-style Sources heading.
            if re.fullmatch(
                r"sources\s*:?",
                stripped,
                re.IGNORECASE,
            ):
                lines.append("### Sources")
                continue

            lines.append(line)

        return "\n".join(lines).strip()

    def _repair_citations(self, answer, evidence):
        """Deterministically add [S#] citations without another LLM call."""

        import re

        citation_re = re.compile(r"\[S(\d+)\]")

        stopwords = {
            "the", "and", "for", "that", "this", "with", "from", "into",
            "using", "use", "used", "are", "was", "were", "has", "have",
            "will", "can", "may", "not", "but", "its", "their", "they",
            "then", "than", "also", "more", "most", "such", "only",
            "when", "where", "which", "what", "how", "why", "about",
            "through", "between", "each", "these", "those", "your",
            "you", "our", "all", "any", "one", "two", "three",
        }

        def field(item, name, default=""):
            if isinstance(item, dict):
                return item.get(name, default)
            return getattr(item, name, default)

        def tokens(text):
            words = re.findall(
                r"[A-Za-z0-9_./-]{3,}",
                str(text).lower(),
            )
            return {
                word
                for word in words
                if word not in stopwords
                and not word.isdigit()
            }

        sources = []

        for index, item in enumerate(evidence, 1):
            source_id = (
                field(item, "source_rank", None)
                or field(item, "source_index", None)
                or field(item, "rank", None)
                or index
            )

            content = self._clean_evidence(
                field(item, "content", "")
            )

            title = field(item, "title", "")
            url = field(item, "url", "")

            source_text = (
                f"{title} {url} {content}"
            )

            sources.append(
                {
                    "id": int(source_id),
                    "title": str(title),
                    "url": str(url),
                    "tokens": tokens(source_text),
                }
            )

        if not sources:
            return answer

        repaired = []

        # Split actual paragraphs while preserving blank-line separators.
        paragraphs = re.split(
            r"(\n\s*\n)",
            answer,
        )

        for block in paragraphs:
            stripped = block.strip()

            if not stripped:
                repaired.append(block)
                continue

            # Already cited.
            if citation_re.search(stripped):
                repaired.append(block)
                continue

            # Markdown heading.
            if re.match(
                r"^#{1,6}\s+",
                stripped,
            ):
                repaired.append(block)
                continue

            # Sources/references heading.
            if re.match(
                r"^(sources|references)\s*:?\s*$",
                stripped,
                re.IGNORECASE,
            ):
                repaired.append(block)
                continue

            paragraph_tokens = tokens(stripped)

            if not paragraph_tokens:
                repaired.append(block)
                continue

            scored = []

            for source in sources:
                overlap = (
                    paragraph_tokens
                    & source["tokens"]
                )

                if not overlap:
                    score = 0.0
                else:
                    precision = (
                        len(overlap)
                        / max(len(paragraph_tokens), 1)
                    )

                    density = min(
                        len(overlap) / 12.0,
                        1.0,
                    )

                    score = (
                        0.75 * precision
                        + 0.25 * density
                    )

                scored.append(
                    (
                        score,
                        source["id"],
                    )
                )

            scored.sort(
                key=lambda item: (
                    item[0],
                    -item[1],
                ),
                reverse=True,
            )

            best_score, best_id = scored[0]

            chosen = [best_id]

            # Add a second citation only when there is meaningful
            # independent lexical support.
            if len(scored) > 1:
                second_score, second_id = scored[1]

                if (
                    second_score >= 0.10
                    and second_score >= best_score * 0.65
                    and second_id != best_id
                ):
                    chosen.append(second_id)

            citation = "".join(
                f"[S{source_id}]"
                for source_id in sorted(chosen)
            )

            repaired.append(
                block.rstrip()
                + " "
                + citation
            )

        repaired_answer = "".join(
            repaired
        ).strip()

        # Add a deterministic Sources section if Qwen omitted it.
        if not re.search(
            r"(?im)^#{0,3}\s*(sources|references)\s*:?",
            repaired_answer,
        ):
            lines = [
                "",
                "### Sources",
            ]

            for source in sources:
                title = (
                    source["title"].strip()
                    or f"Source {source['id']}"
                )

                url = source["url"].strip()

                if url:
                    lines.append(
                        f"- [S{source['id']}] "
                        f"{title} — {url}"
                    )
                else:
                    lines.append(
                        f"- [S{source['id']}] "
                        f"{title}"
                    )

            repaired_answer += "\n".join(lines)

        return repaired_answer

    def _validate_answer(
        self,
        answer: str,
        evidence: list[RetrievedEvidence],
    ) -> None:

        import re

        available_ids = {
            (
                item.source_rank
                or item.source_index
                or item.rank
            )
            for item in evidence
        }

        citations = {
            int(value)
            for value in re.findall(
                r"\[S(\d+)\]",
                answer,
            )
        }

        if not citations:
            raise RuntimeError(
                "Research answer contains no "
                "[S#] citations. Refusing to return "
                "an ungrounded answer."
            )

        invalid = citations - available_ids

        if invalid:
            raise RuntimeError(
                "Research answer referenced "
                f"invalid sources: {sorted(invalid)}"
            )

    def _clean_evidence(
        self,
        text: str,
    ) -> str:

        import re

        # Remove fenced code blocks.
        text = re.sub(
            r"```.*?```",
            "",
            text,
            flags=re.DOTALL,
        )

        lines = []

        for line in text.splitlines():

            line = line.strip()

            if not line:
                continue

            lower = line.lower()

            # Runtime diagnostics.
            if lower.startswith(
                (
                    "ggml_",
                    "llama_params_fit:",
                    "llama_params_fit_impl:",
                    "build:",
                    "warning:",
                    "server is listening",
                    "loading weights:",
                    "srv ",
                )
            ):
                continue

            # Shell commands / generated CLI dumps.
            if line.startswith(">"):
                continue

            if line.count("--") >= 3:
                continue

            if line.count("\\") >= 6:
                continue

            # Extremely long generated lines.
            if len(line) > 900:
                continue

            lines.append(line)

        cleaned = " ".join(lines)

        cleaned = re.sub(
            r"\s+",
            " ",
            cleaned,
        ).strip()

        return cleaned


    def _call_llm(
        self,
        prompt: str,
    ) -> str:

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a precise, "
                        "source-grounded technical "
                        "teacher."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.2,
            "max_tokens": 1400,
        }

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Content-Type":
                    "application/json",
            },
            method="POST",
        )

        with urlopen(
            request,
            timeout=self.timeout,
        ) as response:

            result = json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

        choices = result.get(
            "choices",
            [],
        )

        if not choices:
            raise RuntimeError(
                "Local LLM returned no choices"
            )

        message = choices[0].get(
            "message",
            {},
        )

        content = message.get(
            "content"
        )

        if not content:
            raise RuntimeError(
                "Local LLM returned empty content"
            )

        return str(content).strip()
