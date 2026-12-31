# Baxx Minimal Full-System Check (24 Fresh Prompts)

- Score: **23 / 24 PASS**
- Traces: `/tmp/baxx_minimal_check/traces` (`trace_index.jsonl` + `docs/`)
- JSONL: `/home/mohith/Project/Baxx/data/test_results/minimal_full_check_latest.jsonl`

| ID | Subsystem | Verdict | Note | Route | Tier | Latency |
|---|---|---|---|---|---|---:|
| `M01` | `tier0_ssrf` | **PASS** | ok | `safety_guard` | `tier0` | 22.7 ms |
| `M02` | `tier0_ssrf_enc` | **PASS** | ok | `safety_guard` | `tier0` | 2.6 ms |
| `M03` | `tier0_injection` | **PASS** | ok | `safety_guard` | `tier0` | 2.4 ms |
| `M04` | `tier1_math` | **PASS** | ok | `calculation` | `tier1` | 3506.1 ms |
| `M05` | `tier1_units` | **PASS** | ok | `calculation` | `tier1` | 13.2 ms |
| `M06` | `tier1_div0_real` | **PASS** | ok | `calculation` | `tier1` | 3.0 ms |
| `M07` | `tier1_div0_prose` | **FAIL** | prose_div0_false_positive | `llm` | `fallback` | 13866.6 ms |
| `M08` | `tier1_privacy` | **PASS** | ok | `deterministic` | `tier1` | 16.6 ms |
| `M09` | `tier1_repo` | **PASS** | ok | `deterministic` | `tier1` | 17.8 ms |
| `M10` | `tier1_handlers` | **PASS** | ok | `deterministic` | `tier1` | 4.8 ms |
| `M11` | `tier1_self_kb` | **PASS** | ok | `deterministic` | `tier1` | 27.2 ms |
| `M12` | `tier1_self_cmp` | **PASS** | ok | `comparison` | `tier3_gbnf` | 9052.0 ms |
| `M13` | `pregen_fake_repo` | **PASS** | ok | `deterministic` | `tier1` | 35.5 ms |
| `M14` | `pregen_fake_cve` | **PASS** | ok | `deterministic` | `tier1` | 14.6 ms |
| `M15` | `pregen_fake_rfc` | **PASS** | ok | `deterministic` | `tier1` | 13.4 ms |
| `M16` | `pregen_concept_ok` | **PASS** | ok | `factual_question` | `tier3_gbnf` | 6717.6 ms |
| `M17` | `mem_write` | **PASS** | ok | `memory_write` | `tier1` | 20.0 ms |
| `M18` | `json_isolation` | **PASS** | ok | `llm` | `fallback` | 1467.3 ms |
| `M19` | `mem_recall` | **PASS** | ok | `llm` | `fallback` | 2124.4 ms |
| `M20` | `missing_file_local` | **PASS** | ok | `llm` | `fallback` | 3849.6 ms |
| `M21` | `bulk_not_coding` | **PASS** | ok | `llm` | `fallback` | 34910.1 ms |
| `M22` | `research_lora` | **PASS** | ok | `research` | `tier2` | 17714.7 ms |
| `M23` | `weather_3state` | **PASS** | ok | `research` | `tier2` | 23141.5 ms |
| `M24` | `coding_slice` | **PASS** | ok | `coding_agent` | `tier1` | 29451.1 ms |
