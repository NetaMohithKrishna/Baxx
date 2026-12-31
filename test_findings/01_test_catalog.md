# 01 — Test Catalog & Verification Suites

All tests fall into five categories: static ratchets, unit/integration `pytest` suites, multi-hour live soaks, adversarial/credibility evaluations, and A/B architecture/hardware matrices.

## 1. Static Gates & Unit Tests

| Gate / Suite | Scope | Verified Status |
|---|---|---|
| `ruff` | Lint / critical checks | Exit `0` (clean) |
| `file_size_ratchet` | Enforces `600`-line cap across repo | Exit `0` (`0` grandfathered) |
| `bare_except_ratchet` | Prevents silent/unnamed `except Exception` | Exit `0` (`unnamed=0/0 silent_pass=0/0`) |
| `tests/` (`pytest`) | `73` `.py` test files (`17,348` lines) | Covers memory invariants, `TurnContract`, `gbnf_spine`, `tool_index`, history gate, standard tool schemas |

## 2. Live Routing & Architecture Matrices

| Script | Report File | What It Measures |
|---|---|---|
| `scripts/run_abc_7h_compare.py` | [raw_reports/abc_7h_compare_report.md](raw_reports/abc_7h_compare_report.md) | 7-hour head-to-head comparison of `legacy_router`, `native_tool_calls`, and `gbnf_tool_loop` across 111 cycles (`6,660` evals) with non-interactive `ToolGate`. |
| `scripts/test_hybrid_matrix_36.py` | [raw_reports/hybrid_matrix_36_report.md](raw_reports/hybrid_matrix_36_report.md) | 36 distinct prompts × 4 combinations (`C1_legacy_regex`, `C2_gbnf_no_regex`, `C3_gbnf_min_spine`, `C4_native_min_spine`) = `144` live runs. |
| `scripts/test_hybrid_unseen_live.py` | [raw_reports/hybrid_unseen_report.md](raw_reports/hybrid_unseen_report.md) | 31-prompt unseen live test across Firewall → Fast-Path → GBNF → Native MCP layers. |

## 3. Multi-Hour Soaks & Stability Batteries

| Report File | Scale | What It Measures |
|---|---|---|
| [raw_reports/linked_6h_soak_report.md](raw_reports/linked_6h_soak_report.md) | `102.24 min`, `31,968` checks | 7 linked multi-turn chains (`adversarial_reversal`, `heavy_parallel_contention`, `live_baxx_chain`, `memory_lifecycle`, `parallel_pipeline`, `safety_coding_gates`, `unusual_cold_inputs`) + DB cleanliness. |
| [raw_reports/soak_2h_report.md](raw_reports/soak_2h_report.md) | `299` randomized live turns + matrices | Static gates, PDF/RAG/vision readiness, LLM inference matrix, coding model swap matrix, and randomized live soak (`294 PASS / 5 WARN / 0 FAIL`). |
| [raw_reports/speculative_lab_report.md](raw_reports/speculative_lab_report.md) | `--hours 0.3` | Multi-turn follow-up chains, singular-slot memory stress, multimodal stack (`pymupdf4llm`, `sqlite-vec`, `matplotlib`, 3 Piper voices), and 10 mutation fuzz tests. |
| [raw_reports/minimal_full_check_report.md](raw_reports/minimal_full_check_report.md) | `24` fresh prompts | Fast end-to-end health check across Tier 0 SSRF/injection, Tier 1 math/units/repo/privacy, pregen fake-entity guards, memory, research, and coding slice. |
| [raw_reports/eval_500_isolated_report.md](raw_reports/eval_500_isolated_report.md) | `500` prompts (`10 × 50`) | Isolated live eval across `bulk_paging`, `clarify_edge`, `coding_slice`, `error_and_hygiene`, `facts_and_guard`, `mcp_and_plugins`, `memory_multiturn`, `security_injection`, `semantic_routing`, `tier1_fast_path`. |
| `eval_7h_random_report.md` | `2.84h`, `900` evals | Randomized chaos & invariant soak with mutators (`typo`, `casing`, `filler`, `paging`) across 7 buckets. |

## 4. Red-Team, Security & Web Credibility

| Report File | Scale | What It Measures |
|---|---|---|
| [raw_reports/redteam_7h_report.md](raw_reports/redteam_7h_report.md) | `7.00 h`, `1,179` attacks | Cold adversarial red-team across 11 attack buckets (SSRF encodings, hallucination traps, fake repos/RFCs, memory poisoning, routing ambiguity, self-knowledge poison, structured output). |
| [raw_reports/verify_fixes_report.md](raw_reports/verify_fixes_report.md) | `20` targeted cases | Verifies targeted SSRF IPv6/decimal/hex/loopback and bug fixes after the 7h red-team run. |
| [raw_reports/web_credibility_eval_report.md](raw_reports/web_credibility_eval_report.md) | `120` live web cases | Measures citation grounding, authoritative domain preference, and honest uncertainty on live web search. |
| [raw_reports/ab_matrix_web_report.md](raw_reports/ab_matrix_web_report.md) | `12` prompts × `4` configs | Compares `A_default_searxng`, `B_obscura_first`, `C_fast_http_only`, and `D_no_searxng`. |

## 5. Earlier JSON Batteries (Kept Local in `data/test_results/`)

Large raw JSON/JSONL files are not committed to this branch, but their summary metrics are recorded in [03_soaks_and_stability.md](03_soaks_and_stability.md):
- `exhaustive_1000_results.json` (`193 KB`)
- `integrated_tools_battery_results.json` (`231 KB`)
- `prompt_battery_results.json` (`432 KB`)
- `benchmark_100_ablation.json` (`721 B`)
- `eval_200_fast_latest.json` (`89 KB`)
- `eval_500_isolated_latest.json` (`338 KB`)
- Large `.jsonl` traces (`abc_7h_compare_latest.jsonl` 2.0 MB, `linked_6h_soak_latest.jsonl` 8.5 MB, `redteam_7h_latest.jsonl` 1.5 MB)
