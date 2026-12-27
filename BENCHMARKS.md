# Baxx v3 Benchmarks

## Intent Engine

Dataset:
- Training: 51 cases
- Unseen: 102 cases
- Total: 153 cases

Accuracy:
- Training: 51/51 = 100%
- Unseen: 102/102 = 100%
- Overall: 153/153 = 100%

Warm latency:
- Deterministic BIR: approximately 0–2 ms
- Semantic/reranker path: approximately 13–17 ms

Cold-start note:
The first semantic/reranker request includes model initialization and should be reported separately from steady-state inference.

## Local LLM Runtime

Model:
- Qwen2.5-7B-Instruct
- Q4_K_M GGUF
- llama.cpp

GPU:
- NVIDIA RTX 3050 Laptop GPU
- 22 transformer layers offloaded
- Flash Attention enabled

Observed:
- LLM startup: approximately 1.6 s
- Generation: approximately 17.7 tok/s
- LLM calls per request: 0 or 1
- llama-server shuts down at /exit
- GPU memory is released after shutdown

---

## Current Verification Suite (2026-12-27, post-`221d3e2`)

| Check | Result | Notes |
|:---|:---|:---|
| `pytest -q tests/` | **309 passed, 0 failed, 1 skipped** | 37 subtests passed (1 Windows-only skip) — baseline at `32bb4aa`; targeted UI/CLI/continuation/history suites re-run on every commit through `221d3e2` |
| `python -m core.training.benchmark_20 --offline` | **26/26 (100.0%)** | Full offline multi-hop, security, grounding & hygiene suite |
| `scripts/run_benchmark_100.py` | **PASS=33, FAIL=0, BASELINE_ONLY=67** | 100-case deterministic/guard evaluation |
| `scripts/run_benchmark_100.py --mode all` | **FalseRef=0** | `t1`: 20, `t1+t2`: 20+10, `t1+t2+t3+guard`: 20+10+30 (`p50=0.117 ms`, `p95=0.304 ms`) |
| `verify_all.py` | **11/11 `[OK]`** | `AcceleratorKind.CUDA` |
| `tests/test_semantic_router_heldout.py` | **9/12 strict recall, 0/12 false positives** | Out-of-sample on real `all-MiniLM-L6-v2` (3 misses ranked #1; 1 hit `clarify` -> Tier 3) |
| `scripts/smoke_live_behaviors.py` | **4/4 passed** | Live Qwen2.5-7B (`~13.5–14.4 tok/s`), Tier 3 `GrammarRouter`, bulk-list + in-place `continue` |
| `scripts/check_bare_except_ratchet.py` | **`unnamed=0/0 silent_pass=0/0`** | Zero silent broad `except Exception:` blocks |
| `scripts/check_file_size_ratchet.py` | **234 files OK** | `0` grandfathered, `600`-line default ceiling across all modules |
| `flake8` (`E9,F63,F7,F82,F811`) | **0 errors/warnings** | Includes `baxx.py`, `core/`, `tools/`, `scripts/`, `tests/` |
| `scripts/doctor.py` | **Healthy** | `local_only`, `MiniLM cache: OK`, `Trace >1h: 0`, `Handlers: 11 enabled (collisions=0)`, `Plugins: disabled` |
