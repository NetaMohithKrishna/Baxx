import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hybrid_benchmark import build_router
from context_engine_v2 import context_classify


BASE = Path(__file__).resolve().parent.parent
CASES = BASE / "intent" / "context_unseen_cases.json"


def main():
    with CASES.open("r", encoding="utf-8") as f:
        cases = json.load(f)

    router = build_router()

    total = 0
    correct = 0
    wrong = []
    total_latency = 0.0

    print("================================")
    print("Baxx Unseen Context Benchmark")
    print("================================")

    for case in cases:
        previous_text = ""
        previous_intent = None

        for turn_index, turn in enumerate(case["turns"], 1):
            current = turn["user"]
            expected = turn["expected"]

            start = time.perf_counter()

            predicted, source = context_classify(
                router,
                current,
                previous_text,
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
                wrong.append({
                    "case": case["id"],
                    "turn": turn_index,
                    "text": current,
                    "expected": expected,
                    "got": predicted,
                    "source": source,
                })

            print(
                f"[{status:5}] "
                f"case={case['id']:>2} "
                f"turn={turn_index} "
                f"expected={expected:18} "
                f"got={predicted:18} "
                f"source={source:15} "
                f"{elapsed:6.2f} ms | {current}"
            )

            previous_text = current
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

        for item in wrong:
            print(
                f"case={item['case']} "
                f"turn={item['turn']}: "
                f"{item['text']!r} "
                f"expected={item['expected']} "
                f"got={item['got']} "
                f"source={item['source']}"
            )


if __name__ == "__main__":
    main()
