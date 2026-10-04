import re

from hybrid_benchmark import classify


def norm(text):
    return " ".join(text.lower().strip().split())


def contains_any(s, phrases):
    return any(p in s for p in phrases)


def context_classify(router, text, previous_text="", previous_intent=None):
    s = norm(text)
    padded = f" {s} "

    # ======================================================
    # PRIORITY OVERRIDES
    # These resolve clear intent from the current utterance
    # before any inherited context or semantic routing.
    # ======================================================

    # Explicit factual questions.
    if re.fullmatch(
        r"what exactly does .+ do (here|there)\??",
        s,
    ):
        return "factual_question", "priority"

    if re.match(
        r"^what exactly is\b",
        s,
    ):
        return "factual_question", "priority"

    if re.match(
        r"^what does .+ mean\??$",
        s,
    ):
        return "factual_question", "priority"

    if re.match(
        r"^what does .+ stand for\??$",
        s,
    ):
        return "factual_question", "priority"

    if re.match(
        r"^define\b",
        s,
    ):
        return "factual_question", "priority"

    if re.match(
        r"^could you define\b",
        s,
    ):
        return "factual_question", "priority"

    # Explicit standalone explanation requests.
    # References to a previous part are handled separately first.
    if (
        previous_intent is not None
        and re.match(
            r"^(explain|could you explain|can you explain|"
            r"walk me through|could you walk me through)\b",
            s,
        )
        and any(
            phrase in s
            for phrase in (
                "the part",
                "that part",
                "this part",
                "the section",
                "that section",
                "this section",
                "the step",
                "that step",
                "this step",
                "the scheduling part",
            )
        )
    ):
        return "follow_up", "priority"

    if re.fullmatch(
        r"explain\s+.+",
        s,
    ):
        return "explanation", "priority"

    # Standalone "teach/help/walk me through" is explanation
    # unless it clearly points at a previous object.
    if (
        s.startswith("teach me ")
        or s.startswith("please teach me ")
        or s.startswith("help me understand ")
    ):
        return "explanation", "priority"

    # "Why does my code keep crashing?" is an underspecified
    # troubleshooting request, not a coding request.
    if (
        re.search(r"\bwhy does\b", s)
        and "code" in s
        and any(
            word in s
            for word in (
                "crash",
                "crashing",
                "fail",
                "failing",
                "not work",
                "doesn't work",
            )
        )
    ):
        return "unknown", "priority"

    # Explicit casual chat.
    if any(
        phrase in s
        for phrase in (
            "anything interesting",
            "something interesting",
            "something surprising",
            "something fun",
            "tell me something interesting",
        )
    ):
        return "general_chat", "priority"

    # Remove a previously mentioned preference/choice.
    if (
        previous_intent in {"memory_write", "memory_recall"}
        and re.search(
            r"\b(remove|delete|forget|erase|clear|wipe)\b",
            s,
        )
        and any(
            word in s
            for word in (
                "that",
                "it",
                "this",
                "preference",
                "choice",
                "board",
                "controller",
                "setting",
            )
        )
    ):
        return "memory_delete", "priority"

    # Coding task continuation:
    # "What about a reset input?" is a follow-up to coding,
    # not a request to start a completely new coding route.
    if (
        previous_intent == "coding"
        and re.fullmatch(r"what about .+\??", s)
        and any(
            token in s
            for token in (
                "input",
                "output",
                "reset",
                "parameter",
                "option",
                "feature",
                "part",
            )
        )
    ):
        return "follow_up", "priority"


    # ======================================================
    # 1. Explicit current intent has highest priority
    # ======================================================

    # Clarification
    if contains_any(
        s,
        (
            "i don't understand",
            "i dont understand",
            "i don't follow",
            "i dont follow",
            "i mean ",
            "what do you mean",
            "can you clarify",
            "please clarify",
            "what were you referring to",
            "what are you referring to",
            "what was that referring to",
            "which part are you referring to",
        ),
    ):
        return "clarification", "context-explicit"

    # Comparison
    if re.search(
        r"\b(compare|contrast|versus|vs\.?|side by side|tradeoffs?)\b",
        s,
    ):
        return "comparison", "context-explicit"

    if "how is " in s and " different from " in s:
        return "comparison", "context-explicit"

    if (
        "which one" in s
        and any(
            word in s
            for word in (
                "better",
                "faster",
                "slower",
                "cheaper",
                "lower",
                "higher",
                "smaller",
                "larger",
                "less",
                "more",
            )
        )
    ):
        return "comparison", "context-explicit"

    # Explicit factual questions
    if re.match(
        r"^(what is|what exactly is|"
        r"what does .+ mean|"
        r"what does .+ stand for|"
        r"what does .+ do|"
        r"define\b|"
        r"could you define\b|"
        r"can you tell me what .+ is)\b",
        s,
    ):
        return "factual_question", "context-explicit"

    if re.match(r"^why would i use\b", s):
        return "factual_question", "context-explicit"

    if re.match(r"^what happens if\b", s):
        return "factual_question", "context-explicit"

    # Explicit explanation with no unresolved reference.
    explicit_explanation = (
        s.startswith("explain ")
        or s.startswith("could you explain ")
        or s.startswith("can you explain ")
        or s.startswith("teach me ")
        or s.startswith("please teach me ")
        or s.startswith("help me understand ")
        or s.startswith("walk me through ")
        or s.startswith("could you walk me through ")
    )

    # "Could you explain CAN arbitration?" is a standalone explanation.
    if explicit_explanation and previous_intent is None:
        return "explanation", "context-explicit"

    # "Please teach me how it works" is still an explanation request.
    # The user asks to learn, not merely to continue.
    if (
        s.startswith("teach me ")
        or s.startswith("please teach me ")
        or s.startswith("help me understand ")
    ):
        return "explanation", "context-explicit"

    # ======================================================
    # 2. Context-dependent intent
    # ======================================================

    if previous_intent is not None:

        # --------------------------------------------------
        # Memory deletion referring to a previously saved fact
        # --------------------------------------------------
        if (
            previous_intent == "memory_write"
            and re.search(
                r"\b(remove|delete|forget|erase|clear|wipe)\b",
                s,
            )
            and (
                "that" in s
                or "it" in s
                or "this" in s
                or "preference" in s
                or "saved" in s
                or "memory" in s
                or "detail" in s
            )
        ):
            return "memory_delete", "context-inherit"

        # --------------------------------------------------
        # Repeat the previous task with a new subject
        # --------------------------------------------------
        if contains_any(
            s,
            (
                "do the same",
                "do that again",
                "same for",
                "same thing for",
                "do one for",
                "make it ",
            ),
        ):
            return previous_intent, "context-inherit"

        # --------------------------------------------------
        # "what about X?"
        # --------------------------------------------------
        if re.fullmatch(r"what about .+[?.]?", s):
            if previous_intent in {
                "coding",
                "search_request",
                "device_action",
                "calculation",
                "date_time",
            }:
                return previous_intent, "context-inherit"

            if contains_any(
                s,
                (
                    "the other",
                    "the second",
                    "the other part",
                ),
            ):
                return "follow_up", "context-inherit"

            return "factual_question", "context-new-topic"

        # --------------------------------------------------
        # Strong follow-up references
        # --------------------------------------------------
        if contains_any(
            s,
            (
                "tell me more",
                "go deeper",
                "expand on",
                "expand on what",
                "explain that part",
                "explain this part",
                "explain the part",
                "continue from",
                "continue your",
                "elaborate on",
                "walk me through it",
                "could you walk me through it",
                "can you walk me through it",
                "can you explain how it",
                "could you explain how it",
                "what you just said",
            ),
        ):
            return "follow_up", "context-reference"

        # "Explain the scheduling part" / similar noun reference.
        if (
            explicit_explanation
            and any(
                token in s
                for token in (
                    "the part",
                    "that part",
                    "this part",
                    "that section",
                    "this section",
                )
            )
        ):
            return "follow_up", "context-reference"

        # --------------------------------------------------
        # Pronoun-based factual question should still be
        # treated as a new question when it clearly asks
        # about a concrete property/action.
        # --------------------------------------------------
        if re.match(
            r"^what exactly does .+ do (here|there)?$",
            s,
        ):
            return "factual_question", "context-explicit"

    # ======================================================
    # 3. Clearly underspecified problem statements
    # ======================================================

    if any(
        phrase in s
        for phrase in (
            "is not moving",
            "isn't moving",
            "not working",
            "isn't working",
            "doesn't work",
            "does not work",
            "won't start",
            "will not start",
        )
    ):
        if not any(
            action in s
            for action in (
                "write code",
                "generate code",
                "implement",
                "calculate",
                "search",
                "find",
            )
        ):
            return "unknown", "context-safe"

    # ======================================================
    # 4. Normal hybrid classifier
    # ======================================================

    predicted, source = classify(router, text)
    return predicted, source
