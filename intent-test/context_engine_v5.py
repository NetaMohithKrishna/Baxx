import re

from context_engine_v3 import context_classify as v3_context_classify


def norm(text):
    return " ".join(text.lower().strip().split())


def contains_any(text, phrases):
    return any(p in text for p in phrases)


def classify_v5(router, text, previous_text="", previous_intent=None):
    s = norm(text)

    # ======================================================
    # 1. Arithmetic must win over "what is..."
    # ======================================================
    if re.search(
        r"\b\d+\s*(plus|minus|times|multiplied by|divided by|modulo|%)\s*\d+\b",
        s,
    ):
        return "calculation", "v5-hard"

    # ======================================================
    # 2. High-confidence factual forms
    # ======================================================
    if (
        re.match(r"^what exactly does .+ do\b", s)
        or re.match(r"^what does .+ accomplish\b", s)
        or re.match(r"^what is .+ exactly\b", s)
        or re.match(r"^what is a\b", s)
        or re.match(r"^what is an\b", s)
    ):
        return "factual_question", "v5-hard"

    if re.match(
        r"^what does .+ mean\??$|^what does .+ stand for\??$",
        s,
    ):
        return "factual_question", "v5-hard"

    # "How do I configure X?" in this taxonomy is a conceptual
    # question unless the user explicitly asks for code.
    if (
        re.match(r"^how do i configure\b", s)
        and not contains_any(
            s,
            (
                "code",
                "program",
                "implement",
                "write",
                "generate",
                "script",
            ),
        )
    ):
        return "factual_question", "v5-hard"

    # ======================================================
    # 3. Explanation cues
    # ======================================================
    if contains_any(
        s,
        (
            "break down",
            "walk me through",
            "teach me",
            "help me understand",
            "explain how",
            "explain the basics",
        ),
    ):
        # If the wording clearly references a previous topic,
        # it is a follow-up rather than a brand-new explanation.
        if previous_intent is not None and contains_any(
            s,
            (
                "that",
                "this",
                "it",
                "the part",
                "the timing",
                "the behavior",
                "the scheduling",
            ),
        ):
            return "follow_up", "v5-context"

        return "explanation", "v5-hard"

    # ======================================================
    # 4. Strong memory RECALL cues
    #    Recall language must always outrank generic
    #    remember/save/store wording.
    # ======================================================
    if (
        re.match(
            r"^(what do you remember|"
            r"what did you save|"
            r"what did you store|"
            r"what did you keep|"
            r"what did you record|"
            r"what did you retain|"
            r"what did i tell you|"
            r"what did i save|"
            r"what did i store|"
            r"what did i keep|"
            r"what did i record|"
            r"what did i retain|"
            r"what information did you save|"
            r"what information did you store|"
            r"which information did you save|"
            r"which information did you store|"
            r"remind me what|"
            r"do you remember what)\b",
            s,
        )
        or (
            "what do you still remember" in s
        )
    ):
        return "memory_recall", "v5-memory-recall"

    if (
        re.search(
            r"\b("
            r"remind me"
            r"|do you remember"
            r"|what do you remember"
            r"|what did i"
            r"|which .* did i"
            r"|what .* did i"
            r"|what .* did you save"
            r"|what .* did you remember"
            r"|what .* did you store"
            r"|what .* did i give you"
            r")\b",
            s,
        )
    ):
        return "memory_recall", "v5-hard"

    # ======================================================
    # 5. Strong memory WRITE cues
    # ======================================================
    if re.search(
        r"\b(remember|save|store|retain|keep|record|note)\b",
        s,
    ):
        if (
            "forget" not in s
            and "delete" not in s
            and "remove" not in s
            and "erase" not in s
        ):
            return "memory_write", "v5-hard"

    # ======================================================
    # 6. Strong memory DELETE cues
    # ======================================================
    if re.search(
        r"\b(forget|delete|remove|erase|wipe|clear)\b",
        s,
    ):
        if (
            "that" in s
            or "it" in s
            or "this" in s
            or "preference" in s
            or "saved" in s
            or "memory" in s
            or "stored" in s
            or "detail" in s
        ):
            return "memory_delete", "v5-hard"

    # ======================================================
    # 7. Coding actions
    # ======================================================
    if re.search(
        r"\b(implement|generate|write|program|create|code)\b",
        s,
    ):
        if contains_any(
            s,
            (
                "code",
                "c ",
                "c++",
                "python",
                "verilog",
                "vhdl",
                "driver",
                "example",
                "source",
                "program",
            ),
        ):
            return "coding", "v5-hard"

    # ======================================================
    # 8. Context inheritance for coding
    # ======================================================
    if previous_intent == "coding":
        if contains_any(
            s,
            (
                "do the same",
                "same for",
                "same thing for",
                "do one for",
                "now make one for",
                "make one for",
            ),
        ):
            return "coding", "v5-context"

        if re.fullmatch(r"what about .+\??", s):
            return "coding", "v5-context"

    # ======================================================
    # 9. Context inheritance for search
    # ======================================================
    if previous_intent == "search_request":
        if re.fullmatch(r"what about .+\??", s):
            return "search_request", "v5-context"

        if any(
            phrase in s
            for phrase in (
                "find some on",
                "look for some on",
                "search for some on",
                "also find",
                "also look for",
            )
        ):
            return "search_request", "v5-context"

    # ======================================================
    # 10. Topic-linked follow-ups
    # ======================================================
    if previous_intent is not None:

        # "How does X work?" can be a follow-up when X is
        # clearly connected to the previous user message.
        if (
            previous_intent in {
                "factual_question",
                "explanation",
                "comparison",
            }
            and re.match(
                r"^(how does|how do|why does|why do)\b",
                s,
            )
        ):
            previous_words = set(
                re.findall(r"\b[a-z0-9-]{4,}\b", previous_text.lower())
            )

            current_words = set(
                re.findall(r"\b[a-z0-9-]{4,}\b", s)
            )

            common = previous_words & current_words

            if common:
                return "follow_up", "v5-context"

        # "what about X?" is NOT automatically follow-up.
        # For ordinary knowledge questions it is a new factual
        # question unless the wording explicitly refers to a
        # previous part.
        if re.fullmatch(r"what about .+\??", s):
            if any(
                phrase in s
                for phrase in (
                    "the other",
                    "the second",
                    "the other part",
                    "that part",
                    "this part",
                )
            ):
                return "follow_up", "v5-context"

            if previous_intent == "comparison":
                return "factual_question", "v5-context"

            if previous_intent in {
                "factual_question",
                "explanation",
            }:
                return "factual_question", "v5-context"

        # Explicit referential follow-ups.
        if contains_any(
            s,
            (
                "could you unpack",
                "unpack the",
                "can you explain how it",
                "could you explain how it",
                "can you explain the",
                "could you explain the",
                "what are its",
                "why is that",
                "why does it",
                "what happens if",
                "go deeper",
                "tell me more",
                "expand on",
            ),
        ):
            return "follow_up", "v5-context"

    # ======================================================
    # 10. Vague troubleshooting stays unknown
    # ======================================================
    if (
        ("code" in s or "robot" in s or "system" in s)
        and contains_any(
            s,
            (
                "not moving",
                "not working",
                "isn't working",
                "doesn't work",
                "keeps crashing",
                "keep crashing",
                "fails",
                "failing",
            ),
        )
    ):
        return "unknown", "v5-safe"

    # ======================================================
    # 11. Fall back to proven v3 engine
    # ======================================================
    return v3_context_classify(
        router,
        text,
        previous_text,
        previous_intent,
    )
