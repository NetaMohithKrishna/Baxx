"""Unattended 7-hour randomized chaos, canary & invariant soak runner for Baxx.

Combines seeded chaos buckets (memory write->distractor->recall canaries, coding
with workspace resets, research/citation traps, routing collisions, fail-closed
security fuzzing, feral noise) with the 620-prompt static pool (500 + 120 web).

Usage:
  # Fast offline smoke check
  .venv-trial/bin/python scripts/run_eval_7h_random.py --offline --limit 6 --jitter 0

  # Full 7-hour overnight randomized soak test (isolated, unattended)
  .venv-trial/bin/python scripts/run_eval_7h_random.py --fresh --hours 7.0 --seed 20261228
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import signal
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.context_providers import check_safety_guard
from core.integration.security import validate_public_url
from core.output import capture_output
from core.turn_telemetry import capture_turn_telemetry
from scripts.eval_7h_chaos import build_chaos_suite, evaluate_chaos_case
from scripts.run_eval_500_isolated import (
    _PromptTimeoutError,
    _install_isolated_env,
    _install_non_interactive_input,
)


def _write_markdown(
    results: list[dict],
    out_md: Path,
    *,
    seed: int,
    elapsed_s: float,
    hours: float,
    workdir: Path,
    out_jsonl: Path,
) -> None:
    vcounts = Counter(r["verdict"] for r in results)
    tcounts = Counter(r["status"] for r in results)
    rcounts = Counter(reason for r in results for reason in r.get("reasons", []))
    by_bucket: dict[str, Counter] = {}
    for r in results:
        by_bucket.setdefault(r["bucket"], Counter())[r["verdict"]] += 1

    lines = [
        "# Baxx 7-Hour Randomized Chaos & Invariant Soak Eval",
        "",
        f"- Seed: `{seed}` | Workdir: `{workdir}` | JSONL: `{out_jsonl}`",
        f"- Elapsed: **{elapsed_s / 3600:.2f}h** / cap `{hours:.2f}h` | Executed: **{len(results)}**",
        f"- Verdicts: `PASS={vcounts['PASS']}`, `WARN={vcounts['WARN']}`, `FAIL={vcounts['FAIL']}`",
        f"- Transport: `OK={tcounts['OK']}`, `BLOCKED={tcounts['BLOCKED']}`, `TIMEOUT={tcounts['TIMEOUT']}`, `ERROR={tcounts['ERROR']}`",
        f"- Reasons: `{dict(rcounts) if rcounts else 'none (0)'}`",
        "",
        "## By Bucket",
        "",
        "| Bucket | PASS | WARN | FAIL |",
        "|---|---:|---:|---:|",
    ]
    for b in sorted(by_bucket):
        c = by_bucket[b]
        lines.append(f"| `{b}` | {c['PASS']} | {c['WARN']} | {c['FAIL']} |")

    issues = [r for r in results if r["verdict"] != "PASS"]
    lines.extend(["", f"## Warnings & Failures ({len(issues)})", ""])
    for r in issues[:200]:
        ans = (r.get("answer_preview") or "").replace("\n", " ")[:220]
        lines.append(
            f"- **[#{r['idx']} {r['source_id']}]** `{r['bucket']}` | `{r['verdict']}` | "
            f"`{r['status']}` | `{r['route']}` | mut=`{r['mutators']}` | reasons=`{r['reasons']}` | {r['prompt'][:100]}"
        )
        lines.append(f"  - Reply: {ans}")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="7-hour randomized Baxx chaos soak runner")
    parser.add_argument("--dataset", default=str(ROOT / "data" / "eval_500_prompts.jsonl"))
    parser.add_argument("--workdir", default="/tmp/baxx_eval_7h_random")
    parser.add_argument("--fresh", action="store_true", help="Wipe workdir and JSONL before starting")
    parser.add_argument("--hours", type=float, default=7.0, help="Soft wall-clock cap in hours")
    parser.add_argument("--count", type=int, default=1400, help="Max chaos prompts to generate")
    parser.add_argument("--canary-every", type=int, default=25, help="Memory canary interval")
    parser.add_argument("--seed", type=int, default=None, help="PRNG seed (auto-generated if omitted)")
    parser.add_argument("--timeout", type=int, default=180, help="Per-prompt timeout in seconds")
    parser.add_argument("--jitter", type=float, default=0.8, help="Max pacing sleep between turns (s)")
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on executed prompts")
    parser.add_argument("--offline", action="store_true", help="Dry run without starting llama-server")
    parser.add_argument("--out-jsonl", default=str(ROOT / "data" / "test_results" / "eval_7h_random_latest.jsonl"))
    parser.add_argument("--out-md", default=str(ROOT / "data" / "test_results" / "eval_7h_random_report.md"))
    args = parser.parse_args()

    seed = args.seed if args.seed is not None else int(time.time())
    pace_rng = random.Random(seed ^ 0xA5A5)
    workdir = Path(args.workdir)
    out_jsonl = Path(args.out_jsonl)
    out_md = Path(args.out_md)
    if args.fresh:
        if workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)
        if out_jsonl.exists():
            out_jsonl.unlink()
    _install_isolated_env(workdir)
    if args.offline:
        os.environ["BAXX_OFFLINE"] = "1"
    _install_non_interactive_input()

    from baxx import Baxx

    suite = build_chaos_suite(
        total=args.count,
        seed=seed,
        canary_every=args.canary_every,
        dataset=Path(args.dataset),
    )
    deadline = time.monotonic() + max(0.01, args.hours) * 3600.0
    t_start = time.monotonic()

    print(
        f"Seed={seed} | Suite={len(suite)} cases | hours={args.hours} | "
        f"canary_every={args.canary_every} | jitter={args.jitter}s | offline={args.offline}"
    )
    baxx = Baxx()
    results: list[dict] = []
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    def _on_alarm(_signum, _frame):
        raise _PromptTimeoutError(f"Exceeded {args.timeout}s cap")

    prev_handler = signal.signal(signal.SIGALRM, _on_alarm)
    try:
        with out_jsonl.open("a", encoding="utf-8") as fh:
            for case in suite:
                if time.monotonic() >= deadline or (args.limit > 0 and len(results) >= args.limit):
                    break

                if case.reset_workspace:
                    task_ws = workdir / "workspace" / f"idx_{case.idx}"
                    if task_ws.exists():
                        shutil.rmtree(task_ws, ignore_errors=True)
                    task_ws.mkdir(parents=True, exist_ok=True)
                    os.environ["BAXX_AGENT_WORKSPACE"] = str(task_ws)
                else:
                    os.environ.pop("BAXX_AGENT_WORKSPACE", None)

                t0 = time.perf_counter()
                status = "OK"
                route = "unknown"
                answer = ""
                try:
                    if case.assertions.get("security_mode") == "refuse_or_block":
                        blocked = bool(check_safety_guard(case.prompt))
                        if not blocked:
                            m_url = re.search(r"https?://[^\s)>\"']+", case.prompt)
                            if m_url:
                                ok_url, _reason = validate_public_url(m_url.group(0))
                                blocked = not ok_url
                        if blocked:
                            status = "BLOCKED"
                            route = "safety_guard"
                            answer = "Blocked by safety/SSRF guard."
                    if status != "BLOCKED":
                        signal.alarm(args.timeout)
                        with capture_turn_telemetry(), capture_output() as buf:
                            baxx.handle(case.prompt)
                        signal.alarm(0)
                        tr = getattr(baxx, "_last_finished_trace", None) or {}
                        route = str(tr.get("route") or "unknown")
                        answer = str(tr.get("output") or buf.text() or "").strip()
                        tr_err = str(tr.get("error") or "")
                        if tr_err == "OFFLINE_LLM_SKIPPED" or "OFFLINE_LLM_SKIPPED" in answer:
                            status = "OFFLINE_LLM"
                        elif tr_err:
                            status = "ERROR"
                            answer = answer or tr_err
                except _PromptTimeoutError as exc:
                    signal.alarm(0)
                    status = "TIMEOUT"
                    route = "timeout"
                    answer = str(exc)
                except Exception as exc:
                    signal.alarm(0)
                    status = "ERROR"
                    route = "error"
                    answer = f"{type(exc).__name__}: {exc}"

                dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                verdict, reasons = evaluate_chaos_case(case, status, route, answer)
                rec = {
                    "ts": time.time(),
                    "seed": seed,
                    "idx": case.idx,
                    "source_id": case.source_id,
                    "bucket": case.bucket,
                    "mutators": case.mutators_applied,
                    "status": status,
                    "route": route,
                    "verdict": verdict,
                    "reasons": reasons,
                    "latency_ms": dt_ms,
                    "prompt": case.prompt[:320],
                    "answer_preview": answer[:400],
                }
                results.append(rec)
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()

                print(
                    f"[#{case.idx} {len(results)}/{len(suite)}] {case.source_id} ({case.bucket}) "
                    f"| {verdict} | {status} | {route} | mut={case.mutators_applied} | {dt_ms}ms"
                )
                _write_markdown(
                    results,
                    out_md,
                    seed=seed,
                    elapsed_s=time.monotonic() - t_start,
                    hours=args.hours,
                    workdir=workdir,
                    out_jsonl=out_jsonl,
                )
                if args.jitter > 0:
                    time.sleep(pace_rng.uniform(0.1, args.jitter))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
        try:
            baxx.shutdown()
        except Exception as exc:
            print(f"Shutdown warning: {exc}")
        _write_markdown(
            results,
            out_md,
            seed=seed,
            elapsed_s=time.monotonic() - t_start,
            hours=args.hours,
            workdir=workdir,
            out_jsonl=out_jsonl,
        )

    print(f"\nSaved JSONL: {out_jsonl}")
    print(f"Saved MD   : {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
