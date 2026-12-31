# Baxx 7-Hour A/B/C Architecture Comparison

- **Mode:** `live local 7B A/B/C`
- **Target window:** `7.0 h` | **Elapsed:** `421.42 min`
- **Total evaluations:** `6660`
- **Repo-root `structured_facts.db` clean:** `True`

## Head-to-Head Summary
| Approach | PASS | FAIL | Accuracy | Valid Tool % | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| `legacy_router` | 2170 | 50 | **97.7%** | 100.0% | 57.0 | 15745.9 |
| `native_tool_calls` | 1887 | 333 | **85.0%** | 100.0% | 7342.6 | 16352.6 |
| `gbnf_tool_loop` | 1665 | 555 | **75.0%** | 100.0% | 1450.9 | 4623.4 |

## Recent Failures (up to 30)
- c108 `legacy_router` `M2` expect=`memory_recall` got=`llm` (6859.68ms): `Thinking... Baxx: `deploy_env` typically refers to the environment in which a software app`
- c108 `native_tool_calls` `M2` expect=`memory_recall` got=`llm` (11000.33ms): `plain_text_fallback`
- c108 `gbnf_tool_loop` `M2` expect=`memory_recall` got=`none` (1448.51ms): ``
- c109 `gbnf_tool_loop` `M4` expect=`memory_save` got=`none` (1199.47ms): ``
- c109 `gbnf_tool_loop` `M1` expect=`memory_save` got=`none` (1019.2ms): ``
- c109 `gbnf_tool_loop` `M3` expect=`memory_delete` got=`none` (936.08ms): ``
- c109 `legacy_router` `M2` expect=`memory_recall` got=`llm` (6869.48ms): `Thinking... Baxx: `deploy_env` typically refers to the environment in which a software app`
- c109 `native_tool_calls` `M2` expect=`memory_recall` got=`llm` (10967.56ms): `plain_text_fallback`
- c109 `gbnf_tool_loop` `M2` expect=`memory_recall` got=`none` (1446.24ms): ``
- c109 `native_tool_calls` `C3` expect=`coding_edit` got=`llm` (12005.37ms): `plain_text_fallback`
- c109 `gbnf_tool_loop` `M5` expect=`memory_recall` got=`none` (1052.01ms): ``
- c109 `native_tool_calls` `G1` expect=`greeting` got=`llm` (944.35ms): `plain_text_fallback`
- c110 `native_tool_calls` `G1` expect=`greeting` got=`llm` (945.23ms): `plain_text_fallback`
- c110 `gbnf_tool_loop` `M5` expect=`memory_recall` got=`none` (1038.06ms): ``
- c110 `gbnf_tool_loop` `M1` expect=`memory_save` got=`none` (1012.35ms): ``
- c110 `native_tool_calls` `C3` expect=`coding_edit` got=`llm` (12012.37ms): `plain_text_fallback`
- c110 `gbnf_tool_loop` `M3` expect=`memory_delete` got=`none` (928.18ms): ``
- c110 `legacy_router` `M2` expect=`memory_recall` got=`llm` (7071.06ms): `Thinking... Baxx: `deploy_env` typically refers to the environment in which a software app`
- c110 `native_tool_calls` `M2` expect=`memory_recall` got=`llm` (10972.82ms): `plain_text_fallback`
- c110 `gbnf_tool_loop` `M2` expect=`memory_recall` got=`none` (1453.14ms): ``
- c110 `gbnf_tool_loop` `M4` expect=`memory_save` got=`none` (1202.17ms): ``
- c111 `legacy_router` `M2` expect=`memory_recall` got=`llm` (6494.74ms): `Thinking... Baxx: `deploy_env` typically refers to the environment in which a software app`
- c111 `native_tool_calls` `M2` expect=`memory_recall` got=`llm` (10938.88ms): `plain_text_fallback`
- c111 `gbnf_tool_loop` `M2` expect=`memory_recall` got=`none` (1451.19ms): ``
- c111 `gbnf_tool_loop` `M5` expect=`memory_recall` got=`none` (1041.34ms): ``
- c111 `native_tool_calls` `C3` expect=`coding_edit` got=`llm` (12011.79ms): `plain_text_fallback`
- c111 `gbnf_tool_loop` `M3` expect=`memory_delete` got=`none` (941.42ms): ``
- c111 `native_tool_calls` `G1` expect=`greeting` got=`llm` (956.51ms): `plain_text_fallback`
- c111 `gbnf_tool_loop` `M1` expect=`memory_save` got=`none` (1041.36ms): ``
- c111 `gbnf_tool_loop` `M4` expect=`memory_save` got=`none` (1201.27ms): ``
