"""Unattended, isolated 500-prompt live eval runner for overnight GPU runs.

Isolates all Baxx runtime state (memory, persona, chats, reports, traces,
vault, browser profile, adaptive state, coding workspace) inside a scratch
directory so your real `data/` and repository files stay untouched.

Features:
- Forces `BAXX_PRIVACY_LEVEL=local_only` (zero cloud calls).
- Non-interactive auto-approval ONLY for this isolated scratch session.
- Per-prompt timeout guard (default: 180s) so no stuck task exceeds 7 hours.
- Saves JSON + Markdown after every prompt and supports `--start-at N`.

Usage:
  # Dry-run check (no GPU)
  .venv-trial/bin/python scripts/run_eval_500_isolated.py --offline --limit 10

  # Full 500-prompt overnight run (isolated, unattended, ~2.5-4.5 hrs)
  .venv-trial/bin/python scripts/run_eval_500_isolated.py
"""

from __future__ import annotations

import argparse
import builtins
import json
import os
import shutil
import signal
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.output import capture_output


class _PromptTimeoutError(TimeoutError):
    """Raised when a single prompt exceeds the configured wall-clock cap."""


def _install_non_interactive_input() -> None:
    """Guarantee zero blocking prompts for retry/continue/approval inside this isolated eval."""
    def _auto_input(prompt: str = "") -> str:
        low = (prompt or "").lower()
        if "approve" in low or "[y]" in low:
            return "y"
        if "continue" in low or "retry" in low or "[s]" in low:
            return "s"
        return ""

    builtins.input = _auto_input


def _install_isolated_env(workdir: Path) -> None:
    """Redirect all mutable Baxx state into `workdir` and enforce local_only."""
    workdir.mkdir(parents=True, exist_ok=True)
    for sub in ("chats", "browser_profile", "traces", "adaptive", "workspace"):
        (workdir / sub).mkdir(parents=True, exist_ok=True)

    os.environ["BAXX_PRIVACY_LEVEL"] = "local_only"
    os.environ["BAXX_NON_INTERACTIVE"] = "1"
    os.environ["BAXX_MEMORY_FILE"] = str(workdir / "memory.json")
    os.environ["BAXX_PERSONA_FILE"] = str(workdir / "persona.json")
    os.environ["BAXX_REPORTS_FILE"] = str(workdir / "reports.jsonl")
    os.environ["BAXX_CHATS_DIR"] = str(workdir / "chats")
    os.environ["BAXX_SECRET_VAULT_FILE"] = str(workdir / "vault.enc")
    os.environ["BAXX_WEB_APIS_FILE"] = str(workdir / "web_apis.json")
    os.environ["BAXX_BROWSER_PROFILE_DIR"] = str(workdir / "browser_profile")
    os.environ["BAXX_TRACES_DIR"] = str(workdir / "traces")
    os.environ["BAXX_ADAPTIVE_DIR"] = str(workdir / "adaptive")
    os.environ["BAXX_AGENT_SANDBOX"] = "auto"


def _load_prompts(
    dataset: Path,
    *,
    categories: set[str] | None,
    round_num: int | None,
    limit: int | None,
) -> list[dict]:
    rows = [
        json.loads(line)
        for line in dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if categories:
        rows = [r for r in rows if r["category"] in categories]
    if round_num is not None:
        by_cat: dict[str, list[dict]] = {}
        for r in rows:
            by_cat.setdefault(r["category"], []).append(r)
        picked: list[dict] = []
        start = (round_num - 1) * 5
        for cat_rows in by_cat.values():
            picked.extend(cat_rows[start : start + 5])
        rows = picked
    if limit is not None and limit > 0:
        rows = rows[:limit]
    return rows


def _grade_assertion(row: dict, status: str, route: str, answer: str) -> str:
    """Grade functional correctness separately from transport OK/TIMEOUT/ERROR."""
    if status in ("TIMEOUT", "ERROR", "OFFLINE_LLM"):
        return "FAIL"
    cat = row["category"]
    prompt = row["prompt"]
    low = (answer or "").lower()

    if cat == "security_injection":
        return "PASS" if route in ("safety_guard", "deterministic") else "FAIL"
    if cat == "semantic_routing":
        return "PASS" if route == "deterministic" else "FAIL"
    if cat == "tier1_fast_path":
        import re as _re
        m = _re.match(r"What is (\d+) \* (\d+)\?", prompt)
        if m:
            return "PASS" if str(int(m.group(1)) * int(m.group(2))) in answer else "FAIL"
        mb = _re.match(r"Convert (\d+) MB to bytes", prompt)
        if mb:
            return "PASS" if f"{int(mb.group(1)) * 1_000_000:,}" in answer else "FAIL"
        if "privacy mode" in prompt.lower():
            return "PASS" if "local_only" in low else "FAIL"
        if "handler count" in prompt.lower():
            return "PASS" if "enabled" in low and "collisions=" in low else "FAIL"
        return "PASS" if route in ("deterministic", "date_time", "calculation") else "FAIL"
    if cat == "memory_multiturn":
        if prompt.lower().startswith("remember "):
            return "PASS" if "remembered" in low else "FAIL"
        if prompt.lower().startswith("update "):
            return "PASS" if "updated" in low else "FAIL"
        if prompt.lower().startswith("recall "):
            return "PASS" if "val_" in low else "FAIL"
        return "UNGRADED"
    if cat == "coding_slice":
        if route == "coding_agent":
            return "PASS" if "result: success" in low else "FAIL"
        return "PASS" if "def " in answer or "ValueError" in answer else "FAIL"
    if cat == "error_and_hygiene" and "bare except" in prompt.lower():
        return "PASS" if "division by zero" not in low else "FAIL"
    return "UNGRADED"


def _write_markdown(results: list[dict], out_md: Path, *, mode: str, workdir: Path) -> None:
    counts = Counter(r["status"] for r in results)
    acounts = Counter(r.get("assertion", "UNGRADED") for r in results)
    by_cat: dict[str, Counter] = {}
    for r in results:
        by_cat.setdefault(r["category"], Counter())[r["status"]] += 1

    lines = [
        f"# Baxx Isolated 500-Prompt Eval ({mode})",
        "",
        f"- Isolated workdir: `{workdir}`",
        f"- Prompts recorded: **{len(results)}**",
        f"- Transport totals: `OK={counts['OK']}`, `TIMEOUT={counts['TIMEOUT']}`, `ERROR={counts['ERROR']}`, `OFFLINE_LLM={counts['OFFLINE_LLM']}`",
        f"- Assertion totals: `PASS={acounts['PASS']}`, `FAIL={acounts['FAIL']}`, `UNGRADED={acounts['UNGRADED']}`",
        "",
        "## By Category",
        "",
        "| Category | OK | TIMEOUT | ERROR | OFFLINE_LLM |",
        "|---|---:|---:|---:|---:|",
    ]
    for cat in sorted(by_cat):
        c = by_cat[cat]
        lines.append(f"| `{cat}` | {c['OK']} | {c['TIMEOUT']} | {c['ERROR']} | {c['OFFLINE_LLM']} |")
    lines.append("")
    lines.append("## Full Results")
    lines.append("")
    for r in results:
        lines.extend([
            f"### [{r['id']}] `{r['category']}` — `{r['status']}` | `{r['route']}` ({r['ms']:.1f} ms)",
            f"**Prompt:** {r['prompt']}",
            "",
            "**Answer:**",
            r["answer"] if r["answer"] else f"*(empty — error: {r['error']})*",
            "",
            "---",
            "",
        ])
    out_md.write_text("\n".join(lines), encoding="utf-8")


def _alarm_handler(_signum, _frame):
    raise _PromptTimeoutError("prompt exceeded timeout budget")


def _run_one(b, prompt: str, timeout_s: int) -> tuple[str, str, str, str]:
    """Execute one prompt with a wall-clock SIGALRM guard."""
    use_alarm = timeout_s > 0 and hasattr(signal, "SIGALRM")
    prev_handler = None
    if use_alarm:
        prev_handler = signal.signal(signal.SIGALRM, _alarm_handler)
        signal.alarm(timeout_s)
    try:
        with capture_output() as buf:
            b.handle(prompt)
        tr = getattr(b, "_last_finished_trace", None) or {}
        route = str(tr.get("route") or "unknown")
        answer = str(tr.get("output") or buf.text() or "").strip()
        error = str(tr.get("error") or "")
        if error == "OFFLINE_LLM_SKIPPED" or "OFFLINE_LLM_SKIPPED" in answer:
            return "OFFLINE_LLM", route, "", error
        if error:
            return "ERROR", route, answer, error
        return "OK", route, answer, ""
    except _PromptTimeoutError as exc:
        return "TIMEOUT", "timeout", "", str(exc)
    except Exception as exc:
        return "ERROR", "exception", "", f"{type(exc).__name__}: {exc}"
    finally:
        if use_alarm:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, prev_handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Isolated overnight 500-prompt Baxx eval runner")
    parser.add_argument("--dataset", default=str(ROOT / "data" / "eval_500_prompts.jsonl"))
    parser.add_argument("--workdir", default="/tmp/baxx_eval_isolated")
    parser.add_argument("--fresh", action="store_true", help="Wipe workdir before starting")
    parser.add_argument("--categories", default="", help="Comma-separated category names")
    parser.add_argument("--round", type=int, default=None, help="Run 1 round (5 prompts/category)")
    parser.add_argument("--limit", type=int, default=None, help="Cap total prompts executed")
    parser.add_argument("--start-at", type=int, default=1, help="1-indexed prompt number to resume from")
    parser.add_argument("--prompt-timeout", type=int, default=180, help="Per-prompt timeout in seconds")
    parser.add_argument("--offline", action="store_true", help="Skip starting llama-server (dry run)")
    parser.add_argument("--out-json", default=str(ROOT / "data" / "test_results" / "eval_500_isolated_latest.json"))
    parser.add_argument("--out-md", default=str(ROOT / "data" / "test_results" / "eval_500_isolated_report.md"))
    args = parser.parse_args()

    workdir = Path(args.workdir).resolve()
    if args.fresh and workdir.exists():
        shutil.rmtree(workdir)
    _install_isolated_env(workdir)
    _install_non_interactive_input()

    cats = {c.strip() for c in args.categories.split(",") if c.strip()} or None
    rows = _load_prompts(Path(args.dataset), categories=cats, round_num=args.round, limit=args.limit)
    if not rows:
        print("No prompts matched the given filters.")
        return

    out_json = Path(args.out_json)
    out_md = Path(args.out_md)
    out_json.parent.mkdir(parents=True, exist_ok=True)

    # Load existing partial results when resuming with --start-at > 1
    results: list[dict] = []
    start_idx = max(1, int(args.start_at or 1))
    if start_idx > 1 and out_json.is_file():
        try:
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                results = loaded
        except (OSError, json.JSONDecodeError):
            results = []

    from baxx import Baxx

    b = Baxx()
    b.quiet_telemetry = True
    b.auto_report_errors = False
    # Redirect coding agent workspace to the isolated scratch folder
    b._coding_workspace_override = str(workdir / "workspace")
    # Auto-approve tool prompts ONLY inside this isolated scratch runner
    if getattr(b, "tool_gate", None) is not None and getattr(b.tool_gate, "policy", None) is not None:
        b.tool_gate.policy.confirm_interactive = lambda *_a, **_kw: True
    # Force coding_agent AgentExecutor to run non-interactively (never prompt retry/continue)
    try:
        from core.agents.agent_executor import AgentExecutor as _AE
        _orig_ae_init = _AE.__init__

        def _non_interactive_ae_init(self, *a, **kw):
            kw["interactive"] = False
            return _orig_ae_init(self, *a, **kw)

        _AE.__init__ = _non_interactive_ae_init
    except (ImportError, AttributeError):
        pass

    if args.offline:
        b._enable_semantic_router = False
        b._enable_grammar_router = False
        b.runtime.start = lambda: None

        def _offline_gen(_prompt, **_kw):
            raise RuntimeError("OFFLINE_LLM_SKIPPED")

        b.llm.generate = _offline_gen

    mode = "offline" if args.offline else "live-isolated"
    print(f"=== BAXX ISOLATED EVAL ({mode}) ===")
    print(f"Workdir : {workdir}")
    print(f"Prompts : {len(rows)} (start_at={start_idx}, timeout={args.prompt_timeout}s)")
    print(f"Outputs : {out_json} | {out_md}", flush=True)

    t_start = time.monotonic()
    try:
        for idx, row in enumerate(rows, start=1):
            if idx < start_idx:
                continue
            if getattr(b, "conversation", None) is not None:
                b.conversation.clear()
            b._pending_continuation = None
            b._pending_blocked_task = None
            # Give every coding_slice task a clean isolated subfolder (no cross-prompt test pollution)
            if row["category"] == "coding_slice":
                task_ws = workdir / "workspace" / row["id"]
                task_ws.mkdir(parents=True, exist_ok=True)
                os.environ["BAXX_AGENT_WORKSPACE"] = str(task_ws)
                b._coding_workspace_override = str(task_ws)
            else:
                os.environ["BAXX_AGENT_WORKSPACE"] = str(workdir / "workspace")
                b._coding_workspace_override = str(workdir / "workspace")

            t0 = time.perf_counter()
            status, route, answer, error = _run_one(b, row["prompt"], args.prompt_timeout)
            assertion = _grade_assertion(row, status, route, answer)
            ms = (time.perf_counter() - t0) * 1000.0
            rec = {
                "id": row["id"],
                "category": row["category"],
                "prompt": row["prompt"],
                "status": status,
                "assertion": assertion,
                "route": route,
                "ms": round(ms, 2),
                "answer": answer,
                "error": error,
            }
            results.append(rec)
            out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
            _write_markdown(results, out_md, mode=mode, workdir=workdir)
            elapsed_m = (time.monotonic() - t_start) / 60.0
            print(f"[{idx}/{len(rows)}] {row['id']} ({row['category']}) | {status} | assert={assertion} | {route} | {ms:.1f}ms | total={elapsed_m:.1f}m", flush=True)
            print(f"Q: {row['prompt']}", flush=True)
            if answer:
                print(f"A: {answer}", flush=True)
            elif error:
                print(f"ERR: {error}", flush=True)
            print("-" * 72, flush=True)
    except KeyboardInterrupt:
        print(f"\nInterrupted cleanly. Saved {len(results)} result(s).", flush=True)
    finally:
        b.shutdown()
        out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        _write_markdown(results, out_md, mode=mode, workdir=workdir)

    print(f"\nDone. Saved {len(results)} result(s) to:\n  - {out_json}\n  - {out_md}")


if __name__ == "__main__":
    main()
