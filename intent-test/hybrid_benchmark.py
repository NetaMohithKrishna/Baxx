import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark import ROUTE_SEEDS
from semantic_router import Route, SemanticRouter
from semantic_router.encoders import FastEmbedEncoder


BASE = Path(__file__).resolve().parent.parent
TRAIN_FILE = BASE / "intent" / "cases.jsonl"
UNSEEN_FILE = BASE / "intent" / "unseen_cases.jsonl"


# ==========================================================
# Dataset
# ==========================================================

def load_cases(path):
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


# ==========================================================
# High-confidence deterministic signals
# ==========================================================

def normalize(text):
    return " ".join(text.lower().strip().split())


def hard_intent(text):
    s = normalize(text)

    # ------------------------------------------------------
    # Greeting / thanks
    # ------------------------------------------------------
    if re.fullmatch(
        r"(hi|hello|hey)( baxx)?[!.?]?",
        s,
    ):
        return "greeting"

    if (
        re.search(r"\bthanks\b|\bthank you\b", s)
        or "much appreciated" in s
        or "i appreciate" in s
    ):
        return "thanks"

    # ------------------------------------------------------
    # Calculation
    # ------------------------------------------------------
    if re.search(
        r"\b(calculate|compute|solve|work out)\b",
        s,
    ) and re.search(r"\d", s):
        return "calculation"

    if re.fullmatch(
        r"[\d\s()+\-*/%.×÷]+",
        s,
    ):
        return "calculation"

    if re.search(
        r"\b\d+\s*(times|plus|minus|divided by|multiplied by)\s*\d+\b",
        s,
    ):
        return "calculation"

    # ------------------------------------------------------
    # Date / time
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "what time",
            "current time",
            "clock showing",
            "what date",
            "today's date",
            "what day is today",
            "current date",
            "day and date",
        )
    ):
        return "date_time"

    # ------------------------------------------------------
    # Memory DELETE
    # ------------------------------------------------------
    if (
        re.search(
            r"\b(forget|delete|erase|remove|clear|wipe)\b",
            s,
        )
        and (
            "memory" in s
            or "remember" in s
            or "saved" in s
            or "stored" in s
            or "what i told you" in s
            or "what you remembered" in s
            or "the fact" in s
            or "the information" in s
        )
    ):
        return "memory_delete"

    if any(
        phrase in s
        for phrase in (
            "don't want that fact remembered",
            "do not want that fact remembered",
            "no longer want that remembered",
            "don't want this remembered",
            "do not want this remembered",
        )
    ):
        return "memory_delete"

    # ------------------------------------------------------
    # Memory RECALL must come before memory WRITE because
    # phrases such as "do you remember my..." contain
    # the word "remember" but ask for retrieval.
    # ------------------------------------------------------
    if (
        re.search(r"\b(do you remember|can you remember|remind me)\b", s)
        and not re.search(
            r"\b(remember that|save|store|retain|keep in memory)\b",
            s,
        )
    ):
        return "memory_recall"

    # ------------------------------------------------------
    # Memory WRITE
    # ------------------------------------------------------
    if (
        re.search(
            r"\b(remember|save|store|retain|keep|note|add)\b",
            s,
        )
        and any(
            phrase in s
            for phrase in (
                "memory",
                "for later",
                "this fact",
                "this information",
                "make a note",
                "add this fact",
                "add this to my memory",
                "remember that",
                "save this",
                "store this",
                "keep in memory",
                "keep in my memory",
            )
        )
    ):
        return "memory_write"

    if re.search(
        r"\b(save|store|remember|keep)\b.+\bmy\b.+\bas\b",
        s,
    ):
        return "memory_write"

    if any(
        phrase in s
        for phrase in (
            "keep in memory that",
            "save my preferred",
            "save my ",
            "store my ",
            "remember my ",
        )
    ):
        return "memory_write"

    # ------------------------------------------------------
    # Memory RECALL
    # ------------------------------------------------------
    if (
        "remind me" in s
        and any(
            word in s
            for word in (
                "what",
                "which",
                "how",
                "where",
            )
        )
    ):
        return "memory_recall"

    if (
        "remember" in s
        and any(
            phrase in s
            for phrase in (
                "what did i",
                "what do you remember",
                "do you remember",
            )
        )
    ):
        return "memory_recall"

    # ------------------------------------------------------
    # Search
    # ------------------------------------------------------
    if re.search(
        r"\b(search|find|look up|lookup|browse|google)\b",
        s,
    ):
        return "search_request"

    if any(
        phrase in s
        for phrase in (
            "search the web",
            "search online",
            "on the internet",
            "find recent papers",
            "find documentation",
            "find the official",
            "look for recent research",
        )
    ):
        return "search_request"

    # ------------------------------------------------------
    # Coding
    # ------------------------------------------------------
    coding_action = re.search(
        r"\b("
        r"write|generate|implement|program|code|"
        r"create.*code|show.*code|"
        r"configure.*(?:in|using|with)|"
        r"how would i code|how do i implement"
        r")\b",
        s,
    )

    coding_tech = re.search(
        r"\b("
        r"python|c\+\+|c|verilog|vhdl|"
        r"code|source code|program|script|"
        r"uart.*code|spi.*code|driver|"
        r"peripheral driver"
        r")\b",
        s,
    )

    if coding_action and coding_tech:
        return "coding"

    # ------------------------------------------------------
    # Device action
    # ------------------------------------------------------
    if re.search(
        r"\b("
        r"turn on|turn off|switch on|switch off|"
        r"set the .* to|set .* speed|"
        r"control the |read the .* sensor|"
        r"activate|deactivate"
        r")\b",
        s,
    ):
        return "device_action"

    # ------------------------------------------------------
    # Strong semantic categories:
    # factual question
    # explanation
    # comparison
    # ------------------------------------------------------
    if re.match(
        r"^(what is|what exactly is|what does .* mean|"
        r"what does .* stand for|define\b)",
        s,
    ):
        return "factual_question"

    if any(
        phrase in s
        for phrase in (
            "teach me",
            "teach me the basics",
            "help me understand",
            "walk me through",
            "explain how",
            "show me how",
            "break down how",
        )
    ):
        return "explanation"

    if re.search(
        r"\b(compare|comparison|contrast|versus|vs\.?|"
        r"side by side|tradeoffs?)\b",
        s,
    ):
        return "comparison"

    # ------------------------------------------------------
    # Clarification phrases with "referring to" are not
    # automatically follow-ups.
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "what were you referring to",
            "what are you referring to",
            "what was that referring to",
            "what exactly are you referring to",
            "can you explain what you were referring to",
        )
    ):
        return "clarification"

    # ------------------------------------------------------
    # Follow-up
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "tell me more about",
            "go deeper into",
            "expand on",
            "expand on what",
            "continue from",
            "continue your",
            "what about the other",
            "what about the second",
            "tell me more",
        )
    ):
        return "follow_up"

    # ------------------------------------------------------
    # Clarification
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "what do you mean",
            "can you clarify",
            "please clarify",
            "what exactly did you mean",
            "which thing are you talking about",
            "make your previous answer clearer",
            "i didn't understand",
            "what were you referring to",
            "what are you referring to",
            "what was that referring to",
        )
    ):
        return "clarification"

    # ------------------------------------------------------
    # Clearly vague / underspecified actions
    # ------------------------------------------------------
    if (
        any(
            phrase in s
            for phrase in (
                "somehow",
                "do whatever",
                "make it better somehow",
                "handle the issue from before",
                "handle that",
                "fix the previous thing",
                "deal with that",
            )
        )
        and not any(
            explicit in s
            for explicit in (
                "code",
                "motor",
                "led",
                "sensor",
                "search",
                "calculate",
            )
        )
    ):
        return "unknown"

    return None


# ==========================================================
# Semantic Router fallback
# ==========================================================

def build_router():
    routes = [
        Route(
            name=name,
            utterances=utterances,
        )
        for name, utterances in ROUTE_SEEDS.items()
    ]

    encoder = FastEmbedEncoder()

    return SemanticRouter(
        encoder=encoder,
        routes=routes,
        auto_sync="local",
    )


def classify(router, text):
    hard = hard_intent(text)

    if hard is not None:
        return hard, "hard"

    result = router(text)

    if result is None:
        return "unknown", "semantic"

    return result.name, "semantic"


def evaluate(router, cases):
    correct = 0
    wrong_cases = []
    hard_count = 0
    semantic_count = 0
    total_time = 0.0

    for case in cases:
        start = time.perf_counter()

        predicted, source = classify(
            router,
            case["text"],
        )

        elapsed = (
            time.perf_counter() - start
        ) * 1000

        total_time += elapsed

        if source == "hard":
            hard_count += 1
        else:
            semantic_count += 1

        if predicted == case["intent"]:
            correct += 1
        else:
            wrong_cases.append(
                (
                    case,
                    predicted,
                    source,
                    elapsed,
                )
            )

    accuracy = (
        correct / len(cases) * 100
        if cases else 0
    )

    avg_latency = (
        total_time / len(cases)
        if cases else 0
    )

    return {
        "total": len(cases),
        "correct": correct,
        "accuracy": accuracy,
        "avg_latency": avg_latency,
        "hard": hard_count,
        "semantic": semantic_count,
        "wrong": wrong_cases,
    }


def print_result(name, result):
    print()
    print("================================")
    print(name)
    print("================================")
    print(f"Total           : {result['total']}")
    print(f"Correct         : {result['correct']}")
    print(f"Accuracy        : {result['accuracy']:.2f}%")
    print(f"Hard rules      : {result['hard']}")
    print(f"Semantic Router : {result['semantic']}")
    print(f"Average latency : {result['avg_latency']:.2f} ms")

    if result["wrong"]:
        print()
        print("WRONG CASES")
        print("--------------------------------")

        for case, predicted, source, latency in result["wrong"]:
            print(
                f"{case['id']}: "
                f"{case['text']!r} "
                f"expected={case['intent']} "
                f"got={predicted} "
                f"source={source} "
                f"{latency:.2f} ms"
            )


def main():
    train = load_cases(TRAIN_FILE)
    unseen = load_cases(UNSEEN_FILE)

    print("================================")
    print("Hybrid Intent Engine")
    print("================================")
    print("Loading Semantic Router...")

    router = build_router()

    train_result = evaluate(router, train)
    unseen_result = evaluate(router, unseen)

    print_result(
        "TRAINING SET",
        train_result,
    )

    print_result(
        "UNSEEN SET",
        unseen_result,
    )


if __name__ == "__main__":
    main()
