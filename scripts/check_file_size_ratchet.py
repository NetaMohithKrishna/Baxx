#!/usr/bin/env python3
"""Fail if any ratcheted large file grows above its recorded line-count ceiling."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "scripts" / "file_size_baseline.json"


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def main() -> int:
    baseline: dict[str, int] = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    if "--update" in sys.argv[1:]:
        updated = {
            rel: _line_count(ROOT / rel)
            for rel in sorted(baseline.keys())
            if (ROOT / rel).is_file()
        }
        BASELINE_PATH.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
        print(f"Updated {BASELINE_PATH.relative_to(ROOT)} ({len(updated)} files)")
        return 0

    regressions: list[str] = []
    for rel, ceiling in sorted(baseline.items()):
        p = ROOT / rel
        if not p.is_file():
            continue
        actual = _line_count(p)
        if actual > ceiling:
            regressions.append(f"  {rel}: {actual} lines > ceiling {ceiling} (+{actual - ceiling})")

    if regressions:
        print("file-size ratchet FAILED:")
        for line in regressions:
            print(line)
        print("Extract cohesive code into a new module instead of growing these files.")
        return 1

    print(f"file-size ratchet: {len(baseline)} files within ceiling")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
