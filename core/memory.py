import json
import logging
import re
from collections import deque
from pathlib import Path

from core.config import MEMORY_FILE

logger = logging.getLogger(__name__)
MEMORY_SCHEMA_VERSION = 1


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
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return list(data["entries"])

        except json.JSONDecodeError as exc:
            # Preserve corrupted memory file instead of silently overwriting it on next save
            bak_path = path.with_suffix(path.suffix + ".corrupt.bak")
            try:
                if not bak_path.exists():
                    path.replace(bak_path)
                    logger.warning("Preserved corrupt memory file to %s (%s)", bak_path, exc)
            except OSError:
                logger.warning("Failed reading corrupt memory file %s: %s", path, exc)
        except OSError as exc:
            logger.debug("Memory read skipped (%s): %s", path, exc)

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
        attr_prefix = ""
        m_attr = re.match(r"^(my\s+[a-z][a-z\s]{1,40}?\s+(?:is|are|called|named))\s+(.+)$", text, re.IGNORECASE)
        if m_attr:
            attr_prefix = self._normalize(m_attr.group(1))

        new_long: list[dict] = []
        updated_existing = False
        for item in self.long:
            existing = self._normalize(item.get("text", ""))
            if existing == normalized:
                return False
            if attr_prefix and existing.startswith(attr_prefix + " "):
                updated_existing = True
                continue
            new_long.append(item)

        if updated_existing:
            self.long = new_long

        self.long.append(
            {
                "text": text,
                "category": str(category),
            }
        )

        self._save_long()

        return True

    def apply_update(self, raw_text: str, category: str = "general") -> tuple[bool, bool]:
        """Update existing facts (e.g. 'change X from A to B') or fall back to remember().

        Returns (changed_or_saved, was_update).
        """
        clean = str(raw_text or "").strip()
        if not clean:
            return False, False
        clean_no_next = re.sub(r"\s+(?:and\s+)?next\s+turn,.*$", "", clean, flags=re.IGNORECASE).strip()
        if not clean_no_next:
            clean_no_next = clean
        # Handle "Set/Update my X to/is Y [and my Z to/is W]" cleanly as separate attribute facts
        clean_set = re.sub(r"^\s*(?:so(?:\s+that)?|that)\s+", "", clean_no_next, flags=re.IGNORECASE).strip()
        m_set_parts = re.findall(
            r"\b(?:(?:set|update|change|keep)\s+)?(?:my\s+)([a-z][a-z\s]{1,40}?)\s+(?:to|is)\s+([A-Za-z0-9_.\-+\"“” ]+?)(?=\s*(?:\band\b|\.|,|;|$))",
            clean_set,
            re.IGNORECASE,
        )
        if m_set_parts and re.match(r"^\s*(?:(?:set|change|update|so(?:\s+that)?)\s+)?my\b", clean_set, re.IGNORECASE):
            any_saved = False
            any_updated = False
            for subj_raw, val_raw in m_set_parts:
                subj = re.sub(r"\s+", " ", subj_raw).strip()
                val = val_raw.strip().strip("\"'“”")
                if not subj or not val:
                    continue
                had_attr = any(
                    self._normalize(it.get("text", "")).startswith(self._normalize(f"my {subj} is") + " ")
                    for it in self.long
                )
                saved = self.remember(f"my {subj} is {val}", category=category)
                any_saved = any_saved or saved
                any_updated = any_updated or had_attr
            if any_saved or any_updated:
                return any_saved, any_updated
        m_swap = re.search(
            r"(?:change|update|modify|replace|switch)\s+(?:my\s+)?(.+?)\s+from\s+(.+?)\s+to\s+([A-Za-z0-9_.\-+\" ]+?)(?:[.,;]|(?:\s+(?:and|while)\s+(?:keep|leave|confirm)\b)|$)",
            clean,
            re.IGNORECASE,
        )
        if m_swap:
            subj = re.sub(r"\s+", " ", m_swap.group(1)).strip()
            old_val = m_swap.group(2).strip().strip("\"'“”")
            new_val = m_swap.group(3).strip().strip("\"'“”")
            if old_val and new_val:
                left_b = r"\b" if old_val[0].isalnum() else ""
                right_b = r"\b" if old_val[-1].isalnum() else ""
                old_pat = re.compile(left_b + re.escape(old_val) + right_b, re.IGNORECASE)
                replaced_any = False
                for item in self.long:
                    t = str(item.get("text") or "")
                    if old_pat.search(t):
                        item["text"] = old_pat.sub(new_val, t)
                        replaced_any = True
                if replaced_any:
                    m_keep = re.search(
                        r"\b(?:keep|retain)\s+(?:my\s+)?(.+?)\s+as\s+[\"“']?([A-Za-z0-9_.\-+\" ]+?)[\"”']?(?:[.,;]|$)",
                        clean,
                        re.IGNORECASE,
                    )
                    if m_keep:
                        k_subj = re.sub(r"\s+", " ", m_keep.group(1)).strip()
                        k_val = m_keep.group(2).strip().strip("\"'“”")
                        if k_val and not any(k_val.lower() in str(it.get("text") or "").lower() for it in self.long):
                            self.remember(f"my {k_subj} is {k_val}", category=category)
                    self._save_long()
                    return True, True
                res_saved = self.remember(f"my {subj} is {new_val}", category=category)
                m_keep = re.search(
                    r"\b(?:keep|retain)\s+(?:my\s+)?(.+?)\s+as\s+[\"“']?([A-Za-z0-9_.\-+\" ]+?)[\"”']?(?:[.,;]|$)",
                    clean,
                    re.IGNORECASE,
                )
                if m_keep:
                    k_subj = re.sub(r"\s+", " ", m_keep.group(1)).strip()
                    k_val = m_keep.group(2).strip().strip("\"'“”")
                    if k_val and not any(k_val.lower() in str(it.get("text") or "").lower() for it in self.long):
                        self.remember(f"my {k_subj} is {k_val}", category=category)
                return res_saved, True
        return self.remember(clean, category=category), False

    def forget(self, query):

        query = str(query).strip().lower()

        if not query:
            return False

        changed = False
        remaining: list[dict] = []
        norm_q = re.sub(r"^(?:the|my|your|our|a|an)\s+", "", query).strip()
        q_tokens = [t for t in re.findall(r"[a-z0-9_]+", norm_q) if len(t) >= 3]
        for item in self.long:
            raw_t = str(item.get("text", ""))
            low_t = raw_t.lower()
            is_match = (query in low_t) or (bool(norm_q) and norm_q in low_t)
            if not is_match and len(q_tokens) >= 2:
                is_match = all(t in low_t for t in q_tokens)
            if not is_match:
                remaining.append(item)
                continue
            changed = True
            # If the entry is a compound sentence joined by ' and ', remove only the clause matching query
            clauses = re.split(r"\s+\band\b\s+", raw_t, flags=re.IGNORECASE)
            if len(clauses) > 1:
                kept = [
                    c.strip().rstrip(".")
                    for c in clauses
                    if c.strip()
                    and query not in c.lower()
                    and not (norm_q and norm_q in c.lower())
                    and not (len(q_tokens) >= 2 and all(t in c.lower() for t in q_tokens))
                ]
                if kept:
                    new_text = " and ".join(kept) + ("." if raw_t.rstrip().endswith(".") else "")
                    item = dict(item)
                    item["text"] = new_text
                    remaining.append(item)

        self.long = remaining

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
