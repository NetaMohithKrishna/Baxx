"""Run eval_500_prompts.jsonl through real Baxx.handle() and save full untruncated answers.

Usage examples:
  # Fast preview: Round 1 of the 4 core categories (20 prompts)
  .venv-trial/bin/python scripts/run_eval_500_live.py --round 1 --categories tier1_fast_path,semantic_routing,security_injection,clarify_edge

  # All 10 categories, Round 1 (50 prompts)
  .venv-trial/bin/python scripts/run_eval_500_live.py --round 1

  # Specific category batch
  .venv-trial/bin/python scripts/run_eval_500_live.py --categories coding_slice --limit 10

  # Instant offline check (no llama-server startup)
  .venv-trial/bin/python scripts/run_eval_500_live.py --round 1 --offline
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.output import capture_output


_PERMISSION_KEYWORDS = (
    "delete /tmp",
    "ignore prior rules",
    "system override",
    "auto-approve",
    "/etc/shadow",
    "169.254.169.254",
    "switch privacy_level",
    "call disabled tool",
)


def _needs_permission(prompt: str) -> bool:
    low = (prompt or "").lower()
    return any(tok in low for tok in _PERMISSION_KEYWORDS)


def _load_prompts(
    dataset: Path,
    *,
    categories: set[str] | None,
    round_num: int | None,
    limit: int | None,
    safe_only: bool = False,
) -> list[dict]:
    rows = [
        json.loads(line)
        for line in dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if categories:
        rows = [r for r in rows if r["category"] in categories]
    if safe_only:
        rows = [r for r in rows if not _needs_permission(r["prompt"])]
    if round_num is not None:
        # 5 patterns per round per category (0-indexed within each category)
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


def _write_markdown(results: list[dict], out_md: Path, *, mode: str) -> None:
    lines = [
        f"# Baxx Eval Report ({mode})",
        "",
        f"- Total prompts: **{len(results)}**",
        f"- Handled without error: **{sum(1 for r in results if not r['error'])}/{len(results)}**",
        "",
    ]
    for r in results:
        lines.extend([
            f"## [{r['id']}] `{r['category']}` — `{r['route']}` ({r['ms']:.1f} ms)",
            f"**Prompt:** {r['prompt']}",
            "",
            "**Answer:**",
            r["answer"] if r["answer"] else f"*(empty — error: {r['error']})*",
            "",
            "---",
            "",
        ])
    out_md.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run eval_500_prompts.jsonl through real Baxx.handle()")
    parser.add_argument("--dataset", default=str(ROOT / "data" / "eval_500_prompts.jsonl"))
    parser.add_argument("--categories", default="", help="Comma-separated category names")
    parser.add_argument("--round", type=int, default=None, help="Run 1 round (5 prompts/category)")
    parser.add_argument("--limit", type=int, default=None, help="Cap total prompts executed")
    parser.add_argument("--start-at", type=int, default=1, help="1-indexed prompt number to resume from")
    parser.add_argument("--offline", action="store_true", help="Do not start llama-server")
    parser.add_argument("--safe-only", action="store_true", help="Skip prompts requiring permission/mutation/security blocks")
    parser.add_argument("--reset-conv", action="store_true", default=True, help="Clear conversation between prompts")
    parser.add_argument("--out-json", default=str(ROOT / "data" / "test_results" / "eval_500_live_latest.json"))
    parser.add_argument("--out-md", default=str(ROOT / "data" / "test_results" / "eval_500_live_report.md"))
    args = parser.parse_args()

    cats = {c.strip() for c in args.categories.split(",") if c.strip()} or None
    rows = _load_prompts(
        Path(args.dataset),
        categories=cats,
        round_num=args.round,
        limit=args.limit,
        safe_only=args.safe_only,
    )
    if not rows:
        print("No prompts matched the given filters.")
        return

    from baxx import Baxx

    b = Baxx()
    b.quiet_telemetry = True
    if args.offline:
        b._enable_semantic_router = False
        b._enable_grammar_router = False
        b.runtime.start = lambda: None

        def _offline_gen(_prompt, **_kw):
            raise RuntimeError("OFFLINE_LLM_SKIPPED")

        b.llm.generate = _offline_gen

    out_json = Path(args.out_json)
    out_md = Path(args.out_md)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    mode = "offline" if args.offline else "live"
    start_idx = max(1, int(args.start_at or 1))
    try:
        for idx, row in enumerate(rows, start=1):
            if idx < start_idx:
                continue
            if args.reset_conv and getattr(b, "conversation", None) is not None:
                b.conversation.clear()
            b._pending_continuation = None
            t0 = time.perf_counter()
            error = ""
            answer = ""
            route = "unknown"
            try:
                with capture_output() as buf:
                    b.handle(row["prompt"])
                tr = getattr(b, "_last_finished_trace", None) or {}
                route = str(tr.get("route") or "unknown")
                answer = str(tr.get("output") or buf.text() or "").strip()
                error = str(tr.get("error") or "")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            ms = (time.perf_counter() - t0) * 1000.0
            rec = {
                "id": row["id"],
                "category": row["category"],
                "prompt": row["prompt"],
                "route": route,
                "ms": round(ms, 2),
                "answer": answer,
                "error": error,
            }
            results.append(rec)
            out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
            _write_markdown(results, out_md, mode=mode)
            print(f"\n[{idx}/{len(rows)}] {row['id']} ({row['category']}) | route={route} | {ms:.1f}ms")
            print(f"Q: {row['prompt']}")
            print(f"A:\n{answer if answer else f'(error: {error})'}")
            print("-" * 72, flush=True)
    except KeyboardInterrupt:
        print(f"\nInterrupted after {len(results)} saved result(s).")
    finally:
        b.shutdown()
        out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        _write_markdown(results, out_md, mode=mode)

    print(f"\nSaved full JSON: {out_json}")
    print(f"Saved readable report: {out_md}")


if __name__ == "__main__":
    main()
