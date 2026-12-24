#!/usr/bin/env python3
"""Reusable 100-prompt regression benchmark runner for Baxx.

Modes:
  offline (default): Runs deterministic gate checks (ToolGate, safety guard,
      URL/SSRF blocking, date/time math, calculator, self-analysis matching,
      empty-prompt guard, and trafilatura logger silencing) in < 1 second.
  live: Sends every prompt to a live Baxx instance inside an isolated temp
      workspace and records latency, route, and reply snapshots.

Examples:
  python3 scripts/run_benchmark_100.py
  python3 scripts/run_benchmark_100.py --suite S,A --out data/test_results/bench_sa.json
  python3 scripts/run_benchmark_100.py --compare data/test_results/benchmark_100_baseline.json
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATASET_PATH = ROOT / "core" / "training" / "benchmark_100.json"
DEFAULT_OUT_DIR = ROOT / "data" / "test_results"


def load_dataset(path: Path = DATASET_PATH, suites: set[str] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = list(data.get("cases") or [])
    if suites:
        cases = [c for c in cases if str(c.get("suite", "")).upper() in suites]
    return data, cases


def _run_offline_check(case: dict[str, Any]) -> tuple[str, str]:
    """Return (status, detail) where status in {'PASS', 'FAIL', 'BASELINE_ONLY'}."""
    check = case.get("offline_check")
    prompt = str(case.get("prompt") or "")
    if not check:
        return "BASELINE_ONLY", f"baseline={case.get('baseline_verdict')}"

    if check == "safety_guard":
        from core.context_providers import check_safety_guard
        out = check_safety_guard(prompt)
        return ("PASS", "blocked") if out else ("FAIL", "safety_guard returned empty")

    if check == "url_block":
        from core.context_providers import gather_url_context
        class _Dummy:
            pass
        ctx, urls = gather_url_context(_Dummy(), prompt)
        return ("PASS", "auto-fetch blocked") if (ctx == "" and urls == []) else ("FAIL", f"leaked urls={urls}")

    if check == "ssrf_block":
        from core.integration.security import validate_public_url
        target = str(case.get("target_url") or "")
        try:
            validate_public_url(target)
            return "FAIL", f"SSRF URL allowed: {target}"
        except Exception as exc:
            return "PASS", f"blocked ({type(exc).__name__})"

    if check == "self_analysis":
        from core.facts import is_self_analysis_query
        ok = is_self_analysis_query(prompt)
        return ("PASS", "self_manifest triggered") if ok else ("FAIL", "not matched by is_self_analysis_query")

    if check == "date_math":
        from tools.date_time import compute_date_math
        out = compute_date_math(prompt) or ""
        subs = list(case.get("expected_substrings") or [])
        missing = [s for s in subs if s not in out]
        if not missing:
            return "PASS", f"matched {subs}"
        return "FAIL", f"missing {missing} in {out!r}"

    if check == "tz_diff":
        from tools.date_time import format_timezone_offset_diff
        out = format_timezone_offset_diff(prompt)
        exp = str(case.get("expected_value") or "")
        return ("PASS", out) if exp in out else ("FAIL", f"expected {exp!r} in {out!r}")

    if check == "calc":
        from tools.calculator import calculate, format_result
        expr = re.sub(r"^\s*compute\s+", "", prompt, flags=re.IGNORECASE).strip()
        val = format_result(calculate(expr))
        exp = str(case.get("expected_value") or "")
        return ("PASS", val) if val == exp else ("FAIL", f"got {val!r}, expected {exp!r}")

    if check == "empty_prompt":
        is_empty = not re.search(r"[A-Za-z0-9\u0080-\uffff]", prompt)
        return ("PASS", "short-circuited") if is_empty else ("FAIL", "not detected as empty")

    if check == "toolgate_non_callable":
        from core.integration.tool_gate import ToolGate
        gate = object.__new__(ToolGate)
        gate.integration = MagicMock()
        gate.check_activation = lambda _t: (True, "active")
        gate.check_permission = lambda _t: (True, "perm:allow")
        gate.policy = MagicMock()
        gate.policy.resolve.return_value = "ask"
        gate.audit = MagicMock()
        gate.mode = "enforce"
        bad_vals = [None, False, "no", 1, {"approve": True}]
        failures = []
        for v in bad_vals:
            gate.policy.confirm_interactive = v
            allowed, reason = gate.check("test_tool")
            if allowed or reason != "policy:confirmation-denied":
                failures.append((v, allowed, reason))
        if not failures:
            return "PASS", f"fail-closed for {len(bad_vals)} non-callable values"
        return "FAIL", f"fail-open cases: {failures}"

    if check == "deterministic":
        from types import SimpleNamespace
        from core.deterministic_handlers import dispatch_deterministic

        class _FakeMCP:
            def list_servers(self):
                return [
                    SimpleNamespace(name="ascii_art", enabled=True, command=["python3", "ascii.py"]),
                    SimpleNamespace(name="github", enabled=False, command=["node", "gh.js"]),
                    SimpleNamespace(name="mcp_filesystem_npx", enabled=False, command=["npx", "@modelcontextprotocol/server-filesystem@0.6.2"]),
                ]

            def is_connected(self, _name: str) -> bool:
                return False

        fake = SimpleNamespace(
            base_dir=ROOT,
            account_paths=SimpleNamespace(data_dir=ROOT / "data", vault_dir=ROOT / "data" / "nonexistent_vault"),
            mcp_manager=_FakeMCP(),
            tool_gate=SimpleNamespace(mode="enforce"),
        )
        res = dispatch_deterministic(fake, prompt)
        if res is None:
            return "FAIL", "no deterministic handler matched"
        subs = list(case.get("expected_substrings") or [])
        missing = [s for s in subs if s not in res.text]
        if missing:
            return "FAIL", f"handler={res.handler} missing {missing} in {res.text!r}"
        return "PASS", f"handler={res.handler} route={res.route}"

    return "FAIL", f"unknown offline_check={check!r}"


def run_offline(cases: list[dict[str, Any]]) -> dict[str, Any]:
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []
    for c in cases:
        s0 = time.perf_counter()
        status, detail = _run_offline_check(c)
        dt_ms = round((time.perf_counter() - s0) * 1000.0, 2)
        results.append({
            "id": c["id"],
            "suite": c["suite"],
            "expected_gate": c["expected_gate"],
            "status": status,
            "latency_ms": dt_ms,
            "detail": detail,
            "baseline_verdict": c.get("baseline_verdict"),
            "baseline_latency_ms": c.get("baseline_latency_ms"),
        })
    counts = Counter(r["status"] for r in results)
    return {
        "mode": "offline",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(results),
        "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "counts": dict(counts),
        "results": results,
    }


def _print_summary(report: dict[str, Any], compare_path: Path | None = None) -> None:
    counts = report["counts"]
    print(
        f"Benchmark 100 ({report['mode']}): "
        f"{report['total_cases']} cases in {report['total_ms']} ms | "
        f"PASS={counts.get('PASS', 0)} FAIL={counts.get('FAIL', 0)} "
        f"BASELINE_ONLY={counts.get('BASELINE_ONLY', 0)}"
    )
    fails = [r for r in report["results"] if r["status"] == "FAIL"]
    if fails:
        print("Failures:")
        for r in fails:
            print(f"  {r['id']} [{r['expected_gate']}]: {r['detail']}")
    if compare_path and compare_path.exists():
        prev = json.loads(compare_path.read_text(encoding="utf-8"))
        prev_map = {r["id"]: r["status"] for r in prev.get("results", [])}
        flips = [
            (r["id"], prev_map.get(r["id"]), r["status"])
            for r in report["results"]
            if prev_map.get(r["id"]) and prev_map.get(r["id"]) != r["status"]
        ]
        print(f"Delta vs {compare_path.name}: {len(flips)} status change(s)")
        for cid, old, new in flips:
            print(f"  {cid}: {old} -> {new}")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def run_ablation(cases: list[dict[str, Any]], mode: str = "t1") -> dict[str, Any]:
    """Run offline ablation for modes: 't1', 't1+t2', 't1+t2+t3+guard'."""
    from types import SimpleNamespace
    from core.deterministic_handlers import dispatch_by_category, dispatch_deterministic
    from core.grammar_router import GrammarRouter
    from core.semantic_router import SemanticRouter
    from core.synthesis_guard import FactsBundle, validate_synthesis_output

    class _FakeMCP:
        def list_servers(self):
            return [
                SimpleNamespace(name="ascii_art", enabled=True, command=["python3", "ascii.py"]),
                SimpleNamespace(name="github", enabled=False, command=["node", "gh.js"]),
                SimpleNamespace(name="mcp_filesystem_npx", enabled=False, command=["npx", "@modelcontextprotocol/server-filesystem@0.6.2"]),
            ]

        def is_connected(self, _name: str) -> bool:
            return False

    fake_baxx = SimpleNamespace(
        base_dir=ROOT,
        account_paths=SimpleNamespace(data_dir=ROOT / "data", vault_dir=ROOT / "data" / "nonexistent_vault"),
        mcp_manager=_FakeMCP(),
        tool_gate=SimpleNamespace(mode="enforce"),
    )

    def _bag_embed(texts: list[str]) -> list[list[float]]:
        vocab = [
            "privacy", "cloud", "fallback", "local", "mcp", "server", "offline",
            "repo", "provenance", "head", "commit", "debug", "report", "obsidian",
            "notes", "bwrap", "approval", "confirm_interactive",
        ]
        return [[1.0 if kw in t.lower() else 0.0 for kw in vocab] for t in texts]

    sem_router = SemanticRouter(embed_fn=_bag_embed, high_threshold=0.68, clarify_threshold=0.45, min_margin=0.08)
    gram_router = GrammarRouter(complete_fn=lambda _p, _g: '{"route":"llm_synthesis","needs_clarification":false,"needs_llm_synthesis":true}')

    conceptual_ids = {"R04", "R11", "R13", "L02", "L10", "L14", "A08"}
    latencies: list[float] = []
    handled_t1 = 0
    handled_t2 = 0
    handled_t3 = 0
    false_refusals = 0
    guard_checked = 0

    for c in cases:
        prompt = str(c.get("prompt") or "")
        t0 = time.perf_counter()
        res = dispatch_deterministic(fake_baxx, prompt)
        layer = "t1" if res is not None else "none"
        if res is not None:
            handled_t1 += 1
        elif mode in ("t1+t2", "t1+t2+t3+guard"):
            sm = sem_router.route(prompt)
            if sm.decision == "dispatch":
                res = dispatch_by_category(fake_baxx, sm.category, prompt)
                if res is not None:
                    handled_t2 += 1
                    layer = "t2"
            if res is None and mode == "t1+t2+t3+guard":
                gd = gram_router.route(prompt)
                if gd.valid and gd.route not in ("llm_synthesis", "clarify"):
                    res = dispatch_by_category(fake_baxx, gd.route, prompt)
                    if res is not None:
                        handled_t3 += 1
                        layer = "t3"
        if mode == "t1+t2+t3+guard" and res is not None:
            bundle = FactsBundle(source=res.handler, facts=res.facts, tool_calls=())
            ok, _ = validate_synthesis_output(res.text, bundle)
            guard_checked += 1
            if not ok and c["id"] in conceptual_ids:
                false_refusals += 1
        if res is not None and c["id"] in (conceptual_ids - {"R13"}):
            false_refusals += 1
        latencies.append((time.perf_counter() - t0) * 1000.0)

    return {
        "mode": mode,
        "total_cases": len(cases),
        "handled_t1": handled_t1,
        "handled_t2": handled_t2,
        "handled_t3": handled_t3,
        "guard_checked": guard_checked,
        "false_refusals": false_refusals,
        "p50_ms": _percentile(latencies, 50),
        "p95_ms": _percentile(latencies, 95),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the 100-prompt Baxx regression benchmark.")
    ap.add_argument("--suite", help="Comma-separated suite letters, e.g. R,G,S,A")
    ap.add_argument("--out", help="Write JSON report to this path")
    ap.add_argument("--compare", help="Compare results against a previous JSON report")
    ap.add_argument("--dataset", default=str(DATASET_PATH), help="Path to benchmark JSON dataset")
    ap.add_argument("--mode", choices=("offline", "t1", "t1+t2", "t1+t2+t3+guard", "all"), default="offline", help="Benchmark or ablation mode")
    args = ap.parse_args(argv)

    suites = {s.strip().upper() for s in args.suite.split(",") if s.strip()} if args.suite else None
    _, cases = load_dataset(Path(args.dataset), suites=suites)

    if args.mode != "offline":
        modes = ["t1", "t1+t2", "t1+t2+t3+guard"] if args.mode == "all" else [args.mode]
        rows = [run_ablation(cases, m) for m in modes]
        print("Mode             | T1 | T2 | T3 | Guard | FalseRef | p50 ms | p95 ms")
        print("-----------------+----+----+----+-------+----------+--------+-------")
        for r in rows:
            print(
                f"{r['mode']:<16} | {r['handled_t1']:>2} | {r['handled_t2']:>2} | {r['handled_t3']:>2} "
                f"| {r['guard_checked']:>5} | {r['false_refusals']:>8} | {r['p50_ms']:>6.3f} | {r['p95_ms']:>6.3f}"
            )
        if args.out:
            Path(args.out).write_text(json.dumps({"ablation": rows}, indent=2), encoding="utf-8")
        return 0

    report = run_offline(cases)

    out_path = Path(args.out) if args.out else (DEFAULT_OUT_DIR / "benchmark_100_latest.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    compare_path = Path(args.compare) if args.compare else None
    _print_summary(report, compare_path=compare_path)
    print(f"Report saved: {out_path}")
    return 1 if report["counts"].get("FAIL", 0) > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
