"""Memory normalization, keyword extraction, and scoring mixin."""

from __future__ import annotations

import re


class _MemoryScoringMixin:
    def _turn_key(self, turn):

        return (
            turn.get("user", ""),
            turn.get("assistant", ""),
        )

    def _normalize(self, text):

        normalized = re.sub(
            r"\s+",
            " ",
            str(text).strip().lower(),
        )

        # Ignore sentence punctuation at the end when
        # comparing persistent memories.
        normalized = re.sub(
            r"[.!?,;:]+$",
            "",
            normalized,
        ).strip()

        return normalized

    def _keywords(self, text):

        words = re.findall(
            r"[a-zA-Z0-9_]+",
            str(text).lower(),
        )

        stopwords = {
            "a",
            "an",
            "the",
            "is",
            "are",
            "was",
            "were",
            "be",
            "been",
            "being",
            "what",
            "who",
            "why",
            "how",
            "when",
            "where",
            "which",
            "do",
            "does",
            "did",
            "can",
            "could",
            "would",
            "should",
            "i",
            "me",
            "my",
            "mine",
            "you",
            "your",
            "we",
            "our",
            "to",
            "of",
            "in",
            "on",
            "for",
            "with",
            "and",
            "or",
            "this",
            "that",
            "it",
            "please",
            "tell",
            "about",
        }

        return {
            word
            for word in words
            if word not in stopwords
            and len(word) > 1
        }

    def _score(
        self,
        query_words,
        text,
    ):

        text_words = self._keywords(
            text
        )

        if not text_words:
            return 0

        common = (
            query_words
            & text_words
        )

        if not common:
            return 0

        score = len(common)

        coverage = (
            len(common)
            / len(query_words)
        )

        if coverage >= 0.75:
            score += 3

        elif coverage >= 0.50:
            score += 2

        elif coverage >= 0.25:
            score += 1

        return score
