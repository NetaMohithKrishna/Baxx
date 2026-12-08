import json
import re
from collections import deque
from pathlib import Path

from core.config import MEMORY_FILE


class Memory:

    def __init__(
        self,
        short_limit=8,
        very_short_limit=3,
        path=None,
    ):
        self.long_path = Path(path) if path else None
        self.short = deque(
            maxlen=short_limit
        )

        self.very_short = deque(
            maxlen=very_short_limit
        )

        self.long = self._load_long()

    def _storage_path(self) -> Path:
        return self.long_path if self.long_path is not None else Path(MEMORY_FILE)

    # ==================================================
    # LONG-TERM STORAGE
    # ==================================================

    def _load_long(self):

        path = self._storage_path()

        if not path.exists():
            return []

        try:

            with path.open(
                "r",
                encoding="utf-8",
            ) as file:

                data = json.load(file)

            if isinstance(data, list):
                return data

        except (
            OSError,
            json.JSONDecodeError,
        ):
            pass

        return []

    def _save_long(self):

        path = self._storage_path()

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        temporary = path.with_suffix(
            ".tmp"
        )

        with temporary.open(
            "w",
            encoding="utf-8",
        ) as file:

            json.dump(
                self.long,
                file,
                indent=2,
                ensure_ascii=False,
            )

        temporary.chmod(0o600)
        temporary.replace(path)

    # ==================================================
    # CONVERSATION MEMORY
    # ==================================================

    def add_turn(
        self,
        user,
        assistant,
    ):

        turn = {
            "user": str(user).strip(),
            "assistant": str(assistant).strip(),
        }

        self.very_short.append(turn)
        self.short.append(turn)

    # ==================================================
    # LONG MEMORY
    # ==================================================

    def remember(
        self,
        text,
        category="general",
    ):

        text = str(text).strip()

        if not text:
            return False

        from core.integration.security import contains_secret_or_unsafe
        unsafe, reason = contains_secret_or_unsafe(text)
        if unsafe:
            raise PermissionError(f"Refused to store sensitive/unsafe memory: {reason}")

        normalized = self._normalize(text)

        for item in self.long:

            existing = self._normalize(
                item.get("text", "")
            )

            if existing == normalized:
                return False

        self.long.append(
            {
                "text": text,
                "category": str(category),
            }
        )

        self._save_long()

        return True

    def forget(self, query):

        query = str(query).strip().lower()

        if not query:
            return False

        original_length = len(
            self.long
        )

        self.long = [
            item
            for item in self.long
            if query not in item.get(
                "text",
                "",
            ).lower()
        ]

        changed = (
            len(self.long)
            != original_length
        )

        if changed:
            self._save_long()

        return changed

    def clear_long(self):

        self.long.clear()
        self._save_long()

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

    # ==================================================
    # INSPECTION
    # ==================================================

    def current(self):

        return {
            "very_short": list(
                self.very_short
            ),
            "short": list(
                self.short
            ),
            "long": list(
                self.long
            ),
        }

    def clear_session(self):

        self.very_short.clear()
        self.short.clear()

    # ==================================================
    # HELPERS
    # ==================================================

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


def test_memory():

    memory = Memory()

    # Session memory
    memory.add_turn(
        "I am building a swarm robot using ESP32.",
        "The ESP32 can handle the robot controller.",
    )

    memory.add_turn(
        "The robot uses LoRa for communication.",
        "LoRa can provide long-range communication.",
    )

    # Long-term memory
    memory.remember(
        "My swarm robot uses ESP32 and LoRa.",
        category="project",
    )

    print("===== MEMORY TEST =====")

    print("\nVery-short:")
    print(
        memory.current()["very_short"]
    )

    print("\nShort:")
    print(
        memory.current()["short"]
    )

    print("\nLong:")
    print(
        memory.current()["long"]
    )

    print("\nRetrieved:")
    print(
        memory.retrieve(
            "What communication hardware does my robot use?"
        )
    )

    print("\nLLM context:")
    print(
        memory.build_context(
            "What communication hardware does my robot use?"
        )
    )


if __name__ == "__main__":
    test_memory()
