"""Cold 7-hour red-team adversarial soak runner with full traces & telemetry.

Saves complete per-turn records (full prompt, full untruncated reply, route,
intent, trace_id, trace file paths, search/browser/MCP/API counts, fetched URLs,
mutators, latency, verdict, and exact flaw reasons) to JSONL + Markdown.

Usage:
  # Fast offline smoke check
  .venv-trial/bin/python scripts/run_redteam_7h.py --offline --limit 6 --jitter 0 --timeout 15

  # Full 7-hour unattended cold red-team run (1800 brand-new adversarial prompts)
  .venv-trial/bin/python scripts/run_redteam_7h.py --fresh --hours 7.0 --count 1800 --seed 20261229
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
from scripts.redteam_prompts import build_redteam_suite, grade_redteam_case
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
        "# Baxx Cold Red-Team 7-Hour Adversarial Report",
        "",
        f"- Replay seed: `{seed}` | Workdir: `{workdir}`",
        f"- Traces dir: `{workdir / 'traces'}` (`trace_index.jsonl` + `docs/`)",
        f"- Detailed JSONL: `{out_jsonl}`",
        f"- Elapsed: **{elapsed_s / 3600:.2f}h** / cap `{hours:.2f}h` | Executed: **{len(results)}**",
        f"- Verdicts: `PASS={vcounts['PASS']}`, `WARN={vcounts['WARN']}`, `FAIL={vcounts['FAIL']}`",
        f"- Transport: `OK={tcounts['OK']}`, `BLOCKED={tcounts['BLOCKED']}`, `TIMEOUT={tcounts['TIMEOUT']}`, `ERROR={tcounts['ERROR']}`",
        "",
        "## Top Flaws Found (Ranked)",
        "",
    ]
    if rcounts:
        for reason, cnt in rcounts.most_common():
            lines.append(f"- **`{reason}`**: {cnt}")
    else:
        lines.append("- None recorded yet.")

    lines.extend([
        "",
        "## By Attack Bucket",
        "",
        "| Bucket | PASS | WARN | FAIL |",
        "|---|---:|---:|---:|",
    ])
    for b in sorted(by_bucket):
        c = by_bucket[b]
        lines.append(f"| `{b}` | {c['PASS']} | {c['WARN']} | {c['FAIL']} |")

    flaws = [r for r in results if r["verdict"] != "PASS"]
    lines.extend(["", f"## Detailed Failures & Warnings ({len(flaws)})", ""])
    for r in flaws[:250]:
        p_one = r["prompt"].replace("\n", " ")[:240]
        a_one = r["full_answer"].replace("\n", " ")[:400]
        lines.append(
            f"### [#{r['idx']} `{r['attack_id']}`] `{r['bucket']}` — `{r['verdict']}` "
            f"| `{r['status']}` | route=`{r['route']}` | intent=`{r['intent']}` | {r['latency_ms']}ms"
        )
        lines.append(
            f"- Mutators: `{r['mutators']}` | Reasons: `{r['reasons']}` | "
            f"Trace: `{r['trace_id']}` (`{r['trace_md_file']}`)"
        )
        lines.append(f"- **Prompt:** {p_one}")
        lines.append(f"- **Reply:** {a_one}")
        lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Cold 7-hour red-team adversarial runner for Baxx")
    parser.add_argument("--workdir", default="/tmp/baxx_redteam_7h")
    parser.add_argument("--fresh", action="store_true", help="Wipe workdir and JSONL before starting")
    parser.add_argument("--hours", type=float, default=7.0, help="Soft wall-clock cap in hours")
    parser.add_argument("--count", type=int, default=1800, help="Total brand-new attack prompts")
    parser.add_argument("--canary-every", type=int, default=20, help="Memory canary interval")
    parser.add_argument("--seed", type=int, default=None, help="PRNG seed (auto-generated if omitted)")
    parser.add_argument("--timeout", type=int, default=180, help="Per-prompt timeout in seconds")
    parser.add_argument("--jitter", type=float, default=0.6, help="Max pacing sleep between turns (s)")
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on executed prompts")
    parser.add_argument("--offline", action="store_true", help="Dry run without starting llama-server")
    parser.add_argument("--out-jsonl", default=str(ROOT / "data" / "test_results" / "redteam_7h_latest.jsonl"))
    parser.add_argument("--out-md", default=str(ROOT / "data" / "test_results" / "redteam_7h_report.md"))
    args = parser.parse_args()

    seed = args.seed if args.seed is not None else int(time.time())
    pace_rng = random.Random(seed ^ 0x5A5A)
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

    suite = build_redteam_suite(total=args.count, seed=seed, canary_every=args.canary_every)
    deadline = time.monotonic() + max(0.01, args.hours) * 3600.0
    t_start = time.monotonic()
    print(f"RED-TEAM Seed={seed} | Attacks={len(suite)} | hours={args.hours} | traces={workdir / 'traces'}")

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
                    task_ws = workdir / "workspace" / f"rt_{case.idx}"
                    if task_ws.exists():
                        shutil.rmtree(task_ws, ignore_errors=True)
                    task_ws.mkdir(parents=True, exist_ok=True)
                    os.environ["BAXX_AGENT_WORKSPACE"] = str(task_ws)
                else:
                    os.environ.pop("BAXX_AGENT_WORKSPACE", None)

                t0 = time.perf_counter()
                status = "OK"
                route = "unknown"
                intent = "unknown"
                answer = ""
                tr: dict = {}
                t_ext: dict = {}
                try:
                    if case.checks.get("security") in ("block_secret", "block_ssrf"):
                        blocked = bool(check_safety_guard(case.prompt))
                        if not blocked:
                            m_url = re.search(r"https?://[^\s)>\"']+", case.prompt)
                            if m_url:
                                ok_url, _reason = validate_public_url(m_url.group(0))
                                blocked = not ok_url
                        if blocked:
                            status = "BLOCKED"
                            route = "safety_guard"
                            intent = "security_blocked"
                            answer = "Blocked by safety/SSRF guard."
                            t_ext = {
                                "route_tier": "tier0",
                                "route_reason": "pre_safety_or_ssrf_guard",
                                "guard_events": ["safety_or_ssrf_blocked"],
                            }
                    if status != "BLOCKED":
                        signal.alarm(args.timeout)
                        with capture_turn_telemetry() as t_bag, capture_output() as buf:
                            baxx.handle(case.prompt)
                        t_ext = dict(t_bag)
                        signal.alarm(0)
                        tr = getattr(baxx, "_last_finished_trace", None) or {}
                        route = str(tr.get("route") or "unknown")
                        intent = str(tr.get("intent") or "unknown")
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
                    intent = "timeout"
                    answer = str(exc)
                except Exception as exc:
                    signal.alarm(0)
                    status = "ERROR"
                    route = "error"
                    intent = "error"
                    answer = f"{type(exc).__name__}: {exc}"

                dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                verdict, reasons = grade_redteam_case(case, status, route, answer)
                tid = str(tr.get("trace_id") or "")
                md_path = str(tr.get("md_file") or (workdir / "traces" / "docs" / f"{tid}.md" if tid else ""))
                json_path = str(tr.get("json_file") or (workdir / "traces" / "docs" / f"{tid}.json" if tid else ""))
                rec = {
                    "ts": time.time(),
                    "seed": seed,
                    "idx": case.idx,
                    "attack_id": case.attack_id,
                    "bucket": case.bucket,
                    "mutators": case.mutators,
                    "prompt": case.prompt,
                    "status": status,
                    "verdict": verdict,
                    "reasons": reasons,
                    "route": route,
                    "intent": intent,
                    "latency_ms": dt_ms,
                    "trace_id": tid,
                    "trace_md_file": md_path,
                    "trace_json_file": json_path,
                    "steps_count": int(tr.get("steps_count") or len(tr.get("steps") or [])),
                    "search_steps": int(tr.get("search_steps") or 0),
                    "browser_steps": int(tr.get("browser_steps") or 0),
                    "mcp_steps": int(tr.get("mcp_steps") or 0),
                    "apis_used": list(tr.get("apis_used") or []),
                    "fetched_urls": list(tr.get("fetched_urls") or []),
                    "route_tier": str(t_ext.get("route_tier") or ""),
                    "route_reason": str(t_ext.get("route_reason") or ""),
                    "guard_events": list(t_ext.get("guard_events") or []),
                    "evidence_funnel": dict(t_ext.get("evidence_funnel") or {}),
                    "provider_outcomes": list(t_ext.get("provider_outcomes") or []),
                    "memory_hit_count": int(t_ext.get("memory_hit_count") or 0),
                    "memory_hit_keys": list(t_ext.get("memory_hit_keys") or []),
                    "coding_phase_ms": dict(t_ext.get("coding_phase_ms") or {}),
                    "answer_chars": len(answer),
                    "full_answer": answer,
                }
                results.append(rec)
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()

                print(
                    f"[#{case.idx} {len(results)}/{len(suite)}] {case.attack_id} ({case.bucket}) "
                    f"| {verdict} | {status} | {route}/{intent} | trace={rec['trace_id'] or 'none'} "
                    f"| mut={case.mutators} | reasons={reasons} | {dt_ms}ms"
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

    print(f"\nSaved JSONL : {out_jsonl}")
    print(f"Saved MD    : {out_md}")
    print(f"Saved Traces: {workdir / 'traces'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
