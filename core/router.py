import re
from core.facts import get_direct_answer


class Router:

    def route(self, text: str):

        # Deterministic canonical facts: 0 LLM calls.
        direct_answer = get_direct_answer(text)
        if direct_answer:
            return "respond", {"text": direct_answer}




        text = text.strip()

        if not text:
            return "empty", None

        lower = text.lower()

        # ==================================================
        # FIXED RESPONSES
        # ==================================================

        greetings = {
            "hi",
            "hello",
            "hey",
            "hi baxx",
            "hello baxx",
            "hey baxx",
        }

        if lower in greetings:
            return "respond", {
                "text": "Hello! How can I help you?"
            }

        if lower in {
            "thanks",
            "thank you",
            "thanks baxx",
            "thank you baxx",
        }:
            return "respond", {
                "text": "You're welcome."
            }

        if lower in {
            "who are you",
            "who are you?",
            "what are you",
            "what are you?",
        }:
            return "respond", {
                "text": "I'm Baxx, your local AI assistant."
            }

        # ==================================================
        # TIME
        # ==================================================

        time_patterns = (
            r"\bwhat time is it\b",
            r"\bwhat's the time\b",
            r"\bcurrent time\b",
            r"\btell me the time\b",
            r"\btime now\b",
            r"\btime right now\b",
        )

        if any(
            re.search(pattern, lower)
            for pattern in time_patterns
        ):
            return "time", None

        # ==================================================
        # DATE
        # ==================================================

        date_patterns = (
            r"\bwhat(?:'s| is)? today's date\b",
            r"\bwhat(?:'s| is)? todays date\b",
            r"\bcurrent date\b",
            r"\bwhat date is it\b",
            r"\bwhat day is it\b",
        )

        if any(
            re.search(pattern, lower)
            for pattern in date_patterns
        ):
            return "date", None

        # ==================================================
        # ARITHMETIC
        # ==================================================

        expression = self._normalize_math(text)

        if self._is_math(expression):
            return "calculator", {
                "expression": expression
            }

        # ==================================================
        # UNKNOWN → LLM
        # ==================================================

        return "llm", None

    # ------------------------------------------------------
    # MATH NORMALIZATION
    # ------------------------------------------------------

    def _normalize_math(self, text: str) -> str:

        expression = text

        # Unicode operators
        replacements = {
            "×": "*",
            "✕": "*",
            "✖": "*",
            "÷": "/",
            "−": "-",
            "–": "-",
            "—": "-",
        }

        for old, new in replacements.items():
            expression = expression.replace(
                old,
                new,
            )

        # Natural-language operators
        replacements = (
            (r"\bmultiplied\s+by\b", "*"),
            (r"\bmultiply\s+by\b", "*"),
            (r"\btimes\b", "*"),
            (r"\bdivided\s+by\b", "/"),
            (r"\bdivide\s+by\b", "/"),
            (r"\bplus\b", "+"),
            (r"\bminus\b", "-"),
        )

        for pattern, replacement in replacements:
            expression = re.sub(
                pattern,
                replacement,
                expression,
                flags=re.IGNORECASE,
            )

        # Common calculation prefixes
        expression = re.sub(
            r"^\s*(calculate|compute|solve)\s+",
            "",
            expression,
            flags=re.IGNORECASE,
        )

        expression = re.sub(
            r"^\s*what(?:'s| is)\s+",
            "",
            expression,
            flags=re.IGNORECASE,
        )

        # Remove question mark and normalize spaces
        expression = expression.replace("?", "")
        expression = re.sub(
            r"\s+",
            " ",
            expression,
        ).strip()

        return expression

    def _is_math(self, expression: str) -> bool:

        if not re.search(r"\d", expression):
            return False

        if not re.search(
            r"[+\-*/]",
            expression,
        ):
            return False

        return bool(
            re.fullmatch(
                r"[0-9\s.+\-*/()]+",
                expression,
            )
        )


def test_router():

    router = Router()

    tests = [
        "hi",
        "what time is it",
        "what's today's date",
        "24÷4",
        "25 × 37",
        "100 − 25",
        "25 times 37",
        "calculate 125 multiplied by 5",
        "100 divided by 4",
        "what is an embedded system?",
        "tell me about ESP32",
    ]

    print("===== ROUTER TEST =====")

    for text in tests:
        route, data = router.route(text)
        print(
            f"{text!r:45} -> "
            f"{route:12} {data}"
        )


if __name__ == "__main__":
    test_router()
