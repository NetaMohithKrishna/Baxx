"""STORM-style research planner, in-process.

Generates diverse personas and research questions via the local LLM.
Same DeepResearchPlan contract as the previous subprocess version.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)


DEFAULT_MODEL = "baxx-local-qwen2.5-7b"
DEFAULT_API_BASE = ""


@dataclass(frozen=True)
class DeepResearchPlan:
    topic: str
    personas: tuple[str, ...]
    questions: tuple[str, ...]


# Lines that are clearly instruction echoes rather than content.
_INSTRUCTION_PREFIXES = (
    "use ", "end ", "each ", "separate ", "output ", "format ",
    "only ", "must ", "ensure ", "one per ", "list ", "reply ",
    "no ", "don't ", "do not ",
    "here ", "sure ", "certainly ", "below ", "the following ",
    "i have ", "i've ", "these are ", "certainly",
)

# Words that, if 2+ appear in a candidate, mark it as an instruction line.
_INSTRUCTION_WORDS = frozenset({
    "use", "end", "each", "separate", "output", "format", "only",
    "must", "ensure", "exactly", "shown", "reply", "no", "line",
    "prefix", "numbering", "bullets", "comma",
})


class StormResearchPlanner:
    """In-process research planner. Interface compatible with the old
    subprocess version but uses core.llm.LLM directly.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_base: str = DEFAULT_API_BASE,
        max_tokens: int = 256,
        max_personas: int = 3,
        python_executable: str | None = None,
    ):
        self.model = model
        self.api_base = api_base
        self.max_tokens = max_tokens
        self.max_personas = max_personas
        self._llm = None

    def _get_llm(self):
        if self._llm is None:
            from core.llm import LLM
            self._llm = LLM()
        return self._llm

    # ------------------------------------------------------------------

    def plan(
        self,
        topic: str,
        max_personas: int | None = None,
    ) -> DeepResearchPlan:
        topic = topic.strip()
        if not topic:
            raise ValueError("Deep research topic cannot be empty.")

        persona_count = (
            max_personas
            if max_personas is not None
            else self.max_personas
        )
        persona_count = max(1, min(persona_count, 8))

        llm = self._get_llm()

        personas = self._generate_personas(topic, persona_count, llm)
        if not personas:
            raise RuntimeError(
                f"Planner could not generate personas for topic {topic!r}."
            )

        questions = self._generate_questions(topic, personas, llm)
        if not questions:
            raise RuntimeError(
                f"Planner could not generate research questions for "
                f"topic {topic!r}."
            )

        return DeepResearchPlan(
            topic=topic,
            personas=tuple(personas),
            questions=tuple(questions),
        )

    # ------------------------------------------------------------------
    # Persona generation
    # ------------------------------------------------------------------

    def _generate_personas(self, topic, count, llm):
        # Short, anchored prompt. The "Expert titles:" suffix forces the
        # model to CONTINUE with titles rather than echoing more rules.
        prompt = (
            f"Research topic: {topic}\n"
            f"\n"
            f"Name {count} expert job titles relevant to this exact topic.\n"
            f"Example format:\n"
            f"Industry journalist\n"
            f"Systems analyst\n"
            f"Independent researcher\n"
            f"\n"
            f"Expert titles:\n"
        )
        raw = llm.generate(prompt, max_tokens=200)
        return self._parse_lines(raw, max_items=count, want_question=False)

    # ------------------------------------------------------------------
    # Question generation
    # ------------------------------------------------------------------

    def _generate_questions(self, topic, personas, llm):
        persona_block = "\n".join(f"- {p}" for p in personas)
        prompt = (
            f"Topic: {topic}\n"
            f"\n"
            f"Experts:\n{persona_block}\n"
            f"\n"
            f"Write one concise search question (under 14 words, no role preamble like 'As an engineer') from each expert's "
            f"perspective staying faithful to the exact topic (including any news/recency intent).\n"
            f"Each line is one question ending with a question mark.\n"
            f"\n"
            f"Questions:\n"
        )
        raw = llm.generate(prompt, max_tokens=400)
        return self._parse_lines(
            raw, max_items=len(personas), want_question=True,
        )

    # ------------------------------------------------------------------
    # Line parsing (stricter: rejects instruction-echo lines)
    # ------------------------------------------------------------------

    @staticmethod
    def _looks_like_instruction(line: str) -> bool:
        """Detect prompt-instruction echoes like
        'Use exact case as shown.' or 'End each line with ?'.
        """
        lower = line.lower()

        # Prefix check
        for prefix in _INSTRUCTION_PREFIXES:
            if lower.startswith(prefix):
                return True

        # Word-density check: 2+ instruction-y words means echo
        words = set(re.findall(r"[a-z]+", lower))
        instruction_hits = words & _INSTRUCTION_WORDS
        if len(instruction_hits) >= 2:
            return True

        return False

    @classmethod
    def _parse_lines(
        cls,
        text: str,
        max_items: int,
        want_question: bool,
    ) -> list[str]:
        out: list[str] = []

        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue

            # Strip leading numbering and bullets
            line = re.sub(r"^[\d\.\)\-\*\u2022\s]+", "", line).strip()
            if not line:
                continue

            # Too short or too long
            if len(line) < 8 or len(line) > 200:
                continue

            # Instruction echo?
            if cls._looks_like_instruction(line):
                continue

            if want_question:
                # Must END with '?' (not just contain it in quotes)
                if not line.rstrip().endswith("?"):
                    continue
                # Reject questions that are too short
                if len(line) < 12:
                    continue
                # Reject if it's mostly a quoted instruction
                if "'?'" in line or '"?"' in line:
                    continue
            else:
                # Personas: must NOT end with '?' or period-with-quote
                if line.rstrip().endswith("?"):
                    continue
                # Reject if it looks like a complete sentence
                # (personas are short role titles)
                if len(line.split()) > 10:
                    continue

            out.append(line)
            if len(out) >= max_items:
                break

        return out
