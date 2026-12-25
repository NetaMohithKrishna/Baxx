#!/usr/bin/env python3
"""Fail if any ratcheted file grows above its ceiling or any new module exceeds 600 lines."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "scripts" / "file_size_baseline.json"
DEFAULT_NEW_FILE_CEILING = 600


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def _iter_source_files() -> list[Path]:
    files: list[Path] = []
    root_baxx = ROOT / "baxx.py"
    if root_baxx.is_file():
        files.append(root_baxx)
    for folder in ("core", "tools"):
        base = ROOT / folder
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            files.append(p)
    return files


def main() -> int:
    baseline: dict[str, int] = (
        json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        if BASELINE_PATH.is_file()
        else {}
    )
    if "--update" in sys.argv[1:]:
        updated: dict[str, int] = {}
        for p in _iter_source_files():
            rel = p.relative_to(ROOT).as_posix()
            lc = _line_count(p)
            if lc > DEFAULT_NEW_FILE_CEILING or rel in baseline:
                updated[rel] = lc
        updated = dict(sorted(updated.items()))
        BASELINE_PATH.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
        print(f"Updated {BASELINE_PATH.relative_to(ROOT)} ({len(updated)} files)")
        return 0

    regressions: list[str] = []
    checked = 0
    for p in _iter_source_files():
        rel = p.relative_to(ROOT).as_posix()
        actual = _line_count(p)
        ceiling = baseline.get(rel, DEFAULT_NEW_FILE_CEILING)
        checked += 1
        if actual > ceiling:
            tag = "grandfathered" if rel in baseline else f"new-file ceiling={DEFAULT_NEW_FILE_CEILING}"
            regressions.append(
                f"  {rel}: {actual} lines > {ceiling} (+{actual - ceiling}, {tag})"
            )

    if regressions:
        print("file-size ratchet FAILED:")
        for line in regressions:
            print(line)
        print(
            f"Keep new modules <= {DEFAULT_NEW_FILE_CEILING} lines and extract "
            "cohesive code instead of growing grandfathered files."
        )
        return 1

    print(
        f"file-size ratchet: {checked} files OK "
        f"({len(baseline)} grandfathered, default ceiling={DEFAULT_NEW_FILE_CEILING})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
