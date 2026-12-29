"""A/B matrix benchmark comparing 4 real web/fetch stacks across categories.

Configs:
  A_default_searxng : SearXNG + Fast HTTP -> Obscura/Crawl4AI fallback (<200 ch)
  B_obscura_first   : SearXNG + Obscura first -> Fast HTTP -> Crawl4AI fallback
  C_fast_http_only  : SearXNG + Fast HTTP only (no JS fallback)
  D_no_searxng      : No SearXNG (APIs/DDGS) + Fast HTTP -> Obscura/Crawl4AI

Usage:
  .venv-trial/bin/python scripts/ab_matrix_web.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.output import capture_output
from scripts.run_eval_500_isolated import _install_isolated_env, _install_non_interactive_input
from scripts.run_web_credibility_eval import WEB_CASES

SLICE_IDS = (
    "W01", "W04",  # search_cite
    "W13", "W16",  # credibility
    "W21", "W25",  # freshness
    "W33",         # fact_check
    "W46", "W50",  # cross_source
    "W71",         # edge_recovery
    "W81",         # url_extraction
    "W106",        # web_apis
)

CONFIGS: list[tuple[str, dict[str, str]]] = [
    ("A_default_searxng", {"BAXX_SEARXNG_URL": "http://127.0.0.1:8888", "BAXX_OBSCURA_FIRST": "0", "BAXX_RICH_FETCH_FALLBACK": "1"}),
    ("B_obscura_first",   {"BAXX_SEARXNG_URL": "http://127.0.0.1:8888", "BAXX_OBSCURA_FIRST": "1", "BAXX_RICH_FETCH_FALLBACK": "1"}),
    ("C_fast_http_only",  {"BAXX_SEARXNG_URL": "http://127.0.0.1:8888", "BAXX_OBSCURA_FIRST": "0", "BAXX_RICH_FETCH_FALLBACK": "0"}),
    ("D_no_searxng",      {"BAXX_SEARXNG_URL": "",                      "BAXX_OBSCURA_FIRST": "0", "BAXX_RICH_FETCH_FALLBACK": "1"}),
]

_URL_RE = re.compile(r"https?://[^\s)>\"'\]]+")


def _run_config(cfg_name: str, env_overrides: dict[str, str], cases: list[dict]) -> list[dict]:
    wd = Path(f"/tmp/baxx_ab_{cfg_name}")
    if wd.exists():
        shutil.rmtree(wd, ignore_errors=True)
    _install_isolated_env(wd)
    _install_non_interactive_input()
    for k, v in env_overrides.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)

    from baxx import Baxx

    rows: list[dict] = []
    b = Baxx()
    try:
        for wc in cases:
            t0 = time.perf_counter()
            err = ""
            try:
                with capture_output() as buf:
                    b.handle(wc["prompt"])
                tr = getattr(b, "_last_finished_trace", None) or {}
                route = str(tr.get("route") or "unknown")
                ans = str(tr.get("output") or buf.text() or "").strip()
                err = str(tr.get("error") or "")
            except Exception as exc:
                route = "error"
                ans = ""
                err = f"{type(exc).__name__}: {exc}"
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            urls = sorted(set(_URL_RE.findall(ans)))
            low = ans.lower()
            honest = any(p in low for p in ("cannot verify", "not expose", "no official", "unavailable", "fictional", "not found"))
            status = "ERROR" if err else ("PASS" if (urls or honest) else "WARN_UNCITED")
            rows.append({
                "config": cfg_name,
                "id": wc["id"],
                "group": wc["group"],
                "status": status,
                "route": route,
                "ms": dt_ms,
                "urls": len(urls),
                "chars": len(ans),
                "error": err,
                "preview": ans.replace("\n", " ")[:180],
            })
            print(f"[{cfg_name:18s}] {wc['id']} ({wc['group']:14s}) | {status:12s} | {route:16s} | urls={len(urls)} | {dt_ms:7.1f}ms")
    finally:
        b.shutdown()
    return rows


def main() -> int:
    case_map = {c["id"]: c for c in WEB_CASES}
    cases = [case_map[i] for i in SLICE_IDS if i in case_map]
    all_rows: list[dict] = []
    summaries: list[dict] = []

    for cfg_name, env_map in CONFIGS:
        print(f"\n=== Running {cfg_name} ({len(cases)} prompts) ===")
        res = _run_config(cfg_name, env_map, cases)
        all_rows.extend(res)
        lats = sorted(r["ms"] for r in res)
        n = len(lats)
        summaries.append({
            "config": cfg_name,
            "pass": sum(1 for r in res if r["status"] == "PASS"),
            "warn": sum(1 for r in res if r["status"] == "WARN_UNCITED"),
            "error": sum(1 for r in res if r["status"] == "ERROR"),
            "avg_s": round(sum(lats) / max(1, n) / 1000.0, 2),
            "p50_s": round(lats[n // 2] / 1000.0, 2) if n else 0.0,
            "max_s": round(lats[-1] / 1000.0, 2) if n else 0.0,
            "avg_urls": round(sum(r["urls"] for r in res) / max(1, n), 2),
            "avg_chars": round(sum(r["chars"] for r in res) / max(1, n), 0),
        })

    out_json = ROOT / "data" / "test_results" / "ab_matrix_web_latest.json"
    out_md = ROOT / "data" / "test_results" / "ab_matrix_web_report.md"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps({"summaries": summaries, "rows": all_rows}, indent=2) + "\n", encoding="utf-8")

    md = [
        "# Web/Fetch A/B Matrix Benchmark (12 Stratified Prompts × 4 Configs)",
        "",
        "| Config | PASS | WARN | ERROR | Avg (s) | p50 (s) | Max (s) | Avg URLs | Avg Chars |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        md.append(
            f"| `{s['config']}` | **{s['pass']}** | {s['warn']} | {s['error']} "
            f"| {s['avg_s']} | {s['p50_s']} | {s['max_s']} | {s['avg_urls']} | {int(s['avg_chars'])} |"
        )
    out_md.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n" + "\n".join(md))
    print(f"\nSaved: {out_json} & {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
