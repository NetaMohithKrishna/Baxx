# 36-Prompt x 4-Combination Live Matrix (With vs Without Regexes)

- **Prompts:** `36` distinct | **Total runs:** `144`
- **Repo-root `structured_facts.db` clean:** `True`

## Summary
| Combination | PASS | FAIL | Accuracy | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|
| `C1_legacy_regex` | 32 | 4 | **88.9%** | 0.1 | 1.6 |
| `C2_gbnf_no_regex` | 32 | 4 | **88.9%** | 1438.6 | 2482.1 |
| `C3_gbnf_min_spine` | 34 | 2 | **94.4%** | 1440.2 | 2480.4 |
| `C4_native_min_spine` | 31 | 5 | **86.1%** | 5079.0 | 30030.4 |

## Failures Detail
- **`C1_legacy_regex`** (4 fail): `M01->llm`, `M04->llm`, `M05->llm`, `M06->llm`
- **`C2_gbnf_no_regex`** (4 fail): `S06->memory_save`, `C01->run_coding_task`, `C02->run_coding_task`, `T01->memory_recall`
- **`C3_gbnf_min_spine`** (2 fail): `C02->run_coding_task`, `T01->memory_recall`
- **`C4_native_min_spine`** (5 fail): `M02->llm`, `K03->mcp__math_solver__integrate_expr`, `K04->mcp__math_solver__solve_equation`, `D01->mcp__math_solver__solve_equation`, `T01->mcp__code_intel__search_code`
