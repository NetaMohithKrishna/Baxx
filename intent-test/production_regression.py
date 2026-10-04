import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from core.intent_engine import IntentEngine


BASE = Path(__file__).resolve().parent.parent

FILES = (
    BASE / "intent" / "cases.jsonl",
    BASE / "intent" / "unseen_cases.jsonl",
)

TEXT_KEYS = (
    "text",
    "input",
    "utterance",
    "query",
    "user_input",
)

EXPECTED_KEYS = (
    "intent",
    "expected",
    "label",
)


def pick(obj, keys):
    for key in keys:
        if key in obj:
            return obj[key]
    return None


def load_cases(path):
    cases = []

    with path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue

            obj = json.loads(line)

            text = pick(obj, TEXT_KEYS)
            expected = pick(obj, EXPECTED_KEYS)

            if text is None or expected is None:
                raise RuntimeError(
                    f"{path}:{line_no} unexpected schema: {obj}"
                )

            cases.append(
                (
                    obj,
                    str(text),
                    str(expected),
                )
            )

    return cases


def run_dataset(name, cases):
    engine = IntentEngine()

    correct = 0
    latencies = []
    sources = {}

    failures = []

    for obj, text, expected in cases:
        previous_user = (
            pick(
                obj,
                (
                    "previous_user",
                    "previous_text",
                    "context_user",
                ),
            )
            or ""
        )

        previous_intent = pick(
            obj,
            (
                "previous_intent",
                "context_intent",
            ),
        )

        t0 = time.perf_counter()

        result = engine.classify(
            text,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )

        elapsed = (
            time.perf_counter() - t0
        ) * 1000.0

        latencies.append(elapsed)

        sources[result.source] = (
            sources.get(result.source, 0) + 1
        )

        if result.intent == expected:
            correct += 1
        else:
            failures.append(
                (
                    text,
                    expected,
                    result.intent,
                    result.source,
                )
            )

    accuracy = (
        correct / len(cases)
    ) * 100.0

    print()
    print("=" * 60)
    print(name)
    print("=" * 60)
    print(f"Total           : {len(cases)}")
    print(f"Correct         : {correct}")
    print(f"Accuracy        : {accuracy:.2f}%")
    print(
        f"Average latency : "
        f"{sum(latencies) / len(latencies):.2f} ms"
    )
    print(
        f"Maximum latency : "
        f"{max(latencies):.2f} ms"
    )
    print(f"Sources         : {sources}")

    if failures:
        print()
        print("FAILURES:")

        for (
            text,
            expected,
            got,
            source,
        ) in failures:
            print(
                f"FAIL | {text!r} | "
                f"expected={expected} | "
                f"got={got} | "
                f"source={source}"
            )

    return correct, len(cases)


def main():
    total_correct = 0
    total_cases = 0

    for path in FILES:
        cases = load_cases(path)

        correct, total = run_dataset(
            path.name,
            cases,
        )

        total_correct += correct
        total_cases += total

    accuracy = (
        total_correct / total_cases
    ) * 100.0

    print()
    print("=" * 60)
    print("PRODUCTION INTENT ENGINE TOTAL")
    print("=" * 60)
    print(f"Total   : {total_cases}")
    print(f"Correct : {total_correct}")
    print(f"Accuracy: {accuracy:.2f}%")

    if total_correct != total_cases:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
