#!/usr/bin/env python3
"""Benchmark aider configurations against representative coding tasks.

Measures each config x task combination and outputs a comparison table.
Data-driven decision tool: which aider invocation should Baxx's routing
layer use? Run once, get numbers, decide.

Usage:
    ./.venv-trial/bin/python scripts/benchmark_agent.py
    ./.venv-trial/bin/python scripts/benchmark_agent.py --task fix_bug
    ./.venv-trial/bin/python scripts/benchmark_agent.py --config aider_basic
    ./.venv-trial/bin/python scripts/benchmark_agent.py --no-warmup --keep
    ./.venv-trial/bin/python scripts/benchmark_agent.py --runs 3

Requires: llama-server on :8080, aider at .venv-trial/bin/aider.
Outputs: comparison table + JSON to /tmp/baxx_benchmark_<timestamp>.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.request import urlopen


PROJECT_ROOT = Path(__file__).resolve().parent.parent
AIDER_BIN = PROJECT_ROOT / ".venv-trial" / "bin" / "aider"
LLAMA_HEALTH = "http://127.0.0.1:8080/health"
RUN_TIMEOUT = 240  # seconds per aider call


# --------------------------------------------------------------------------
# Task definitions
# --------------------------------------------------------------------------

TASKS = [
    {
        "id": "add_function",
        "description": "Add a new function with a test",
        "initial_files": {
            "math_ops.py": "# math operations\n",
            "test_math_ops.py": "from math_ops import *\n",
        },
        "prompt": (
            "Add a function called factorial to math_ops.py. It should "
            "take one integer n and return n! (n factorial) for n >= 0. "
            "Then add a pytest test function test_factorial in "
            "test_math_ops.py that asserts factorial(5) == 120 and "
            "factorial(0) == 1."
        ),
        "files_to_pass": ["math_ops.py", "test_math_ops.py"],
        "verify_file": "test_math_ops.py",
    },
    {
        "id": "fix_bug",
        "description": "Fix a bug so an existing test passes",
        "initial_files": {
            "calculator.py": (
                "def calculate(a, b):\n"
                "    return a + b\n"
            ),
            "test_calculator.py": (
                "from calculator import calculate\n"
                "\n"
                "def test_calculate():\n"
                "    assert calculate(2, 3) == 6\n"
            ),
        },
        "prompt": (
            "The test in test_calculator.py expects calculate(2, 3) == 6, "
            "but calculate currently returns 5 for those inputs. "
            "Fix calculate in calculator.py so the test passes. "
            "Do not modify test_calculator.py."
        ),
        "files_to_pass": ["calculator.py", "test_calculator.py"],
        "verify_file": "test_calculator.py",
    },
    {
        "id": "preserve_code",
        "description": "Add code without removing unrelated code",
        "initial_files": {
            "ops.py": (
                "def add(a, b):\n"
                "    return a + b\n"
                "\n"
                "def multiply(a, b):\n"
                "    return a * b\n"
            ),
            "test_ops.py": (
                "from ops import add, multiply\n"
                "\n"
                "def test_add():\n"
                "    assert add(2, 3) == 5\n"
                "\n"
                "def test_multiply():\n"
                "    assert multiply(2, 3) == 6\n"
            ),
        },
        "prompt": (
            "Add a new function called subtract(a, b) to ops.py that "
            "returns a - b. Do not remove or modify the existing add or "
            "multiply functions. Then add a test function test_subtract "
            "in test_ops.py that asserts subtract(5, 3) == 2."
        ),
        "files_to_pass": ["ops.py", "test_ops.py"],
        "verify_file": "test_ops.py",
    },
]


# --------------------------------------------------------------------------
# Config definitions
# --------------------------------------------------------------------------

BASE_AIDER_ARGS = [
    "--yes",
    "--no-stream",
    "--no-git",
    "--no-check-update",
    "--no-show-model-warnings",
    "--no-gitignore",
    "--map-tokens", "0",
]

CONFIGS = [
    {
        "id": "aider_basic",
        "description": "Single-shot aider edit",
        "extra_args": [],
    },
    {
        "id": "aider_auto_test",
        "description": "Aider with --auto-test retry loop",
        "extra_args": None,  # filled in at runtime (needs pytest path)
    },
]


# --------------------------------------------------------------------------
# Result record
# --------------------------------------------------------------------------

@dataclass
class RunResult:
    task_id: str
    config_id: str
    run_index: int
    ok: bool
    tests_pass: bool
    timed_out: bool
    aider_exit_code: int
    aider_seconds: float
    verify_seconds: float
    total_seconds: float
    files_changed: list[str]
    unintended_changes: list[str]
    aider_edits_count: int
    tokens_sent: int | None
    tokens_received: int | None
    workspace: str
    error: str | None = None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def smoke_check() -> None:
    """Verify prerequisites before running. Fail fast."""
    if not AIDER_BIN.exists():
        raise SystemExit(f"aider not found at {AIDER_BIN}")
    try:
        with urlopen(LLAMA_HEALTH, timeout=3) as r:
            if r.status != 200:
                raise SystemExit(f"llama-server unhealthy: HTTP {r.status}")
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(
            f"llama-server not reachable at {LLAMA_HEALTH}: {e}\n"
            "Start it: nohup ./.venv-trial/bin/python -c "
            "'from core.runtime import LLMRuntime; "
            "import time; r = LLMRuntime(); r.start(); "
            "time.sleep(3600)' > /tmp/llama_server.log 2>&1 &"
        )


def write_workspace(workspace: Path, files: dict[str, str]) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (workspace / name).write_text(content, encoding="utf-8")


def snapshot_files(workspace: Path) -> dict[str, str]:
    """Return relative-path -> content for all .py files in workspace."""
    result = {}
    for p in workspace.rglob("*.py"):
        if any(part in p.parts for part in (".git", "__pycache__")):
            continue
        try:
            result[str(p.relative_to(workspace))] = p.read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            pass
    return result


def diff_files(
    before: dict[str, str],
    after: dict[str, str],
) -> tuple[list[str], list[str]]:
    """Return (all_changed, only_in_targets_not_in_files_passed)."""
    changed = []
    for name in set(before) | set(after):
        b = before.get(name, "")
        a = after.get(name, "")
        if b != a:
            changed.append(name)
    return sorted(changed), []


def parse_aider_output(log_text: str) -> dict:
    """Extract edit count and token usage from aider's output."""
    edits = log_text.count("Applied edit to")
    if edits == 0:
        edits = log_text.count("Applied edit")

    tokens_sent = None
    tokens_received = None
    import re
    m = re.search(r"Tokens:\s*(\d+)\s*sent,\s*(\d+)\s*received", log_text)
    if m:
        tokens_sent = int(m.group(1))
        tokens_received = int(m.group(2))

    return {
        "edits": edits,
        "tokens_sent": tokens_sent,
        "tokens_received": tokens_received,
    }


def build_config_args(config: dict) -> list[str]:
    """Resolve config's extra_args, adding runtime-dependent flags."""
    if config["extra_args"] is not None:
        return list(config["extra_args"])
    # aider_auto_test needs the pytest path
    pytest_cmd = f"{sys.executable} -m pytest -v"
    return [
        "--test-cmd", pytest_cmd,
        "--auto-test",
    ]


# --------------------------------------------------------------------------
# Core: single run
# --------------------------------------------------------------------------

def run_single(
    task: dict,
    config: dict,
    run_index: int,
    root: Path,
) -> RunResult:
    run_id = f"{task['id']}__{config['id']}__{run_index}"
    workspace = root / run_id
    workspace.mkdir(parents=True, exist_ok=True)

    write_workspace(workspace, task["initial_files"])
    before = snapshot_files(workspace)

    aider_args = list(BASE_AIDER_ARGS)
    aider_args += build_config_args(config)
    aider_args += ["--message", task["prompt"]]
    aider_args += task["files_to_pass"]

    env = os.environ.copy()
    env["BROWSER"] = "/bin/true"

    log_path = workspace.parent / f"{run_id}.log"
    start = time.time()
    timed_out = False
    exit_code = -1
    log_text = ""

    try:
        completed = subprocess.run(
            [str(AIDER_BIN)] + aider_args,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            env=env,
            timeout=RUN_TIMEOUT,
        )
        exit_code = completed.returncode
        log_text = (completed.stdout or "") + "\n" + (completed.stderr or "")
    except subprocess.TimeoutExpired as e:
        timed_out = True
        exit_code = -1
        log_text = (
            (e.stdout or b"").decode("utf-8", errors="replace")
            if isinstance(e.stdout, bytes) else (e.stdout or "")
        ) + "\n[TIMEOUT]"
    except Exception as e:
        log_text = f"[EXCEPTION] {type(e).__name__}: {e}"

    aider_seconds = time.time() - start
    log_path.write_text(log_text, encoding="utf-8")

    # Run verification
    verify_start = time.time()
    tests_pass = False
    try:
        v = subprocess.run(
            [sys.executable, "-m", "pytest", task["verify_file"], "-v"],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=30,
        )
        tests_pass = v.returncode == 0
    except Exception:
        tests_pass = False
    verify_seconds = time.time() - verify_start

    after = snapshot_files(workspace)
    changed, _ = diff_files(before, after)
    unintended = [c for c in changed if c not in task["files_to_pass"]]

    parsed = parse_aider_output(log_text)

    return RunResult(
        task_id=task["id"],
        config_id=config["id"],
        run_index=run_index,
        ok=(exit_code == 0 and not timed_out),
        tests_pass=tests_pass,
        timed_out=timed_out,
        aider_exit_code=exit_code,
        aider_seconds=aider_seconds,
        verify_seconds=verify_seconds,
        total_seconds=aider_seconds + verify_seconds,
        files_changed=changed,
        unintended_changes=unintended,
        aider_edits_count=parsed["edits"],
        tokens_sent=parsed["tokens_sent"],
        tokens_received=parsed["tokens_received"],
        workspace=str(workspace),
        error=None if exit_code == 0 else f"aider exit {exit_code}",
    )


# --------------------------------------------------------------------------
# Warmup
# --------------------------------------------------------------------------

def warmup(root: Path) -> None:
    """Prime the LLM's KV cache with one throwaway aider call."""
    print("Warming up (single aider call to prime KV cache)...")
    ws = root / "_warmup"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "dummy.py").write_text("# dummy\n", encoding="utf-8")
    env = os.environ.copy()
    env["BROWSER"] = "/bin/true"
    try:
        subprocess.run(
            [str(AIDER_BIN), "--message", "Reply with exactly the word ready",
             "--yes", "--no-stream", "--no-git", "--no-check-update",
             "--no-show-model-warnings", "--no-gitignore",
             "--map-tokens", "0", "dummy.py"],
            cwd=str(ws),
            capture_output=True,
            text=True,
            env=env,
            timeout=90,
        )
        print("  warmup done")
    except Exception as e:
        print(f"  warmup failed (continuing anyway): {e}")


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------

def print_table(results: list[RunResult]) -> None:
    print()
    print("=" * 100)
    print("=== BENCHMARK RESULTS ===")
    print("=" * 100)
    print()

    header = (
        f"{'Task':<18} {'Config':<18} {'OK':<4} {'Tests':<7} "
        f"{'Time':>7} {'Aider':>7} {'Edits':>6} {'Changed':<25}"
    )
    print(header)
    print("-" * 100)

    for r in results:
        ok = "yes" if r.ok else "NO"
        tests = "pass" if r.tests_pass else "FAIL"
        if r.timed_out:
            tests = "TMO"
        changed_str = ",".join(r.files_changed) if r.files_changed else "-"
        if len(changed_str) > 24:
            changed_str = changed_str[:21] + "..."
        print(
            f"{r.task_id:<18} {r.config_id:<18} {ok:<4} {tests:<7} "
            f"{r.total_seconds:>6.1f}s {r.aider_seconds:>6.1f}s "
            f"{r.aider_edits_count:>6} {changed_str:<25}"
        )

    print()
    print("=== SUMMARY BY CONFIG ===")
    by_config: dict[str, list[RunResult]] = {}
    for r in results:
        by_config.setdefault(r.config_id, []).append(r)

    for config_id in sorted(by_config):
        runs = by_config[config_id]
        n = len(runs)
        tests_pass = sum(1 for r in runs if r.tests_pass)
        timed_out = sum(1 for r in runs if r.timed_out)
        avg_time = sum(r.total_seconds for r in runs) / n
        avg_edits = sum(r.aider_edits_count for r in runs) / n
        print(
            f"  {config_id:<20} "
            f"tests: {tests_pass}/{n}  "
            f"timeouts: {timed_out}/{n}  "
            f"avg_time: {avg_time:.1f}s  "
            f"avg_edits: {avg_edits:.1f}"
        )

    print()
    print("=== INTERPRETATION ===")
    print("  - 'tests: N/M' means N of M runs produced a passing test suite")
    print("  - 'avg_time' includes aider + verify time per run")
    print("  - if a config has 100% pass rate at lower avg_time, prefer it")
    print("  - if a config fixes tasks the other fails, prefer the hybrid:")
    print("    use basic for simple tasks, escalate to auto_test on failure")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", help="Only run this task id")
    parser.add_argument("--config", help="Only run this config id")
    parser.add_argument("--runs", type=int, default=1,
                        help="Repeat each (task, config) N times")
    parser.add_argument("--no-warmup", action="store_true",
                        help="Skip warmup call")
    parser.add_argument("--keep", action="store_true",
                        help="Keep workspace dirs and logs")
    args = parser.parse_args()

    tasks = TASKS
    if args.task:
        tasks = [t for t in TASKS if t["id"] == args.task]
        if not tasks:
            raise SystemExit(f"unknown task: {args.task}")

    configs = CONFIGS
    if args.config:
        configs = [c for c in CONFIGS if c["id"] == args.config]
        if not configs:
            raise SystemExit(f"unknown config: {args.config}")

    print(f"Benchmark: {len(tasks)} tasks x {len(configs)} configs "
          f"x {args.runs} runs = {len(tasks) * len(configs) * args.runs} total")
    print()

    smoke_check()

    root = Path(tempfile.mkdtemp(prefix="baxx_benchmark_"))
    print(f"Workspace root: {root}")
    print()

    if not args.no_warmup:
        warmup(root)
        print()

    results: list[RunResult] = []
    try:
        for task in tasks:
            for config in configs:
                for run_idx in range(args.runs):
                    label = f"{task['id']} / {config['id']}"
                    if args.runs > 1:
                        label += f" (run {run_idx + 1}/{args.runs})"
                    print(f"Running: {label}...", end=" ", flush=True)
                    r = run_single(task, config, run_idx, root)
                    results.append(r)
                    mark = "OK" if r.tests_pass else "FAIL"
                    print(
                        f"{mark} "
                        f"(aider {r.aider_seconds:.1f}s, "
                        f"{r.aider_edits_count} edits)"
                    )

        print_table(results)

        # Save JSON
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_json = Path(f"/tmp/baxx_benchmark_{ts}.json")
        out_json.write_text(
            json.dumps(
                {
                    "timestamp": ts,
                    "runs_count": args.runs,
                    "results": [asdict(r) for r in results],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print()
        print(f"Results JSON: {out_json}")
        if args.keep:
            print(f"Workspaces kept: {root}")
        else:
            print(f"(workspaces in {root} — use --keep to preserve for inspection)")

        passed = sum(1 for r in results if r.tests_pass)
        print()
        print(f"OVERALL: {passed}/{len(results)} runs passed")
        return 0 if passed > 0 else 1
    except KeyboardInterrupt:
        print("\n[interrupted]")
        return 130
    finally:
        if not args.keep and root.exists():
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
