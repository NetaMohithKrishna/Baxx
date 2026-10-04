import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hybrid_benchmark import build_router, classify


BASE = Path(__file__).resolve().parent.parent
CASES = BASE / "intent" / "context_cases.json"


def load_cases():
    with CASES.open("r", encoding="utf-8") as f:
        return json.load(f)


def context_classify(router, text, previous_text="", previous_intent=None):
    s = " ".join(text.lower().strip().split())

    # -----------------------------------------------------
    # Task inheritance: "do the same..." means repeat the
    # previous task with a new subject.
    # -----------------------------------------------------
    if (
        previous_intent is not None
        and (
            "do the same" in s
            or "same for" in s
            or "same thing for" in s
            or "do that again" in s
        )
    ):
        return previous_intent, "context-inherit"

    # -----------------------------------------------------
    # Genuine follow-up wording.
    # -----------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "tell me more",
            "go deeper",
            "expand on that",
            "expand on this",
            "explain that part",
            "explain this part",
            "explain what you were referring to",
            "continue from there",
            "continue from the previous",
        )
    ):
        return "follow_up", "context-hard"

    # -----------------------------------------------------
    # Task inheritance: "do the same..." means repeat the
    # previous task with a new subject.
    # -----------------------------------------------------
    if (
        previous_intent is not None
        and (
            "do the same" in s
            or "same for" in s
            or "same thing for" in s
            or "do that again" in s
        )
    ):
        return previous_intent, "context-inherit"

    # -----------------------------------------------------
    # Genuine follow-up wording.
    # -----------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "tell me more",
            "go deeper",
            "expand on that",
            "expand on this",
            "explain that part",
            "explain this part",
            "explain what you were referring to",
            "continue from there",
            "continue from the previous",
        )
    ):
        return "follow_up", "context-hard"

    # -----------------------------------------------------
    # Explicit explanation requests are deterministic.
    # -----------------------------------------------------
    if re.fullmatch(r"explain\s+.+[?.]?", s):
        return "explanation", "context-hard"

    if (
        s.startswith("can you explain ")
        or s.startswith("help me understand ")
        or s.startswith("teach me ")
        or s.startswith("walk me through ")
    ):
        return "explanation", "context-hard"

    # -----------------------------------------------------
    # "what about X?" normally starts a new factual question.
    # If the previous task was search/coding/device/calculation,
    # however, the user is often continuing that same operation.
    # -----------------------------------------------------
    if re.fullmatch(r"what about .+[?.]?", s):
        if previous_intent in {
            "search_request",
            "coding",
            "device_action",
            "calculation",
            "date_time",
        }:
            return previous_intent, "context-inherit"

        return "factual_question", "context-hard"

    # -----------------------------------------------------
    # Existing hybrid classifier for everything else.
    # -----------------------------------------------------
    return classify(router, text)


def context_hint(previous_user: str):
    if not previous_user:
        return ""

    return "Previous user topic: " + previous_user


def main():
    cases = load_cases()
    router = build_router()

    total = 0
    correct = 0
    wrong = []
    total_latency = 0.0

    print("================================")
    print("Baxx Context Intent Benchmark")
    print("================================")

    for case in cases:
        previous_user = ""
        previous_intent = None

        for index, turn in enumerate(case["turns"], 1):
            text = turn["user"]
            expected = turn["expected"]

            start = time.perf_counter()

            # Baseline classifier works from current input.
            # We also expose prior topic so a context-aware
            # layer can use it in the next version.
            predicted, source = context_classify(
                router,
                text,
                previous_user,
                previous_intent,
            )

            elapsed = (time.perf_counter() - start) * 1000
            total_latency += elapsed
            total += 1

            if predicted == expected:
                correct += 1
                status = "OK"
            else:
                status = "WRONG"
                wrong.append(
                    (
                        case["id"],
                        index,
                        text,
                        expected,
                        predicted,
                        source,
                    )
                )

            print(
                f"[{status:5}] "
                f"case={case['id']:>2} "
                f"turn={index} "
                f"expected={expected:18} "
                f"got={predicted:18} "
                f"source={source:8} "
                f"{elapsed:6.2f} ms | {text}"
            )

            previous_user = text
            previous_intent = predicted

    accuracy = correct / total * 100
    avg_latency = total_latency / total

    print()
    print("================================")
    print("RESULT")
    print("================================")
    print(f"Total           : {total}")
    print(f"Correct         : {correct}")
    print(f"Wrong           : {len(wrong)}")
    print(f"Accuracy        : {accuracy:.2f}%")
    print(f"Average latency : {avg_latency:.2f} ms")

    if wrong:
        print()
        print("WRONG CASES")
        print("--------------------------------")

        for (
            case_id,
            turn,
            text,
            expected,
            predicted,
            source,
        ) in wrong:
            print(
                f"case={case_id} turn={turn}: "
                f"{text!r} "
                f"expected={expected} "
                f"got={predicted} "
                f"source={source}"
            )


if __name__ == "__main__":
    main()
