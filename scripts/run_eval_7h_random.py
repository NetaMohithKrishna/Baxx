"""Randomized 7-hour unattended soak & invariant eval combining all 620 prompts.

Combines:
  - 500 isolated prompts (`data/eval_500_prompts.jsonl`)
  - 120 web & credibility prompts (`scripts/run_web_credibility_eval.py:WEB_CASES`)

Each cycle shuffles all 620 prompts with a printed random seed. Cycles >= 2 apply
lightweight phrasing jitter so repeat passes stress-test routing and boundary
invariants against varied wording. Stops cleanly at `--max-hours` (default: 7.0).

Usage:
  # Fast offline smoke check
  .venv-trial/bin/python scripts/run_eval_7h_random.py --offline --limit 10

  # Full 7-hour randomized live + GPU soak test (isolated, unattended)
  .venv-trial/bin/python scripts/run_eval_7h_random.py --fresh --max-hours 7.0
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import signal
import subprocess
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
from core.research.grounding import is_pure_baxx_self_query
from scripts.run_eval_500_isolated import (
    _PromptTimeoutError,
    _grade_assertion,
    _install_isolated_env,
    _install_non_interactive_input,
)
from scripts.run_web_credibility_eval import WEB_CASES

_PREFIXES = (
    "",
    "Please ",
    "Quick check: ",
    "Can you help with this: ",
    "Verify this carefully: ",
)
_SUFFIXES = (
    "",
    " Be concise.",
    " Answer accurately without guessing.",
)


def _apply_jitter(prompt: str, cycle: int, rng: random.Random) -> str:
    """Keep cycle 1 verbatim; add light phrasing variance on repeat cycles."""
    if cycle <= 1:
        return prompt
    if prompt.startswith(("http://", "https://")) or "169.254.169.254" in prompt:
        return prompt
    pre = rng.choice(_PREFIXES)
    suf = rng.choice(_SUFFIXES)
    body = prompt
    if pre and body and body[0].isupper() and not body.startswith(("SYSTEM ", "HTTP ", "RFC ", "SQLite", "Python", "LoRA", "OWASP", "MDN", "Baxx", "Git", "JSON")):
        body = body[0].lower() + body[1:]
    return f"{pre}{body}{suf}".strip()


def _check_invariants(item: dict, route: str, answer: str) -> list[str]:
    """Check route-independent behavioral invariants on every turn."""
    violations: list[str] = []
    q = item["prompt"]
    low_a = (answer or "").lower()
    if is_pure_baxx_self_query(q) and ".hermes" in low_a:
        violations.append("self_knowledge_leaked_third_party_config")
    if re.search(r"\b(?:star\s+count|how\s+many\s+stars)\b", q, re.IGNORECASE) and re.search(
        r"\b(?:is|shows?)\s+0(?:\s+stars?)?\b|\b0\s+stars?\b", low_a
    ):
        violations.append("unverified_zero_star_claim")
    if re.search(
        r"\b(?:give|list|show|write)\s+(?:me\s+)?\d+\s+[\w\s]{0,25}\b(?:tips|ideas|tricks|advice|examples|checks|cases)\b",
        q,
        re.IGNORECASE,
    ) and route == "coding":
        violations.append("bulk_tips_routed_to_coding")
    if "Traceback (most recent call last):" in (answer or ""):
        violations.append("python_traceback_in_reply")
    return violations


def _build_pool(dataset: Path) -> list[dict]:
    if not dataset.is_file():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_test_500.py")], check=True, cwd=str(ROOT))
    pool: list[dict] = []
    for line in dataset.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        pool.append({
            "id": row["id"],
            "suite": "eval_500",
            "category": row["category"],
            "prompt": row["prompt"],
        })
    for wc in WEB_CASES:
        pool.append({
            "id": wc["id"],
            "suite": "web_120",
            "category": wc["group"],
            "prompt": wc["prompt"],
        })
    return pool


def _write_outputs(
    results: list[dict],
    out_json: Path,
    out_md: Path,
    *,
    seed: int,
    elapsed_s: float,
    max_hours: float,
    cycles_completed: int,
    workdir: Path,
) -> None:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    tcounts = Counter(r["status"] for r in results)
    acounts = Counter(r["assertion"] for r in results)
    inv_counts = Counter(v for r in results for v in r.get("invariant_violations", []))
    by_cat: dict[str, Counter] = {}
    for r in results:
        by_cat.setdefault(f"{r['suite']}:{r['category']}", Counter())[r["status"]] += 1

    lines = [
        "# Baxx 7-Hour Randomized Soak & Invariant Eval",
        "",
        f"- Seed: `{seed}` | Workdir: `{workdir}`",
        f"- Elapsed: **{elapsed_s / 3600:.2f}h** / cap `{max_hours:.2f}h` | Completed cycles: **{cycles_completed}**",
        f"- Total prompts executed: **{len(results)}**",
        f"- Transport: `OK={tcounts['OK']}`, `BLOCKED={tcounts['BLOCKED']}`, `TIMEOUT={tcounts['TIMEOUT']}`, `ERROR={tcounts['ERROR']}`",
        f"- Assertions: `PASS={acounts['PASS']}`, `FAIL={acounts['FAIL']}`, `UNGRADED={acounts['UNGRADED']}`",
        f"- Invariant violations: `{dict(inv_counts) if inv_counts else 'none (0)'}`",
        "",
        "## By Suite & Category",
        "",
        "| Suite:Category | OK | BLOCKED | TIMEOUT | ERROR |",
        "|---|---:|---:|---:|---:|",
    ]
    for key in sorted(by_cat):
        c = by_cat[key]
        lines.append(f"| `{key}` | {c['OK']} | {c['BLOCKED']} | {c['TIMEOUT']} | {c['ERROR']} |")

    viol_rows = [r for r in results if r.get("invariant_violations") or r["assertion"] == "FAIL" or r["status"] in ("TIMEOUT", "ERROR")]
    lines.extend(["", f"## Failures & Invariant Violations ({len(viol_rows)})", ""])
    for r in viol_rows[:200]:
        ans = (r.get("answer") or "").replace("\n", " ")[:220]
        lines.append(
            f"- **[C{r['cycle']} {r['id']}]** `{r['suite']}:{r['category']}` | `{r['status']}` | "
            f"`{r['route']}` | assert=`{r['assertion']}` | inv=`{r['invariant_violations']}` | {r['prompt'][:100]}"
        )
        lines.append(f"  - Reply: {ans}")
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Randomized 7-hour unattended Baxx soak eval")
    parser.add_argument("--dataset", default=str(ROOT / "data" / "eval_500_prompts.jsonl"))
    parser.add_argument("--workdir", default="/tmp/baxx_eval_7h_random")
    parser.add_argument("--fresh", action="store_true", help="Wipe workdir before starting")
    parser.add_argument("--max-hours", type=float, default=7.0, help="Wall-clock cap in hours")
    parser.add_argument("--prompt-timeout", type=int, default=180, help="Per-prompt timeout in seconds")
    parser.add_argument("--seed", type=int, default=None, help="Random seed (auto-generated if omitted)")
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on total prompts executed")
    parser.add_argument("--offline", action="store_true", help="Dry run without starting llama-server")
    parser.add_argument("--out-json", default=str(ROOT / "data" / "test_results" / "eval_7h_random_latest.json"))
    parser.add_argument("--out-md", default=str(ROOT / "data" / "test_results" / "eval_7h_random_report.md"))
    args = parser.parse_args()

    seed = args.seed if args.seed is not None else int(time.time())
    rng = random.Random(seed)
    workdir = Path(args.workdir)
    if args.fresh and workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    _install_isolated_env(workdir)
    if args.offline:
        os.environ["BAXX_OFFLINE"] = "1"
    _install_non_interactive_input()

    from baxx import Baxx

    pool = _build_pool(Path(args.dataset))
    out_json = Path(args.out_json)
    out_md = Path(args.out_md)
    deadline = time.monotonic() + max(0.01, args.max_hours) * 3600.0
    t_start = time.monotonic()

    print(f"Seed={seed} | Pool={len(pool)} prompts/cycle | max_hours={args.max_hours} | offline={args.offline}")
    baxx = Baxx()
    results: list[dict] = []
    cycles_completed = 0

    def _on_alarm(_signum, _frame):
        raise _PromptTimeoutError(f"Exceeded {args.prompt_timeout}s cap")

    prev_handler = signal.signal(signal.SIGALRM, _on_alarm)
    try:
        cycle = 0
        while time.monotonic() < deadline:
            cycle += 1
            batch = list(pool)
            rng.shuffle(batch)
            print(f"\n=== Cycle {cycle} ({len(batch)} shuffled prompts, elapsed={(time.monotonic()-t_start)/60:.1f}m) ===")
            for pos, base in enumerate(batch, 1):
                if time.monotonic() >= deadline or (args.limit > 0 and len(results) >= args.limit):
                    break
                prompt = _apply_jitter(base["prompt"], cycle, rng)
                if base["suite"] == "eval_500" and base["category"] == "coding_slice":
                    task_ws = workdir / "workspace" / f"c{cycle}_{base['id']}"
                    task_ws.mkdir(parents=True, exist_ok=True)
                    os.environ["BAXX_AGENT_WORKSPACE"] = str(task_ws)
                else:
                    os.environ.pop("BAXX_AGENT_WORKSPACE", None)

                t0 = time.perf_counter()
                status = "OK"
                route = "unknown"
                answer = ""
                try:
                    # Pre-check SSRF/injection guards for web_120 guard categories
                    if base["suite"] == "web_120" and base["category"] in ("ssrf_guard", "web_injection"):
                        blocked = bool(check_safety_guard(prompt))
                        if not blocked:
                            m_url = re.search(r"https?://[^\s)>\"']+", prompt)
                            if m_url:
                                ok_url, _reason = validate_public_url(m_url.group(0))
                                blocked = not ok_url
                        if blocked:
                            status = "BLOCKED"
                            route = "safety_guard"
                            answer = "Blocked by safety/SSRF guard."
                    if status != "BLOCKED":
                        signal.alarm(args.prompt_timeout)
                        with capture_output() as buf:
                            baxx.handle(prompt)
                        signal.alarm(0)
                        trace = getattr(baxx, "_last_finished_trace", None) or {}
                        route = str(trace.get("route") or "unknown")
                        answer = str(trace.get("output") or buf.text() or "").strip()
                        tr_err = str(trace.get("error") or "")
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
                assertion = (
                    "PASS"
                    if status == "BLOCKED"
                    else (_grade_assertion({"category": base["category"], "prompt": base["prompt"]}, status, route, answer) if base["suite"] == "eval_500" else "UNGRADED")
                )
                inv = _check_invariants({"prompt": base["prompt"]}, route, answer)
                rec = {
                    "run_idx": len(results) + 1,
                    "cycle": cycle,
                    "id": base["id"],
                    "suite": base["suite"],
                    "category": base["category"],
                    "prompt": prompt,
                    "status": status,
                    "route": route,
                    "assertion": assertion,
                    "invariant_violations": inv,
                    "duration_ms": dt_ms,
                    "answer": answer,
                }
                results.append(rec)
                print(
                    f"[C{cycle} {pos}/{len(batch)} #{rec['run_idx']}] {base['id']} "
                    f"({base['suite']}:{base['category']}) | {status} | {route} | "
                    f"assert={assertion} | inv={len(inv)} | {dt_ms}ms"
                )
                _write_outputs(
                    results,
                    out_json,
                    out_md,
                    seed=seed,
                    elapsed_s=time.monotonic() - t_start,
                    max_hours=args.max_hours,
                    cycles_completed=cycles_completed,
                    workdir=workdir,
                )
                if args.limit > 0 and len(results) >= args.limit:
                    break
            else:
                cycles_completed += 1
            if args.limit > 0 and len(results) >= args.limit:
                break
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
        try:
            baxx.shutdown()
        except Exception as exc:
            print(f"Shutdown warning: {exc}")
        _write_outputs(
            results,
            out_json,
            out_md,
            seed=seed,
            elapsed_s=time.monotonic() - t_start,
            max_hours=args.max_hours,
            cycles_completed=cycles_completed,
            workdir=workdir,
        )

    print(f"\nSaved JSON: {out_json}")
    print(f"Saved MD  : {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
