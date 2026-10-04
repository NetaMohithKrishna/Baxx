import json
import sys
import time
from pathlib import Path

# Reuse the tuned route definitions and router builder.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark import ROUTE_SEEDS  # noqa: E402
from semantic_router import Route, SemanticRouter
from semantic_router.encoders import FastEmbedEncoder


BASE = Path(__file__).resolve().parent.parent
TRAIN_FILE = BASE / "intent" / "cases.jsonl"
UNSEEN_FILE = BASE / "intent" / "unseen_cases.jsonl"


def load_cases(path: Path):
    cases = []

    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))

    return cases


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


def accuracy(router, cases):
    X = [case["text"] for case in cases]
    y = [case["intent"] for case in cases]
    return router.evaluate(X=X, y=y)


def run_manual_accuracy(router, cases):
    correct = 0

    for case in cases:
        result = router(case["text"])
        predicted = result.name if result is not None else None

        if predicted == case["intent"]:
            correct += 1

    return correct / len(cases)


def main():
    train = load_cases(TRAIN_FILE)
    unseen = load_cases(UNSEEN_FILE)

    print("================================")
    print("Semantic Router Threshold Test")
    print("================================")
    print(f"Training cases : {len(train)}")
    print(f"Unseen cases   : {len(unseen)}")
    print()

    print("Loading router...")
    router = build_router()

    before_train = accuracy(router, train)
    before_unseen = accuracy(router, unseen)

    print()
    print("BEFORE FIT")
    print("--------------------------------")
    print(f"Training accuracy : {before_train * 100:.2f}%")
    print(f"Unseen accuracy   : {before_unseen * 100:.2f}%")

    print()
    print("Thresholds BEFORE")
    print("--------------------------------")
    for name, threshold in router.get_thresholds().items():
        print(f"{name:20} {threshold:.6f}")

    print()
    print("Fitting thresholds...")
    start = time.perf_counter()

    X_train = [case["text"] for case in train]
    y_train = [case["intent"] for case in train]

    router.fit(
        X=X_train,
        y=y_train,
        max_iter=500,
        local_execution=True,
    )

    fit_time = (time.perf_counter() - start) * 1000

    after_train = accuracy(router, train)
    after_unseen = accuracy(router, unseen)

    print()
    print("Threshold fitting completed.")
    print(f"Fit time: {fit_time:.2f} ms")

    print()
    print("THRESHOLDS AFTER")
    print("--------------------------------")
    for name, threshold in router.get_thresholds().items():
        print(f"{name:20} {threshold:.6f}")

    print()
    print("AFTER FIT")
    print("--------------------------------")
    print(f"Training accuracy : {after_train * 100:.2f}%")
    print(f"Unseen accuracy   : {after_unseen * 100:.2f}%")

    print()
    print("CHANGE")
    print("--------------------------------")
    print(
        f"Training : "
        f"{before_train * 100:.2f}% -> "
        f"{after_train * 100:.2f}% "
        f"({(after_train - before_train) * 100:+.2f} pp)"
    )

    print(
        f"Unseen   : "
        f"{before_unseen * 100:.2f}% -> "
        f"{after_unseen * 100:.2f}% "
        f"({(after_unseen - before_unseen) * 100:+.2f} pp)"
    )


if __name__ == "__main__":
    main()
