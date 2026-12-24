#!/usr/bin/env python3
"""Enforce per-file bare/silent `except Exception:` ratchet against scripts/bare_except_baseline.json.

Prevents shifting debt between files (e.g., adding 15 bare `except Exception:` blocks in one file
while removing 15 in another). A file may stay equal to or drop below its recorded baseline, never rise.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "scripts" / "bare_except_baseline.json"


def scan_counts(root: Path = ROOT) -> dict[str, dict[str, int]]:
    files = [
        root / "baxx.py",
        *sorted((root / "core").rglob("*.py")),
        *sorted((root / "tools").rglob("*.py")),
    ]
    out: dict[str, dict[str, int]] = {}
    for f in files:
        if not f.is_file():
            continue
        rel = f.relative_to(root).as_posix()
        tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        unnamed = 0
        silent = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.Name) and node.type.id == "Exception":
                if node.name is None:
                    unnamed += 1
                if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                    silent += 1
        if unnamed or silent:
            out[rel] = {"unnamed": unnamed, "silent_pass": silent}
    return out


def check_ratchet(root: Path = ROOT, baseline_path: Path = BASELINE_PATH) -> tuple[bool, list[str], int, int]:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    base_files: dict[str, dict[str, int]] = baseline.get("files") or {}
    hot_zero: set[str] = set(baseline.get("hot_modules_zero_silent") or ())
    max_total_u = int(baseline["max_total_unnamed"])
    max_total_s = int(baseline["max_total_silent_pass"])

    current = scan_counts(root)
    violations: list[str] = []
    total_u = 0
    total_s = 0

    for rel, counts in sorted(current.items()):
        u, s = counts["unnamed"], counts["silent_pass"]
        total_u += u
        total_s += s
        allowed = base_files.get(rel, {"unnamed": 0, "silent_pass": 0})
        if u > int(allowed["unnamed"]):
            violations.append(f"{rel}: unnamed `except Exception:` grew {allowed['unnamed']} -> {u}")
        if s > int(allowed["silent_pass"]):
            violations.append(f"{rel}: silent `except Exception: pass` grew {allowed['silent_pass']} -> {s}")
        if rel in hot_zero and s > 0:
            violations.append(f"{rel}: hot module must have 0 silent `except Exception: pass` (found {s})")

    if total_u > max_total_u:
        violations.append(f"TOTAL: unnamed `except Exception:` {total_u} > {max_total_u}")
    if total_s > max_total_s:
        violations.append(f"TOTAL: silent `except Exception: pass` {total_s} > {max_total_s}")

    return (len(violations) == 0), violations, total_u, total_s


def main() -> int:
    ok, violations, total_u, total_s = check_ratchet()
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    print(
        f"bare-except per-file ratchet: unnamed={total_u}/{baseline['max_total_unnamed']} "
        f"silent_pass={total_s}/{baseline['max_total_silent_pass']}"
    )
    if not ok:
        for v in violations:
            print(f"FAIL: {v}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
