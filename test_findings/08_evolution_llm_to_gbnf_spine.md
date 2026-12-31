# 08 — Architecture Evolution: From "LLM for Everything" to `gbnf_spine`

This document compares every major routing/execution phase of Baxx—from the earliest local-LLM-first design through deterministic tiers, OpenAI 2-hop `native_tool_calls`, and KV-cached short-key **`gbnf_spine`**—using verified latency, accuracy, and reliability measurements.

---

## 1. Timeline of Architectural Phases

| Phase | Branches / Commits | How Decisions Were Made | Main Trade-off |
|---|---|---|---|
| **Phase 0: Early Local LLM + Core** | `51d7cf5`, `173c870`, `a92a402` (`v1`), `94a1434` (`v2`) | Most open-ended routing, conversation, and planning went straight to the local LLM (`llama.cpp`). | Simplest conceptually, but slow (`~6–16 s` per turn) on 4 GB VRAM and prone to hallucinating or missing deterministic facts. |
| **Phase 1: Deterministic Offload (Tier 1/2)** | `prompt_battery_results.json`, `integrated_tools_battery_results.json`, `exhaustive_1000_results.json` (Dec 9) | Added zero-LLM handlers for math, date/time, facts, memory, Obsidian, RAG, and slash commands. | Huge latency drop (`< 1 ms – 20 ms`) on deterministic tasks; LLM reserved for research, conversation, and stress prompts. |
| **Phase 2: Tiered Ablation (`t1` / `t2` / `t3` + Guards)** | `benchmark_100_baseline.json`, `benchmark_100_approach2.json`, `benchmark_100_ablation.json` (Dec 24–27) | Layered Tier 1 deterministic → Tier 2 SemanticRouter → Tier 3 GrammarRouter + safety/hallucination guards. | Sub-millisecond offline routing (`0.021–0.089 ms` p50), `0` false refusals, `PASS` climbed `21 → 33` out of `100` handled offline without waking the LLM. |
| **Phase 3: OpenAI 2-Hop `native_tool_calls`** | `cac9fe0` / `abc_7h_compare_report.md` (Dec 30–31) | Sent full core + MCP JSON tool schemas on every prompt; model emitted structured `tool_calls`. | Zero regex glue and **auto-discovered MCP tools** (`111/111`), but **`7,342.6 ms` median / `16,352.6 ms` p95** (`5,079 ms` med / `30,030 ms` p95 in 36×4 matrix). |
| **Phase 4: Initial GBNF Tool Loop (`gbnf_tool_loop`)** | `abc_7h_compare_report.md` (Dec 31) | Constrained JSON tool selection via GBNF grammar (static tool prompt). | **`1,450.9 ms` median / `4,623.4 ms` p95**, `100%` valid tool names, but missed `memory_*` (`555` fails) before memory instructions were added. |
| **Phase 5: KV-Cached Short-Key `gbnf_spine` (Current Default)** | `cd5737c` → `eb4fb04` → `1910e61` (Dec 31) | Firewall (`<1 ms`) → command-only fast-paths (`<1 ms`) → static prefix + `cache_prompt=True` + dynamic `{"t":"<tool>"}` GBNF → safe fallback; double-routing eliminated. | **Best Pareto point on 4 GB VRAM:** **`94.4%` (`34/36`)**, **`936.2 ms` warm median / `1,474.5 ms` p95**, `11/12` vs `9/12` for `legacy` in live `run_turn()`. |

---

## 2. Early Phase Cost Breakdown: Zero-LLM vs LLM-Backed Calls (`prompt_battery_results.json`)

The Dec 9 `380`-prompt battery (`734.82 s` total) quantifies exactly why **calling the local 7B LLM for everything was unusable for everyday speed** on a 4 GB VRAM laptop GPU:

| Category | Prompts | LLM Calls | Total Time (ms) | Avg ms / Prompt | Unhandled Exceptions |
|---|---:|---:|---:|---:|---:|
| `obsidian` | 30 | **0** | `61.4` | **`2.0 ms`** | 0 |
| `facts` | 35 | **0** | `308.8` | **`8.8 ms`** | 0 |
| `memory` | 50 | **0** | `454.6` | **`9.1 ms`** | 0 |
| `rag` | 30 | **0** | `1,027.6` | **`34.3 ms`** | 0 |
| `commands` | 40 | **0** | `3,754.1` | **`93.9 ms`** | 0 |
| `date_time` | 30 | 1 | `2,739.7` | `91.3 ms` | 0 |
| `math` | 50 | 2 | `13,167.2` | `263.3 ms` | 0 |
| `conversation` | 35 | **22** | `159,434.7` | **`4,555.3 ms`** | 0 |
| `research` | 30 | **7** | `196,960.6` | **`6,565.4 ms`** | 0 |
| `stress` | 50 | **35** | `355,534.8` | **`7,110.7 ms`** | 0 |

### What That Proved
- **Zero-LLM categories** (`obsidian`, `facts`, `memory`, `rag`, `commands` — `185` prompts combined) finished in **`5.6 seconds total` (`~30 ms` avg)**.
- **LLM-heavy categories** (`conversation`, `research`, `stress` — `115` prompts combined) took **`711.9 seconds total` (`~6,191 ms` avg)** — **`~200×` slower** than deterministic local handlers.
- In `integrated_tools_battery_results.json` (`230` prompts, **`0` LLM calls**), the entire 230-prompt suite completed in **`12.39 seconds`** (`53.9 ms` avg, `0` exceptions).
- In `exhaustive_1000_results.json` (`1,140` tests across Tiers 1–4), all **`1,140 / 1,140`** passed in **`457.41 s`** (`0` failures).

---

## 3. Offline Tiered Ablation (`benchmark_100_*.json`, Dec 24–27)

### Progression Across Runs (`100` cases, offline)
| Run | Timestamp (UTC) | `PASS` (Handled Offline) | `BASELINE_ONLY` (Left to LLM) | Total Time (ms) |
|---|---|---:|---:|---:|
| `benchmark_100_baseline.json` | `2026-12-24 08:30` | `21` | `79` | `72.56` |
| `benchmark_100_approach2.json` | `2026-12-24 08:42` | **`33`** (`+57%`) | `67` | `186.41` |
| `benchmark_100_latest.json` | `2026-12-27 14:48` | **`33`** | `67` | `320.54` |

### Layer-by-Layer Overhead (`benchmark_100_ablation.json`)
| Mode | `handled_t1` | `handled_t2` | `guard_checked` | `false_refusals` | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `t1` | 19 | 0 | 0 | **0** | **`0.021`** | `0.184` |
| `t1+t2` | 19 | 10 | 0 | **0** | **`0.072`** | `0.197` |
| `t1+t2+t3+guard` | 19 | 10 | 29 | **0** | **`0.089`** | `0.207` |

Adding Tier 2 semantic routing + Tier 3 + safety guards cost only **`0.068 ms` median** overhead (`0.021 → 0.089 ms`) with **`0` false refusals**.

---

## 4. Live Head-to-Head Latency & Accuracy (Starting Style vs Current Default)

| Approach | Accuracy | Valid Tool % | Median Latency | p95 Latency | Auto-Discovers MCP? |
|---|---|---:|---:|---:|---|
| **Full LLM-only baseline** (Dec 9 `stress`/`research`/`conv`) | N/A (routing drift) | Unconstrained | **`~4,555–7,111 ms`** | `>15,000 ms` | No |
| **`native_tool_calls`** (7h A/B/C, `2,220` calls) | `85.0%` | `100.0%` | `7,342.6 ms` | `16,352.6 ms` | **Yes** |
| **`C4_native_min_spine`** (36×4 matrix) | `86.1%` (`31/36`) | — | `5,079.0 ms` | `30,030.4 ms` | **Yes** |
| **`gbnf_tool_loop`** (7h A/B/C, `2,220` calls) | `75.0%`* | `100.0%` | `1,450.9 ms` | `4,623.4 ms` | Static prompt |
| **`legacy_router`** (7h A/B/C / 36×4 matrix) | `97.7%` / `88.9%` (`32/36`) | `100.0%` | `57.0 ms` / `0.1 ms` | `15,745.9 ms` / `1.6 ms` | No (regex) |
| **`C3_gbnf_min_spine`** (36×4 matrix) | **`94.4%` (`34/36`)** | — | `1,440.2 ms` | `2,480.4 ms` | **Yes** (dynamic) |
| **`gbnf_spine` (KV-cached short key)** (`cd5737c`) | **`10/10` (`100%`)** | **`100.0%`** | **`936.2 ms` warm** | **`1,474.5 ms`** | **Yes** (dynamic) |

*\*All `555` failures in the initial `gbnf_tool_loop` were `memory_*` omitted from the first prompt; it scored `100%` on every tool it was instructed on.*

---

## 5. Summary Takeaway for Future Agents

If you start a new local agent on limited VRAM (4–8 GB):
- **Do not** send every turn through an unconstrained LLM call (`~4.5–7.1 s` avg) or full 2-hop OpenAI `tool_calls` (`~5.1–7.3 s` median, `16–30 s` p95).
- **Do not** rely on regex fast-paths for natural language (they miss paraphrases and misfire on edge cases like `"what is your name?"`).
- **Do** put a `<1 ms` deterministic firewall + command-only fast-path in front of a **KV-cached, dynamic, short-key GBNF router** (`~936 ms` warm median), and keep native `tool_calls` behind a flag for larger GPUs / cloud APIs.
