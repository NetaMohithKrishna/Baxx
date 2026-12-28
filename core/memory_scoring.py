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

    # ==================================================
    # RETRIEVAL
    # ==================================================

    def retrieve(
        self,
        query,
        limit=3,
    ):

        query_words = self._keywords(
            query
        )

        if not query_words:
            return []

        results = []
        seen = set()

        # --------------------------------------------------
        # Very-short memory gets highest priority.
        # --------------------------------------------------

        for turn in reversed(
            self.very_short
        ):

            key = self._turn_key(turn)

            if key in seen:
                continue

            text = (
                turn.get("user", "")
                + " "
                + turn.get("assistant", "")
            )

            score = self._score(
                query_words,
                text,
            )

            if score > 0:

                results.append(
                    (
                        "very_short",
                        score + 6,
                        turn,
                    )
                )

                seen.add(key)

        # --------------------------------------------------
        # Short memory
        # --------------------------------------------------

        for turn in reversed(
            self.short
        ):

            key = self._turn_key(turn)

            if key in seen:
                continue

            text = (
                turn.get("user", "")
                + " "
                + turn.get("assistant", "")
            )

            score = self._score(
                query_words,
                text,
            )

            if score > 0:

                results.append(
                    (
                        "short",
                        score + 3,
                        turn,
                    )
                )

                seen.add(key)

        # --------------------------------------------------
        # Long memory
        # --------------------------------------------------

        for item in self.long:

            text = item.get(
                "text",
                "",
            )

            score = self._score(
                query_words,
                text,
            )

            if score > 0:

                results.append(
                    (
                        "long",
                        score + 2,
                        item,
                    )
                )

        results.sort(
            key=lambda item: item[1],
            reverse=True,
        )

        return results[:limit]

    # ==================================================
    # LLM CONTEXT
    # ==================================================

    def build_context(
        self,
        query: str,
        limit: int = 3,
        exclude_turns=None,
        long_only: bool = False,
    ) -> str:
        if long_only:
            query_words = self._keywords(query)
            scored = []

            for item in self.long:
                # Never use old conversation turns as persistent memory.
                if item.get("type") == "turn":
                    continue

                item_text = item.get("text", "")
                if not item_text:
                    continue

                item_words = self._keywords(item_text)
                score = len(query_words & item_words)

                if score > 0:
                    scored.append((score, item))

            scored.sort(key=lambda x: x[0], reverse=True)
            matches = [item for _, item in scored[:limit]]

        else:
            matches = self.retrieve(
                query,
                limit=limit,
            )

        if not matches:
            return ""

        lines = []

        for item in matches:
            # Matches can be a 3-tuple from self.retrieve: (tier, score, record)
            if isinstance(item, tuple) and len(item) == 3:
                _, _, item = item

            if isinstance(item, dict):
                category = item.get("category", "general")
                text = item.get("text", "").strip()
                if not text and "user" in item:
                    text = f"User: {item.get('user', '')} | Assistant: {item.get('assistant', '')}"
            else:
                category = "general"
                text = str(item).strip()

            if text:
                lines.append(
                    f"Memory ({category}): {text}"
                )

        return "\n".join(lines)

