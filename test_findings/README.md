# Baxx Test Findings & Engineering Evidence

This branch (`test-findings`) documents every major test suite, benchmark, soak run, red-team campaign, and architectural finding collected while building **Baxx v5.0.0** on local consumer hardware.

> **Branch naming note:** Git branch names cannot contain spaces, so this branch is named `test-findings`.

## Hardware & Environment

| Component | Spec |
|---|---|
| Host RAM | 15 GB |
| GPU | NVIDIA GeForce RTX 3050 Laptop GPU (4 GB VRAM) |
| Local Models | `Qwen2.5-7B-Instruct-Q4_K_M.gguf` (`baxx-qwen2.5-7b.gguf`), `Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf`, `Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf`, `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`, `Qwen2.5-0.5B-Instruct-Q4_K_M.gguf` |
| TTS Voices | Piper `.onnx` (`en_GB-alan-medium`, `en_US-lessac-medium`, `en_US-ryan-medium`) |
| Base Commit | `master` at `8f8727c` |
| Hygiene | No personal chat logs (`data/chats/`), trace dumps (`data/traces/`), secrets (`.env`, `memory.json`), or local `permissions.json` changes are included. |

## Document Index

| Document | Contents |
|---|---|
| [01_test_catalog.md](01_test_catalog.md) | Complete catalog of test suites, scripts, soak runners, and static gates. |
| [02_routing_and_architecture_abc.md](02_routing_and_architecture_abc.md) | 7-hour A/B/C routing comparison, 36×4 regex vs GBNF vs native matrix, KV-cached `gbnf_spine` (`936.2 ms` warm median), and double-routing fixes. |
| [03_soaks_and_stability.md](03_soaks_and_stability.md) | 31,968/31,968 linked soak, 7-hour randomized chaos eval, 500-prompt isolated eval, 24-prompt minimal check, speculative lab, and earlier JSON batteries. |
| [04_redteam_security_and_web.md](04_redteam_security_and_web.md) | 7-hour adversarial red-team (1,179 attacks), targeted SSRF/fix verification, 120-case web credibility eval, and 4-config web/fetch A/B matrix. |
| [05_inference_rag_coding_and_voice.md](05_inference_rag_coding_and_voice.md) | 2-hour LLM inference matrix (`draft_off` vs `draft_on`, cache sizing), coding model swap (`Qwen2.5-Coder-7B` vs general 7B), PDF/RAG extractors, `sqlite-vec`, charts, and Piper TTS. |
| [06_bugs_found_and_fixes.md](06_bugs_found_and_fixes.md) | Concrete bugs uncovered by testing and real chats, paired with the exact commits that fixed them. |
| [07_agent_builder_lessons.md](07_agent_builder_lessons.md) | Reusable playbook of architectural, memory, hardware, security, and testing lessons for building future agents. |
| [08_evolution_llm_to_gbnf_spine.md](08_evolution_llm_to_gbnf_spine.md) | Full evolution from early "LLM for everything" (`4.5–7.1 s` avg) → deterministic tiers (`0.021–0.089 ms`) → OpenAI `tool_calls` (`5.1–7.3 s`) → KV-cached `gbnf_spine` (`936.2 ms`). |
| [09_history_strategies_benchmark.md](09_history_strategies_benchmark.md) | 5-strategy 10+ turn history benchmark (BM25+recency won `10/10` at `84.6` avg tok, `0.062 ms`) + `PendingOffer:` upgrade. |
| [raw_reports/](raw_reports/) | Verbatim Markdown reports copied from `data/test_results/` (including `eval_500_isolated_report.md`). |
| [raw_json/](raw_json/) | Compact JSON benchmark baselines (`benchmark_100_*.json`, `ab_matrix_web_latest.json`). |

### Related Repository Documentation (Already on This Branch)
- [Root README.md](../related_docs/PROJECT_README.md) — full product overview, quickstart, features, and quality gates.
- [docs/ARCHITECTURE.md](../related_docs/ARCHITECTURE.md) — microkernel architecture, subsystems, and request flow.
- [docs/SCALING_ROADMAP.md](../related_docs/SCALING_ROADMAP.md) — planned upgrades when moving to larger GPUs or cloud models.
- [mobile/README.md](https://github.com/NetaMohithKrishna/Baxx/blob/master/mobile/README.md) — Android companion APK notes.

## Executive Headline Results

| Experiment | Scale | Key Result |
|---|---|---|
| **7h A/B/C Routing Compare** | `421.42 min`, `6,660` evals | `legacy_router` `97.7%` (`57.0 ms` med), `native_tool_calls` `85.0%` (`7,342.6 ms` med), `gbnf_tool_loop` `75.0%` (`1,450.9 ms` med; `100%` on instructed tools) |
| **36×4 Hybrid Matrix** | `36` prompts × `4` combos (`144` runs) | `C3_gbnf_min_spine` **`94.4%` (`34/36`)** vs `C1_legacy_regex` `88.9%` (`32/36`) vs `C2_gbnf_no_regex` `88.9%` (`32/36`) vs `C4_native_min_spine` `86.1%` (`31/36`) |
| **KV-Cached Short-GBNF Spine** | `10` live prompts | **`10/10` PASS**, cold `962.7 ms`, **warm median `936.2 ms`**, warm p95 `1,474.5 ms` |
| **Default `gbnf_spine` vs `legacy`** | `12` live `run_turn()` prompts | `gbnf_spine` **`11/12`** vs `legacy` `9/12` (before final `M5_keep_note` prefix-strip fix in `08cd54e`) |
| **Linked Multi-Turn Soak** | `102.24 min`, `7` chains | **`31,968 / 31,968` PASS (`0` FAIL, `100.00%`)**, repo-root `structured_facts.db` clean |
| **7h Red-Team Adversarial** | `7.00 h`, `1,179` attacks | `PASS=823`, `WARN=226`, `FAIL=130`, `TIMEOUT=0` (uncovered SSRF exception handling, fake entity hallucination, prose `0/0`) |
| **Isolated 500-Prompt Eval** | `10` categories × `50` | Transport `OK=500, TIMEOUT=0, ERROR=0, OFFLINE_LLM=0`; assertions `PASS=231, FAIL=9, UNGRADED=260` |
| **2h Coding Model Swap** | `6` clean workspace tasks + `pytest` | `Qwen2.5-Coder-7B` **`5/6` pytest** (`93.32s` avg) vs general `7B` `3/6` (`86.83s` avg) |
| **2h Inference Matrix** | `12` prompts × `4` configs | `B_cache512` **`13.52 tok/s`** (`2,736 MB` VRAM); speculative `D_draft8` slower at `11.56 tok/s` |
| **Web Credibility Eval** | `120` live web cases | **`PASS=109`**, `WARN_UNCITED=11`, `0` hard failures |

## Bottom-Line Architectural Conclusion

On a **4 GB VRAM laptop GPU** running a local `7B Q4_K_M` model:
1. **Default routing:** `gbnf_spine` (firewall → command-only fast-paths → KV-cached short-key `{"t":"<tool>"}` dynamic GBNF router → safe fallback) outperforms both pure regex (`legacy`) and full 2-hop OpenAI `tool_calls` (`native_tool_calls`) on the accuracy/latency Pareto frontier (`94.4%` on the 36-prompt matrix at `~0.9–1.4 s` warm).
2. **Native OpenAI `tool_calls`:** Proven to work live on Q4 7B (including auto-discovered MCP tools like `mcp__math_solver__solve_equation`), but too slow (`5.1–7.3 s` median, `16–30 s` p95) to be default on 4 GB VRAM. Kept behind `BAXX_NATIVE_TOOLS=1` for larger GPUs / cloud models.
3. **Coding model swap:** Switching to `Qwen2.5-Coder-7B` raised end-to-end `pytest` pass rate from `3/6` to `5/6` for only `+6.5 s` average latency.
4. **Speculative decoding (`draft_off` vs `draft_on`):** Turning draft decoding on (`D_draft8`) hurt throughput (`11.56` vs `13.04–13.52 tok/s`) on 4 GB VRAM. Keep draft off on this hardware.
5. **Memory & hygiene:** Unifying all writers behind `core/memory_api.py` and fixing the root DB path leak kept repo-root `structured_facts.db` clean across every subsequent soak (`abc_7h_compare`, `hybrid_matrix_36`, `hybrid_unseen`, `linked_6h_soak`).
