import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hybrid_benchmark import build_router
from context_engine_v3 import context_classify

BASE = Path(__file__).resolve().parent.parent
CASES = BASE / "intent-test" / "blind_cases.json"

def main():
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    router = build_router()

    total = 0
    correct = 0
    wrong = []
    total_ms = 0.0

    for case in cases:
        previous_text = ""
        previous_intent = None

        for turn_no, turn in enumerate(case["turns"], 1):
            start = time.perf_counter()

            predicted, source = context_classify(
                router,
                turn["user"],
                previous_text,
                previous_intent,
            )

            elapsed = (time.perf_counter() - start) * 1000
            total_ms += elapsed
            total += 1

            if predicted == turn["expected"]:
                correct += 1
            else:
                wrong.append(
                    (
                        case["id"],
                        turn_no,
                        turn["user"],
                        turn["expected"],
                        predicted,
                        source,
                    )
                )

            previous_text = turn["user"]
            previous_intent = predicted

    print("================================")
    print("BLIND RESULT")
    print("================================")
    print(f"Total           : {total}")
    print(f"Correct         : {correct}")
    print(f"Wrong           : {len(wrong)}")
    print(f"Accuracy        : {correct / total * 100:.2f}%")
    print(f"Average latency : {total_ms / total:.2f} ms")

    if wrong:
        print()
        print("WRONG CASES")
        print("--------------------------------")
        for row in wrong:
            print(
                f"scenario={row[0]} turn={row[1]}: "
                f"{row[2]!r} "
                f"expected={row[3]} "
                f"got={row[4]} "
                f"source={row[5]}"
            )

if __name__ == "__main__":
    main()
