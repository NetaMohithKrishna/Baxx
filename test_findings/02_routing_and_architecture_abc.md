# 02 — Routing & Architecture A/B/C Findings

This document tracks the progression from regex-heavy legacy routing → OpenAI 2-hop `native_tool_calls` → GBNF constrained routing → KV-cached short-key **`gbnf_spine`** (the current default in `master`).

## 1. 7-Hour Live A/B/C Architecture Compare (`abc_7h_compare_report.md`)

- **Elapsed:** `421.42 min` (`7.0 h` target) | **Total evaluations:** `6,660` (`111` cycles)
- **Repo-root `structured_facts.db` clean:** `True`

| Approach | PASS | FAIL | Accuracy | Valid Tool % | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| `legacy_router` | 2,170 | 50 | **97.7%** | 100.0% | 57.0 | 15,745.9 |
| `native_tool_calls` | 1,887 | 333 | **85.0%** | 100.0% | 7,342.6 | 16,352.6 |
| `gbnf_tool_loop` | 1,665 | 555 | **75.0%** | 100.0% | 1,450.9 | 4,623.4 |

### Why Each Approach Failed
- **`legacy_router` (`50` fails):** Missed `M2` (`memory_recall` for `deploy_env`) across cycles, falling through to the LLM (`~6.5–7.1 s`).
- **`native_tool_calls` (`333` fails = `111 × 3`):**
  - `C3` (`111/111`): Hit the old `timeout_s=12.0` cap in `run_one_hop_tool_call()` and failed open to `llm` (subsequently raised to `30.0` in `8ebe2ae`).
  - `G1` (`111/111`): Returned `llm` because Approach B lacked the fast-path greeting handler.
  - `M2` (`111/111`): Chose `plain_text_fallback` instead of `memory_recall` (`~11.0 s`).
  - **Key positive proof:** On a local `7B Q4_K_M` model, `native_tool_calls` auto-discovered and invoked `mcp__math_solver__solve_equation` (`111/111`), `web_search` (`333/333`), `memory_save` (`222/222`), `memory_delete` (`111/111`), and `memory_recall` (`111/111` on `M5`) with zero regex glue.
- **`gbnf_tool_loop` (`555` fails = `111 × 5`):** Returned `none` on all 5 memory cases (`M1–M5`) because the initial `_gbnf_pick_tool()` prompt never instructed the model when to choose `memory_save`, `memory_delete`, or `memory_recall`. On every tool it *was* told about, it scored **100%** with `1,450.9 ms` median / `4,623.4 ms` p95.

---

## 2. 36-Prompt × 4-Combination Live Matrix (`hybrid_matrix_36_report.md`)

- **Prompts:** `36` distinct | **Total runs:** `144`
- **Repo-root `structured_facts.db` clean:** `True`

| Combination | PASS | FAIL | Accuracy | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|
| `C1_legacy_regex` | 32 | 4 | **88.9%** | 0.1 | 1.6 |
| `C2_gbnf_no_regex` | 32 | 4 | **88.9%** | 1,438.6 | 2,482.1 |
| **`C3_gbnf_min_spine`** | **34** | **2** | **94.4%** | **1,440.2** | **2,480.4** |
| `C4_native_min_spine` | 31 | 5 | **86.1%** | 5,079.0 | 30,030.4 |

### Exact Failures by Combination
- **`C1_legacy_regex` (4):** `M01->llm`, `M04->llm`, `M05->llm`, `M06->llm` (regex missed natural-language memory phrasings).
- **`C2_gbnf_no_regex` (4):** `S06->memory_save`, `C01->run_coding_task`, `C02->run_coding_task`, `T01->memory_recall`.
- **`C3_gbnf_min_spine` (2):** `C02->run_coding_task` (fixed via `_NO_EDIT_RE` sync in `cd5737c`), `T01->memory_recall` (safer recall check on deleted file).
- **`C4_native_min_spine` (5):** `M02->llm`, `K03->mcp__math_solver__integrate_expr`, `K04->mcp__math_solver__solve_equation`, `D01->mcp__math_solver__solve_equation`, `T01->mcp__code_intel__search_code`.

---

## 3. Hybrid Unseen Live Test (`hybrid_unseen_report.md`)

- **Score:** **`28 / 31` PASS (`90.3%`)**
- **Repo-root `structured_facts.db` clean:** `True`
- Breakdown:
  - Firewall (`F1–F5`): **5/5 PASS** (`0.0–0.8 ms` blocks; quoted injection correctly allowed to `gbnf_router`)
  - Fast-paths (`P1–P5`): **5/5 PASS** (`0.0 ms`)
  - Full memory lifecycle (`M1–M8`): **8/8 PASS** (save, recall, update, recall updated, delete, unseen save, unseen recall, `/clear`)
  - Native MCP auto-discovery (`NATIVE_MCP`): **PASS** (`mcp__math_solver__solve_equation`, `8,554.8 ms`)
  - Fails (`3`): `C1_no_edit`, `C2_no_edit_2`, `G2_unverif` (subsequently addressed in `_NO_EDIT_RE` sync).

---

## 4. KV-Cached Short-GBNF Spine Optimization (`cd5737c`)

After adding:
- Static prompt prefix + `cache_prompt=True` (KV prefix caching)
- Short JSON key GBNF (`{"t":"<tool>"}`) instead of verbose JSON
- Dynamic tool enum generation from `build_tool_schemas(baxx)`
- `core/tool_index.py` (stdlib SQLite FTS5 top-K tool index)
- Bumping `memory_graph.py` `idle_delay_s` from `1.5` → `8.0` to protect the single-slot (`-np 1`) KV cache from background eviction

Live 10-prompt benchmark:
- **Score:** **`10 / 10` PASS (`100%`)**
- **Cold #1 latency:** `962.7 ms`
- **Warm median:** **`936.2 ms`**
- **Warm p95:** **`1,474.5 ms`**
- Speedup vs `native_tool_calls` (`5.1–7.3 s` median, `16.4–30.0 s` p95): **`~5.4×–20×` faster**.

---

## 5. Default `gbnf_spine` vs Rollback `legacy` (`run_turn()` Live)

After wiring direct execution in `coordinator.py` and making `BAXX_ROUTER_MODE=gbnf_spine` the default (`eb4fb04`):
- **`default (gbnf_spine)`:** **`11 / 12` PASS** (only `M5_keep_note` missed prior to the `08cd54e` prefix-strip fix in `parse_structured_kv_ops`).
- **`rollback (legacy)`:** `9 / 12` PASS (failed `M3_unseen_rec`, `M5_keep_note`, and `W1_place` which hallucinated Karnataka).

---

## 6. Eliminating Double-Routing (`fd64d40`, `1910e61`)

Traces revealed that even after `gbnf_spine` ran on a turn, legacy routers could still fire later in the pipeline:
1. `logit_router` was still running in `search_llm.py` on the same turn.
2. `SemanticRouter` (`pre_router.py:309`) and `GrammarRouter` (`pre_router.py:338`) could still run when `gbnf_spine` fell through.

Fix: gate `logit_router`, `SemanticRouter`, and `GrammarRouter` on `"gbnf_spine" not in baxx._current_trace`, keeping them intact exclusively for `BAXX_ROUTER_MODE=legacy` rollback.
