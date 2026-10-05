from __future__ import annotations

import re
from dataclasses import dataclass

from .grounding import GroundedResearch


@dataclass(frozen=True)
class CompressedPassage:
    text: str
    source_index: int
    original_chars: int
    compressed_chars: int


@dataclass(frozen=True)
class CompressedSource:
    source_index: int
    title: str
    url: str
    passages: tuple[CompressedPassage, ...]


@dataclass(frozen=True)
class CompressedResearch:
    query: str
    sources: tuple[CompressedSource, ...]

    def context(self, max_chars: int = 10000) -> str:
        sections: list[str] = []
        used = 0

        for source in self.sources:
            header = (
                f"[S{source.source_index}] "
                f"{source.title}\n"
                f"URL: {source.url}\n"
            )

            if used + len(header) > max_chars:
                break

            sections.append(header)
            used += len(header)

            for index, passage in enumerate(
                source.passages,
                start=1,
            ):
                block = (
                    f"Evidence {index}:\n"
                    f"{passage.text}\n"
                )

                if used + len(block) > max_chars:
                    break

                sections.append(block)
                used += len(block)

        return "\n".join(sections)


class EvidenceCompressor:
    """
    Deterministic evidence cleanup.

    Goal:
    - preserve factual explanatory sentences
    - remove logs, shell output, generated CLI dumps,
      progress bars and implementation fragments
    - keep only sentences relevant to the query
    """

    MAX_SENTENCES_PER_PASSAGE = 4
    MIN_SENTENCE_LENGTH = 45
    MAX_SENTENCE_LENGTH = 420

    LOG_MARKERS = (
        "ggml_",
        "llama_params_fit:",
        "llama_params_fit_impl:",
        "build:",
        "loading weights:",
        "warning:",
        "main:",
        "srv ",
        "server is listening",
        "operator ():",
        "cleaning up",
        "starting the main loop",
    )

    TECHNICAL_QUERY_TERMS = {
        "memory",
        "gpu",
        "vram",
        "ram",
        "device",
        "cuda",
        "model",
        "context",
        "layer",
        "fit",
        "offload",
        "cpu",
        "mmap",
        "disk",
    }

    def compress(
        self,
        research: GroundedResearch,
    ) -> CompressedResearch:

        compressed_sources = []

        for source_index, grounded_source in enumerate(
            research.sources,
            start=1,
        ):
            compressed_passages = []

            for passage in grounded_source.passages:

                original = passage.text.strip()

                compressed = self._compress_text(
                    original,
                    research.query,
                )

                if not compressed:
                    continue

                compressed_passages.append(
                    CompressedPassage(
                        text=compressed,
                        source_index=source_index,
                        original_chars=len(original),
                        compressed_chars=len(compressed),
                    )
                )

            if compressed_passages:
                compressed_sources.append(
                    CompressedSource(
                        source_index=source_index,
                        title=grounded_source.source.title,
                        url=grounded_source.source.url,
                        passages=tuple(
                            compressed_passages
                        ),
                    )
                )

        return CompressedResearch(
            query=research.query,
            sources=tuple(
                compressed_sources
            ),
        )

    def _compress_text(
        self,
        text: str,
        query: str,
    ) -> str:

        fragments = self._split_into_fragments(
            text
        )

        query_terms = self._terms(query)

        candidates = []

        for fragment in fragments:

            if self._is_machine_generated(
                fragment
            ):
                continue

            sentences = self._split_sentences(
                fragment
            )

            for sentence in sentences:

                sentence = self._clean_sentence(
                    sentence
                )

                if not self._valid_sentence(
                    sentence
                ):
                    continue

                overlap = (
                    self._query_overlap(
                        sentence,
                        query_terms,
                    )
                )

                if overlap == 0:
                    continue

                score = self._sentence_score(
                    sentence,
                    query_terms,
                    overlap,
                )

                candidates.append(
                    (
                        score,
                        sentence,
                    )
                )

        if not candidates:
            return ""

        candidates.sort(
            key=lambda item: item[0],
            reverse=True,
        )

        selected: list[str] = []

        for _, sentence in candidates:
            if sentence in selected:
                continue

            selected.append(sentence)

            if len(selected) >= (
                self.MAX_SENTENCES_PER_PASSAGE
            ):
                break

        # Return roughly source order where possible.
        candidate_text = {
            sentence
            for _, sentence in candidates
        }

        ordered = [
            sentence
            for sentence in self._split_sentences(
                " ".join(fragments)
            )
            if sentence.strip() in candidate_text
            and sentence.strip() in selected
        ]

        if not ordered:
            ordered = selected

        return " ".join(ordered)

    def _split_into_fragments(
        self,
        text: str,
    ) -> list[str]:

        # Split before common llama.cpp diagnostics.
        pattern = (
            r"(?="
            r"(?:ggml_[A-Za-z0-9_]+:|"
            r"llama_params_fit(?:_impl)?:|"
            r"build:|"
            r"main:|"
            r"srv\s|"
            r"warning:|"
            r"loading weights:)"
            r")"
        )

        fragments = re.split(
            pattern,
            text,
            flags=re.IGNORECASE,
        )

        # Also break around shell prompts.
        expanded = []

        for fragment in fragments:

            parts = re.split(
                r"(?=[>$]\s)",
                fragment,
            )

            expanded.extend(parts)

        return [
            fragment.strip()
            for fragment in expanded
            if fragment.strip()
        ]

    def _split_sentences(
        self,
        text: str,
    ) -> list[str]:

        # Break on sentence punctuation and obvious
        # diagnostic boundaries.
        parts = re.split(
            r"(?<=[.!?])\s+|"
            r"(?=\b(?:ggml_|llama_params_fit|"
            r"build:|main:|srv\s))",
            text,
            flags=re.IGNORECASE,
        )

        return [
            part.strip()
            for part in parts
            if part.strip()
        ]

    def _clean_sentence(
        self,
        sentence: str,
    ) -> str:

        sentence = re.sub(
            r"\s+",
            " ",
            sentence,
        ).strip()

        # Remove shell prompt prefixes.
        sentence = re.sub(
            r"^[>$]\s*",
            "",
            sentence,
        )

        # Remove terminal progress fragments.
        sentence = re.sub(
            r"\d+%\s*\|.*?\|",
            "",
            sentence,
        )

        return sentence.strip()

    def _valid_sentence(
        self,
        sentence: str,
    ) -> bool:

        if len(sentence) < (
            self.MIN_SENTENCE_LENGTH
        ):
            return False

        if len(sentence) > (
            self.MAX_SENTENCE_LENGTH
        ):
            return False

        alphanumeric = sum(
            char.isalnum()
            for char in sentence
        )

        if alphanumeric < 30:
            return False

        # Generated command lines.
        if sentence.count("--") >= 2:
            return False

        # Code-like fragments.
        code_markers = (
            "{",
            "}",
            "=>",
            "->",
            "::",
            ";",
        )

        if sum(
            marker in sentence
            for marker in code_markers
        ) >= 3:
            return False

        return True

    def _is_machine_generated(
        self,
        text: str,
    ) -> bool:

        lower = text.lower()

        # Explicit diagnostics.
        if any(
            marker in lower
            for marker in self.LOG_MARKERS
        ):
            # A real explanatory sentence can contain
            # "memory" or "device", but diagnostic
            # lines should be discarded.
            if (
                lower.startswith("ggml_")
                or lower.startswith(
                    "llama_params_fit"
                )
                or lower.startswith("build:")
                or lower.startswith("main:")
                or lower.startswith("srv ")
                or lower.startswith("warning:")
            ):
                return True

        # Large generated command dumps.
        if text.count("--") >= 3:
            return True

        # Excessive escaped regex/path content.
        if text.count("\\") >= 8:
            return True

        # Shell-heavy fragments.
        if (
            text.count("=") >= 8
            and text.count("$") >= 2
        ):
            return True

        return False

    def _sentence_score(
        self,
        sentence: str,
        query_terms: set[str],
        overlap: int,
    ) -> float:

        score = float(overlap) * 2.0

        lower = sentence.lower()

        for term in (
            self.TECHNICAL_QUERY_TERMS
        ):
            if (
                term in query_terms
                and term in lower
            ):
                score += 0.4

        # Prefer explanatory language.
        explanatory = (
            "automatically",
            "adjusts",
            "reduces",
            "distributes",
            "fits",
            "uses",
            "allows",
            "handles",
            "determines",
            "calculates",
            "estimates",
        )

        for word in explanatory:
            if word in lower:
                score += 0.25

        # Slight preference for medium-length factual text.
        score += min(
            len(sentence) / 400.0,
            1.0,
        )

        return score

    def _query_overlap(
        self,
        sentence: str,
        query_terms: set[str],
    ) -> int:

        sentence_terms = self._terms(
            sentence
        )

        return len(
            sentence_terms & query_terms
        )

    def _terms(
        self,
        text: str,
    ) -> set[str]:

        words = re.findall(
            r"[A-Za-z0-9_.-]{3,}",
            text.lower(),
        )

        stopwords = {
            "the",
            "and",
            "for",
            "that",
            "with",
            "this",
            "from",
            "into",
            "about",
            "using",
            "what",
            "how",
            "does",
            "are",
            "was",
            "were",
            "which",
            "when",
            "where",
            "than",
            "then",
            "have",
            "has",
            "will",
            "can",
            "only",
            "also",
            "their",
            "they",
            "them",
            "your",
            "you",
            "its",
            "available",
        }

        return {
            word
            for word in words
            if word not in stopwords
        }
