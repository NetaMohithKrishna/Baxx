from __future__ import annotations

from datetime import datetime as _dt
import json
import os
import re
import time
from dataclasses import dataclass
from urllib.request import Request, urlopen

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




class _CitationsMixin:
    def _repair_citations(self, answer, evidence):
        """Deterministically add [S#] citations without another LLM call."""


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

        # Sanitize any [S#] citation IDs that don't exist in `evidence` (e.g. model wrote [S1] when evidence starts at [S3])
        valid_ids = sorted({
            int(
                getattr(item, "source_rank", None)
                or getattr(item, "source_index", None)
                or getattr(item, "rank", None)
                or idx
            )
            for idx, item in enumerate(evidence, start=1)
        })
        if valid_ids:
            valid_set = set(valid_ids)
            def _remap_cite(m):
                cid = int(m.group(1))
                if cid in valid_set:
                    return m.group(0)
                if 1 <= cid <= len(valid_ids):
                    return f"[S{valid_ids[cid - 1]}]"
                return ""
            repaired_answer = re.sub(r"\[S(\d+)\]", _remap_cite, repaired_answer)
            repaired_answer = re.sub(r"[ \t]{2,}", " ", repaired_answer).strip()
            if not re.search(r"\[S\d+\]", repaired_answer):
                repaired_answer = f"{repaired_answer} [S{valid_ids[0]}]"

        return repaired_answer

    def _append_sources_section(
        self,
        answer: str,
        evidence: list[RetrievedEvidence],
    ) -> str:

        cited_ids = {
            int(source_id)
            for source_id in re.findall(
                r"\[S(\d+)\]",
                answer,
            )
        }

        source_map = {}

        for index, item in enumerate(evidence, start=1):
            source_id = (
                getattr(item, "source_rank", None)
                or getattr(item, "source_index", None)
                or getattr(item, "rank", None)
                or index
            )
            url = str(getattr(item, "url", "")).strip()
            source_map[int(source_id)] = url

        output = [
            answer.strip(),
            "",
            "### Sources",
        ]

        for source_id in sorted(cited_ids):
            url = source_map.get(source_id)
            if url:
                output.append(f"- [S{source_id}] {url}")

        return "\n".join(output)
    def _validate_answer(
        self,
        answer: str,
        evidence: list[RetrievedEvidence],
    ) -> None:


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

        import urllib.error as _urlerr

        started = time.perf_counter()

        current_telemetry = telemetry.get_current()

        try:
            with urlopen(
                request,
                timeout=self.timeout,
            ) as response:
                result = json.loads(
                    response.read().decode(
                        "utf-8"
                    )
                )
        except _urlerr.URLError as exc:
            # LLM server is offline or refused the connection.
            # Do NOT count this as an LLM call in telemetry.
            raise RuntimeError(
                f"LLM server unavailable for synthesis: {exc.reason}"
            ) from exc

        # Only count the call after a successful response.
        if current_telemetry is not None:
            from urllib.parse import urlparse as _urlparse
            current_telemetry.llm_calls += 1
            host = (_urlparse(self.endpoint).hostname or "").lower()
            is_local = host in ("127.0.0.1", "localhost", "::1", "")
            current_telemetry.record_ai_usage(
                "local" if is_local else "cloud",
                "local-llama.cpp" if is_local else host,
                self.model,
            )

        elapsed_ms = (
            time.perf_counter() - started
        ) * 1000

        if current_telemetry is not None:
            usage = result.get("usage") or {}

            current_telemetry.prompt_tokens += int(
                usage.get("prompt_tokens", 0) or 0
            )

            current_telemetry.generated_tokens += int(
                usage.get("completion_tokens", 0) or 0
            )

            if (
                usage.get("prompt_tokens")
                or usage.get("completion_tokens")
            ):
                current_telemetry.generation_time_ms += (
                    elapsed_ms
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
