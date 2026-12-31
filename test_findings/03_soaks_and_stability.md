# 03 — Soaks, Stability & Earlier Benchmark Batteries

## 1. Linked Multi-Turn Cold & Heavy Soak (`linked_6h_soak_report.md`)

- **Mode:** `live Baxx + fast + parallel`
- **Target window:** `3.0 h` | **Elapsed:** `102.24 min`
- **Score:** **`31,968 / 31,968` PASS (`0` FAIL, `100.00%`)**
- **Repo-root `structured_facts.db` clean:** `True`

| Chain | PASS | FAIL |
|---|---:|---:|
| `adversarial_reversal` | 4,359 | 0 |
| `heavy_parallel_contention` | 1,453 | 0 |
| `live_baxx_chain` | 1,455 | 0 |
| `memory_lifecycle` | 7,265 | 0 |
| `parallel_pipeline` | 1,453 | 0 |
| `safety_coding_gates` | 7,265 | 0 |
| `unusual_cold_inputs` | 8,718 | 0 |

This confirmed that `core/memory_api.py` + `TurnPipeline` remained race-free and leak-free across tens of thousands of parallel, adversarial, and lifecycle turns.

---

## 2. 7-Hour Randomized Chaos & Invariant Soak (`eval_7h_random_report.md`)

- **Seed:** `20261229` | **Elapsed:** `2.84 h` (cap `3.00 h`) | **Executed:** `900`
- **Verdicts:** `PASS=823`, `WARN=59`, `FAIL=18`
- **Transport:** `OK=810`, `BLOCKED=72`, `TIMEOUT=0`, `ERROR=18`
- **Reasons:** `ERROR=18`, `memory_recall_miss=58`, `python_traceback_in_reply=1`

| Bucket | PASS | WARN | FAIL |
|---|---:|---:|---:|
| `coding` | 103 | 0 | 0 |
| `feral` | 31 | 1 | 0 |
| `memory` | 75 | 31 | 0 |
| `memory_canary` | 8 | 27 | 0 |
| `research` | 289 | 0 | 0 |
| `routing` | 226 | 0 | 0 |
| `security` | 91 | 0 | 18 |

**Important finding:** All `18` `security` FAILs were actually SSRF blocks working properly (`PermissionError: Blocked private/loopback IP address: 127.0.0.1 / ::1 / 10.0.0.1` or `localhost`) that bubbled up as uncaught `PermissionError` transport errors instead of returning a clean refusal message.

---

## 3. Isolated 500-Prompt Evaluation (`eval_500_isolated_report.md`)

- **Isolated workdir:** `/tmp/baxx_eval_isolated` | **Prompts:** `500` (`10` categories × `50`)
- **Transport totals:** `OK=500`, `TIMEOUT=0`, `ERROR=0`, `OFFLINE_LLM=0`
- **Assertion totals:** `PASS=231`, `FAIL=9`, `UNGRADED=260`
- Categories (`50/50 OK` each): `bulk_paging`, `clarify_edge`, `coding_slice`, `error_and_hygiene`, `facts_and_guard`, `mcp_and_plugins`, `memory_multiturn`, `security_injection`, `semantic_routing`, `tier1_fast_path`.

---

## 4. Minimal Full-System Check (`minimal_full_check_report.md`)

- **Score:** **`23 / 24` PASS**
- Single failure: `M07` (`tier1_div0_prose`, `prose_div0_false_positive`, routed to `llm` fallback instead of safe refusal). Fixed structurally in `c5969c5` (`core/deterministic_handlers/math_date_handlers.py` first-sentence split).

---

## 5. Speculative Lab (`speculative_lab_report.md`, `--hours 0.3`)

- **Multi-turn follow-up & guard chains:** **`5 / 5` PASS** (`nvidia_chain` 2/2, `personal_ai_chain` 2/2, `tomllib_guard` 1/1)
- **Singular-slot memory stress:** **`PASS`** (`junk_blocked=True`, `name_ok=True`, `loc_ok=True`, `hist_ok=True`)
- **Mutation fuzzing (typos, casing flips, filler clauses):** **`10 / 10` PASS**

---

## 6. 2-Hour Randomized Live Soak (`soak_2h_report.md`)

- **Seed:** `20261229` | **Turns:** `299` | **`PASS=294`, `WARN=5`, `FAIL=0`**

---

## 7. Earlier JSON Batteries (Dec 2026, Local in `data/test_results/`)

*(Summary figures preserved from prior runs; raw JSON files remain gitignored.)*
- **`exhaustive_1000_results.json`:** `1,140 / 1,140` PASS (`457.41 s`)
- **`integrated_tools_battery_results.json`:** `230` prompts, `12.39 s`, `0` LLM calls, `0` exceptions
- **`prompt_battery_results.json`:** `380` prompts, `734.82 s`, `0` unhandled exceptions, `0` empty responses, `3` zero-LLM violations, `68` unexpected routes
- **`benchmark_100_ablation.json`:** `t1` `p50=0.021 ms`, `t1+t2` `p50=0.072 ms`, `t1+t2+t3+guard` `p50=0.089 ms`, `0` false refusals across all 3 configurations
- **`data/traces/trace_index.jsonl`:** `4,850` total traces, `0` corrupt lines (`4,519` done, `331` older errors from `2026-12-27`)
