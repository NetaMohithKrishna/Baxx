from __future__ import annotations
from difflib import SequenceMatcher

import re
from dataclasses import dataclass

from knowledge_storm.lm import LitellmModel
from knowledge_storm.storm_wiki.modules.knowledge_curation import (
    WikiWriter,
)
from knowledge_storm.storm_wiki.modules.persona_generator import (
    StormPersonaGenerator,
)


DEFAULT_MODEL = "openai/baxx-local-qwen2.5-7b"
DEFAULT_API_BASE = "http://127.0.0.1:8080/v1"


@dataclass(frozen=True)
class DeepResearchPlan:
    topic: str
    personas: tuple[str, ...]
    questions: tuple[str, ...]

QUESTION_FOCI = (
    "Focus on the basic end-to-end mechanism and the main stages.",
    "Focus on internal implementation details, algorithms, parameters, and source-level behavior.",
    "Focus on practical runtime behavior, CLI controls, and what users observe when memory is insufficient.",
    "Focus on edge cases, limitations, failure modes, and trade-offs.",
)

QUESTION_REQUIRED_TERMS = (
    (
        "stage", "stages", "step", "steps",
        "process", "workflow", "overall",
    ),
    (
        "internal", "implementation", "algorithm",
        "algorithms", "parameter", "parameters",
        "function", "functions", "source",
        "mechanism", "mechanisms",
    ),
    (
        "runtime", "user", "users", "cli",
        "command", "commands", "observe",
        "observed", "experience", "memory",
        "vram", "offload", "offloading",
    ),
    (
        "limitation", "limitations", "edge",
        "failure", "fail", "insufficient",
        "trade-off", "tradeoffs", "oom",
        "constraint", "constraints",
    ),
)

QUESTION_FALLBACKS = (
    "What are the main stages and overall workflow involved in {topic}?",
    "Which internal algorithms, parameters, components, and source-level mechanisms are used in {topic}?",
    "What runtime controls, observable behavior, and practical operating considerations matter for {topic}?",
    "What limitations, failure modes, edge cases, and trade-offs matter for {topic}?",
)
FOCUS_ANCHORS = (
    frozenset({
        "stage", "stages", "workflow", "process",
        "setup", "overall", "main",
    }),
    frozenset({
        "algorithm", "algorithms", "parameter", "parameters",
        "component", "components", "source", "implementation",
        "internal", "function", "functions",
    }),
    frozenset({
        "runtime", "cli", "command", "control", "controls",
        "behavior", "observable", "operating", "operation",
    }),
    frozenset({
        "limitation", "limitations", "failure", "failures",
        "edge", "trade", "trade-off", "trade-offs",
        "constraint", "constraints", "error", "risk",
    }),
)



class StormResearchPlanner:
    """
    Lightweight STORM planner for Baxx deep research.

    STORM is used only to generate perspectives and focused questions.
    Baxx remains responsible for search, retrieval, verification, and
    final grounded synthesis.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_base: str = DEFAULT_API_BASE,
        max_tokens: int = 256,
        max_personas: int = 3,
    ):
        self.max_personas = max_personas

        self.engine = LitellmModel(
            model=model,
            api_key="sk-no-key-required",
            api_base=api_base,
            temperature=0.0,
            max_tokens=max_tokens,
            cache=False,
        )

        self.persona_generator = StormPersonaGenerator(
            engine=self.engine,
        )

        self.wiki_writer = WikiWriter(
            engine=self.engine,
        )

    @staticmethod
    def _clean_question(
        question: str,
    ) -> str:
        question = str(question).strip()

        question = re.sub(
            r"^\s*(?:[-*•]|\d+[.)])\s*",
            "",
            question,
        )

        return question.strip()

    @staticmethod
    def _is_useful_question(
        question: str,
    ) -> bool:
        if not question:
            return False

        lowered = question.lower()

        if lowered in {
            "thank you so much for your help!",
            "thank you so much for your help",
        }:
            return False

        if len(question) < 12:
            return False

        return "?" in question or len(question.split()) >= 5


    @staticmethod
    def _matches_focus(
        question: str,
        index: int,
    ) -> bool:
        if index >= len(QUESTION_REQUIRED_TERMS):
            return True

        lowered = question.lower()

        return any(
            term.lower() in lowered
            for term in QUESTION_REQUIRED_TERMS[index]
        )

    @staticmethod
    def _question_tokens(
        question: str,
        topic: str = "",
    ) -> set[str]:
        stopwords = {
            "the", "a", "an", "and", "or", "for", "to", "of",
            "in", "on", "with", "what", "which", "how", "does",
            "do", "are", "is", "can", "during", "when", "that",
            "this", "their", "into", "from", "by", "used", "use",
            "matter", "involved", "about",
        }

        normalized = question.lower()

        clean_topic = (
            topic.strip()
            .rstrip(" ?!.")
            .lower()
        )

        if clean_topic:
            normalized = normalized.replace(
                clean_topic,
                " ",
            )

        words = re.findall(
            r"[A-Za-z0-9_./-]{3,}",
            normalized,
        )

        return {
            word
            for word in words
            if word not in stopwords
        }

    @classmethod
    def _too_similar(
        cls,
        left: str,
        right: str,
        topic: str = "",
    ) -> bool:
        left_tokens = cls._question_tokens(
            left,
            topic,
        )
        right_tokens = cls._question_tokens(
            right,
            topic,
        )

        if not left_tokens or not right_tokens:
            return False

        overlap = len(
            left_tokens & right_tokens
        ) / len(
            left_tokens | right_tokens
        )

        sequence_similarity = SequenceMatcher(
            None,
            " ".join(sorted(left_tokens)),
            " ".join(sorted(right_tokens)),
        ).ratio()

        return (
            overlap >= 0.55
            or sequence_similarity >= 0.65
        )

    @classmethod
    def _enforce_focus(
        cls,
        questions: list[str],
        topic: str,
    ) -> list[str]:
        enforced = []

        target_count = min(
            len(QUESTION_FALLBACKS),
            max(len(questions), 4),
        )

        clean_topic = (
            topic.strip()
            .rstrip(" ?!.")
        )

        fallbacks = tuple(
            template.format(
                topic=clean_topic,
            )
            for template in QUESTION_FALLBACKS
        )

        for index in range(target_count):
            if index < len(questions):
                question = questions[index]
            else:
                question = fallbacks[index]

            tokens = cls._question_tokens(
                question,
                topic,
            )

            has_role_focus = bool(
                tokens & FOCUS_ANCHORS[index]
            )

            if not has_role_focus:
                question = fallbacks[index]

            if any(
                cls._too_similar(
                    question,
                    previous,
                    topic,
                )
                for previous in enforced
            ):
                question = fallbacks[index]

            if not any(
                cls._too_similar(
                    question,
                    previous,
                    topic,
                )
                for previous in enforced
            ):
                enforced.append(question)

        return enforced

    def plan(
        self,
        topic: str,
        max_personas: int | None = None,
    ) -> DeepResearchPlan:

        topic = topic.strip()

        if not topic:
            raise ValueError(
                "Deep research topic cannot be empty."
            )

        persona_count = (
            max_personas
            if max_personas is not None
            else self.max_personas
        )

        persona_count = max(
            1,
            min(persona_count, 8),
        )

        personas = self.persona_generator.generate_persona(
            topic=topic,
            max_num_persona=persona_count,
        )

        selected_personas = tuple(
            personas[: persona_count + 1]
        )

        questions = []

        # One focused question per STORM perspective.
        #
        # We intentionally start each perspective with an empty dialogue
        # history. Baxx will answer/research these questions itself.
        for index, persona in enumerate(
            selected_personas
        ):

            focus = QUESTION_FOCI[
                index % len(QUESTION_FOCI)
            ]

            result = self.wiki_writer.forward(
                topic=topic,
                persona=(
                    f"{persona}\n\n"
                    f"Research focus: {focus}"
                ),
                dialogue_turns=[],
            )

            question = self._clean_question(
                result.question
            )

            if not self._is_useful_question(
                question
            ):
                continue

            if question in questions:
                continue

            questions.append(question)

        questions = self._enforce_focus(
            questions,
            topic,
        )

        return DeepResearchPlan(
            topic=topic,
            personas=selected_personas,
            questions=tuple(questions),
        )

if __name__ == "__main__":
    import json
    import sys

    try:
        payload = json.loads(
            sys.stdin.read()
        )

        planner = StormResearchPlanner(
            model=payload.get(
                "model",
                DEFAULT_MODEL,
            ),
            api_base=payload.get(
                "api_base",
                DEFAULT_API_BASE,
            ),
            max_tokens=int(
                payload.get(
                    "max_tokens",
                    256,
                )
            ),
            max_personas=int(
                payload.get(
                    "max_personas",
                    3,
                )
            ),
        )

        plan = planner.plan(
            topic=payload["topic"],
            max_personas=int(
                payload.get(
                    "max_personas",
                    3,
                )
            ),
        )

        print(
            json.dumps(
                {
                    "ok": True,
                    "topic": plan.topic,
                    "personas": list(
                        plan.personas
                    ),
                    "questions": list(
                        plan.questions
                    ),
                },
                ensure_ascii=False,
            )
        )

    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": str(exc),
                },
                ensure_ascii=False,
            )
        )

        raise
