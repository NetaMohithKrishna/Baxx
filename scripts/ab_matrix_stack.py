"""Three-part A/B matrix benchmark for Baxx's local stack.

Matrices:
  1. llm    : Qwen2.5-7B inference configs (base / cache-reuse / draft-4 / draft-8)
  2. coding : Coding agent staying on Qwen2.5-7B vs auto-swapping to Qwen2.5-Coder-7B
  3. rag    : PDF extraction fidelity & speed (pymupdf4llm vs pypdf)

Usage:
  .venv-trial/bin/python scripts/ab_matrix_stack.py
  .venv-trial/bin/python scripts/ab_matrix_stack.py --suite rag
  .venv-trial/bin/python scripts/ab_matrix_stack.py --suite llm
  .venv-trial/bin/python scripts/ab_matrix_stack.py --suite coding
  .venv-trial/bin/python scripts/ab_matrix_stack.py --suite rag --pdf /path/to/sample.pdf
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.output import capture_output
from scripts.run_eval_500_isolated import _install_isolated_env, _install_non_interactive_input
from tools.rag_extract import extract_text_from_upload

LLM_CONFIGS: list[tuple[str, dict[str, str]]] = [
    ("A_base",   {"BAXX_CACHE_REUSE": "0",   "BAXX_DRAFT_MODEL": "0", "BAXX_DRAFT_N_MAX": "0"}),
    ("B_cache",  {"BAXX_CACHE_REUSE": "256", "BAXX_DRAFT_MODEL": "0", "BAXX_DRAFT_N_MAX": "0"}),
    ("C_draft4", {"BAXX_CACHE_REUSE": "256", "BAXX_DRAFT_MODEL": "",  "BAXX_DRAFT_N_MAX": "4"}),
    ("D_draft8", {"BAXX_CACHE_REUSE": "256", "BAXX_DRAFT_MODEL": "",  "BAXX_DRAFT_N_MAX": "8"}),
]

LLM_PROMPTS: list[tuple[str, str]] = [
    ("L01_short_qa", "Explain the difference between a process and a thread in 3 concise sentences."),
    ("L02_followup", "Give a concrete Python example illustrating the difference you just explained."),
    ("L03_bulk_list", "List 20 practical Python debugging tips, numbered 1 to 20."),
    ("L04_strict_json", 'Return ONLY valid JSON (no markdown fences, no prose): {"ok": true, "items": ["a", "b", "c"], "count": 3}'),
    ("L05_reasoning", "If a cache has a 90% hit rate where a hit takes 2 ms and a miss takes 42 ms, what is the average access latency? Show steps."),
    ("L06_summary", "Summarize in 4 bullet points why SQLite FTS5 paired with vector search outperforms either method alone for local RAG."),
]

CODING_CONFIGS: list[tuple[str, dict[str, str]]] = [
    ("A_general_7b", {"BAXX_CODER_MODEL": str(ROOT / "models" / "__disabled_coder__.gguf")}),
    ("B_coder_7b",   {"BAXX_CODER_MODEL": ""}),
]

CODING_TASKS: list[tuple[str, str, list[str]]] = [
    ("C01_clamp", "Create clamp_util.py with clamp(val, low, high) raising ValueError if low > high, plus pytest tests in test_clamp_util.py, and run pytest.", ["clamp_util.py", "def clamp"]),
    ("C02_safe_path", "Create path_guard.py with is_safe_subpath(root, target) that rejects path traversal like ../secret.txt, plus pytest tests.", ["path_guard.py", "def is_safe_subpath"]),
    ("C03_parse_kv", "Create kv_parser.py with parse_kv_lines(text) returning a dict ignoring blank/# comment lines, plus pytest tests.", ["kv_parser.py", "def parse_kv_lines"]),
    ("C04_retry_helper", "Create retry_util.py with retry_once(fn) that retries once on RuntimeError and re-raises on the second failure, plus pytest tests.", ["retry_util.py", "def retry_once"]),
]


def _gpu_vram_used_mb() -> int | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        ).strip()
        first = out.splitlines()[0].strip() if out else ""
        return int(first) if first.isdigit() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _percentile(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * p))))
    return round(s[idx], 2)


def _apply_env(env_overrides: dict[str, str]) -> None:
    for k, v in env_overrides.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)


def run_llm_matrix() -> tuple[list[dict], list[dict]]:
    rows: list[dict] = []
    summaries: list[dict] = []
    for cfg_name, env_map in LLM_CONFIGS:
        print(f"\n=== [LLM] {cfg_name} ({len(LLM_PROMPTS)} prompts) ===")
        wd = Path(f"/tmp/baxx_ab_llm_{cfg_name}")
        if wd.exists():
            shutil.rmtree(wd, ignore_errors=True)
        _install_isolated_env(wd)
        _install_non_interactive_input()
        _apply_env(env_map)

        from baxx import Baxx

        t_boot = time.perf_counter()
        b = Baxx()
        boot_s = round(time.perf_counter() - t_boot, 2)
        cfg_rows: list[dict] = []
        vram_peak = _gpu_vram_used_mb() or 0
        try:
            for pid, prompt in LLM_PROMPTS:
                t0 = time.perf_counter()
                err = ""
                try:
                    with capture_output() as buf:
                        b.handle(prompt)
                    tr = getattr(b, "_last_finished_trace", None) or {}
                    ans = str(tr.get("output") or buf.text() or "").strip()
                    err = str(tr.get("error") or "")
                except Exception as exc:
                    ans = ""
                    err = f"{type(exc).__name__}: {exc}"
                dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                vram_now = _gpu_vram_used_mb()
                if vram_now is not None and vram_now > vram_peak:
                    vram_peak = vram_now
                est_toks = round(len(ans) / 4.0, 1)
                tps = round(est_toks / max(0.05, dt_ms / 1000.0), 1)
                ok = bool(ans) and not err
                if pid == "L04_strict_json" and ok:
                    try:
                        parsed = json.loads(ans)
                        ok = isinstance(parsed, dict) and parsed.get("ok") is True
                    except ValueError:
                        ok = False
                row = {
                    "suite": "llm",
                    "config": cfg_name,
                    "id": pid,
                    "status": "PASS" if ok else "FAIL",
                    "ms": dt_ms,
                    "chars": len(ans),
                    "est_tok_s": tps,
                    "vram_mb": vram_now,
                    "error": err,
                }
                cfg_rows.append(row)
                rows.append(row)
                print(f"[LLM:{cfg_name:8s}] {pid:15s} | {row['status']} | {dt_ms:7.1f}ms | ~{tps:5.1f} tok/s | {len(ans):4d} chars")
        finally:
            b.shutdown()

        lats = [r["ms"] / 1000.0 for r in cfg_rows]
        tpss = [r["est_tok_s"] for r in cfg_rows if r["status"] == "PASS"]
        summaries.append({
            "suite": "llm",
            "config": cfg_name,
            "pass": sum(1 for r in cfg_rows if r["status"] == "PASS"),
            "total": len(cfg_rows),
            "boot_s": boot_s,
            "avg_s": round(sum(lats) / max(1, len(lats)), 2),
            "p50_s": _percentile(lats, 0.50),
            "max_s": round(max(lats), 2) if lats else 0.0,
            "avg_tok_s": round(sum(tpss) / max(1, len(tpss)), 1) if tpss else 0.0,
            "vram_peak_mb": vram_peak,
        })
    return rows, summaries


def run_coding_matrix() -> tuple[list[dict], list[dict]]:
    rows: list[dict] = []
    summaries: list[dict] = []
    for cfg_name, env_map in CODING_CONFIGS:
        print(f"\n=== [CODING] {cfg_name} ({len(CODING_TASKS)} tasks) ===")
        wd = Path(f"/tmp/baxx_ab_coding_{cfg_name}")
        if wd.exists():
            shutil.rmtree(wd, ignore_errors=True)
        _install_isolated_env(wd)
        _install_non_interactive_input()
        _apply_env(env_map)

        from baxx import Baxx

        b = Baxx()
        cfg_rows: list[dict] = []
        try:
            for tid, prompt, markers in CODING_TASKS:
                t0 = time.perf_counter()
                err = ""
                try:
                    with capture_output() as buf:
                        b.handle(prompt)
                    tr = getattr(b, "_last_finished_trace", None) or {}
                    ans = str(tr.get("output") or buf.text() or "").strip()
                    err = str(tr.get("error") or "")
                except Exception as exc:
                    ans = ""
                    err = f"{type(exc).__name__}: {exc}"
                dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                target_file = markers[0]
                matched = False
                search_roots = [wd, ROOT / "workspace" / "aider"]
                for sroot in search_roots:
                    if not sroot.is_dir():
                        continue
                    for p in sroot.rglob(target_file):
                        try:
                            if markers[1] in p.read_text(encoding="utf-8", errors="replace"):
                                matched = True
                                break
                        except OSError:
                            continue
                    if matched:
                        break
                ok = matched and not err
                row = {
                    "suite": "coding",
                    "config": cfg_name,
                    "id": tid,
                    "status": "PASS" if ok else "FAIL",
                    "ms": dt_ms,
                    "chars": len(ans),
                    "file_ok": matched,
                    "error": err,
                }
                cfg_rows.append(row)
                rows.append(row)
                print(f"[COD:{cfg_name:12s}] {tid:16s} | {row['status']} | file={matched} | {dt_ms:8.1f}ms")
        finally:
            b.shutdown()

        lats = [r["ms"] / 1000.0 for r in cfg_rows]
        summaries.append({
            "suite": "coding",
            "config": cfg_name,
            "pass": sum(1 for r in cfg_rows if r["status"] == "PASS"),
            "total": len(cfg_rows),
            "avg_s": round(sum(lats) / max(1, len(lats)), 2),
            "p50_s": _percentile(lats, 0.50),
            "max_s": round(max(lats), 2) if lats else 0.0,
            "total_s": round(sum(lats), 2),
        })
    return rows, summaries


def _build_synthetic_pdf() -> bytes:
    import pymupdf  # type: ignore

    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((50, 50), "Baxx Architecture Benchmark Report", fontsize=16)
    p1.insert_text((50, 80), "Section 1: Inference & Retrieval Overview", fontsize=12)
    p1.insert_text((50, 105), "Local retrieval combines SQLite FTS5 BM25 with sqlite-vec embeddings for low-latency privacy.", fontsize=10)
    # Draw a simple 3x3 table grid
    rows = [
        ["Component", "Backend", "Latency_ms"],
        ["Search", "SearXNG", "180"],
        ["Fetcher", "Obscura", "420"],
        ["RAG", "sqlite-vec", "14"],
    ]
    y0, x_cols = 140, [50, 200, 350, 480]
    for r_idx, r in enumerate(rows):
        y = y0 + r_idx * 24
        p1.draw_line((x_cols[0], y), (x_cols[-1], y))
        for c_idx, val in enumerate(r):
            p1.insert_text((x_cols[c_idx] + 6, y + 16), val, fontsize=10)
    p1.draw_line((x_cols[0], y0 + len(rows) * 24), (x_cols[-1], y0 + len(rows) * 24))
    for x in x_cols:
        p1.draw_line((x, y0), (x, y0 + len(rows) * 24))

    p2 = doc.new_page()
    p2.insert_text((50, 50), "Section 2: Security & Policy Rules", fontsize=12)
    p2.insert_text((50, 80), "All external URLs must pass validate_public_url before fetch execution.", fontsize=10)
    p2.insert_text((50, 100), "Human verification prompts pause and ask before opening a visible browser.", fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def run_rag_matrix(pdf_path: Path | None = None) -> tuple[list[dict], list[dict]]:
    print("\n=== [RAG] pymupdf4llm vs pypdf ===")
    if pdf_path is not None and pdf_path.is_file():
        raw_bytes = pdf_path.read_bytes()
        label = pdf_path.name
        expected_terms: list[str] = []
    else:
        raw_bytes = _build_synthetic_pdf()
        label = "synthetic_baxx_report.pdf"
        expected_terms = ["SearXNG", "Obscura", "sqlite-vec", "validate_public_url", "180", "420"]

    rows: list[dict] = []
    summaries: list[dict] = []

    # A: pymupdf4llm (current default in tools/rag_extract.py)
    t0 = time.perf_counter()
    md_text = extract_text_from_upload(label, raw_bytes)
    md_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    # B: pypdf directly
    import pypdf  # type: ignore
    t1 = time.perf_counter()
    reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
    pypdf_text = "\n\n".join((pg.extract_text() or "").strip() for pg in reader.pages).strip()
    pypdf_ms = round((time.perf_counter() - t1) * 1000.0, 1)

    for cfg_name, text, ms in (("pymupdf4llm", md_text, md_ms), ("pypdf", pypdf_text, pypdf_ms)):
        pipe_lines = sum(1 for ln in text.splitlines() if ln.count("|") >= 2)
        headings = sum(1 for ln in text.splitlines() if ln.lstrip().startswith("#"))
        hits = sum(1 for t in expected_terms if t.lower() in text.lower()) if expected_terms else 0
        row = {
            "suite": "rag",
            "config": cfg_name,
            "file": label,
            "ms": ms,
            "chars": len(text),
            "table_lines": pipe_lines,
            "markdown_headings": headings,
            "term_hits": hits,
            "term_total": len(expected_terms),
        }
        rows.append(row)
        summaries.append(row)
        print(
            f"[RAG:{cfg_name:12s}] {ms:6.1f}ms | chars={len(text):5d} | "
            f"tables={pipe_lines:2d} | headings={headings:2d} | terms={hits}/{len(expected_terms)}"
        )
    return rows, summaries


def _render_report(summaries: list[dict], out_md: Path) -> None:
    lines = ["# Baxx Stack A/B Matrix Report", ""]
    llm_s = [s for s in summaries if s["suite"] == "llm"]
    if llm_s:
        lines += [
            "## 1. Local LLM Inference Matrix",
            "| Config | PASS | Boot (s) | Avg (s) | p50 (s) | Max (s) | Avg tok/s | VRAM Peak (MB) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for s in llm_s:
            lines.append(
                f"| `{s['config']}` | {s['pass']}/{s['total']} | {s['boot_s']} | {s['avg_s']} | "
                f"{s['p50_s']} | {s['max_s']} | {s['avg_tok_s']} | {s['vram_peak_mb']} |"
            )
        lines.append("")

    cod_s = [s for s in summaries if s["suite"] == "coding"]
    if cod_s:
        lines += [
            "## 2. Coding Model Swap Matrix",
            "| Config | PASS | Avg (s) | p50 (s) | Max (s) | Total (s) |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for s in cod_s:
            lines.append(
                f"| `{s['config']}` | {s['pass']}/{s['total']} | {s['avg_s']} | "
                f"{s['p50_s']} | {s['max_s']} | {s['total_s']} |"
            )
        lines.append("")

    rag_s = [s for s in summaries if s["suite"] == "rag"]
    if rag_s:
        lines += [
            "## 3. PDF / RAG Extraction Matrix",
            "| Extractor | Time (ms) | Chars | Table Lines | MD Headings | Term Hits |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for s in rag_s:
            lines.append(
                f"| `{s['config']}` | {s['ms']} | {s['chars']} | {s['table_lines']} | "
                f"{s['markdown_headings']} | {s['term_hits']}/{s['term_total']} |"
            )
        lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines), encoding="utf-8")
    print("\n" + "\n".join(lines))


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 3-part Baxx stack A/B matrices.")
    parser.add_argument("--suite", choices=("all", "llm", "coding", "rag"), default="all")
    parser.add_argument("--pdf", type=Path, default=None, help="Optional real PDF path for the RAG matrix.")
    args = parser.parse_args()

    all_rows: list[dict] = []
    summaries: list[dict] = []

    if args.suite in ("all", "rag"):
        r, s = run_rag_matrix(args.pdf)
        all_rows.extend(r)
        summaries.extend(s)
    if args.suite in ("all", "llm"):
        r, s = run_llm_matrix()
        all_rows.extend(r)
        summaries.extend(s)
    if args.suite in ("all", "coding"):
        r, s = run_coding_matrix()
        all_rows.extend(r)
        summaries.extend(s)

    out_dir = ROOT / "data" / "test_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = out_dir / "ab_matrix_stack_latest.jsonl"
    out_md = out_dir / "ab_matrix_stack_report.md"
    with out_jsonl.open("w", encoding="utf-8") as fh:
        for row in all_rows:
            fh.write(json.dumps(row) + "\n")
    _render_report(summaries, out_md)
    print(f"Saved JSONL: {out_jsonl}\nSaved MD:    {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
