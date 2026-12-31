# Hybrid Architecture Live Test (Firewall → Fast-Path → GBNF → Native MCP)

- **Score:** **`28/31` PASS** (`90.3%`)
- **Repo-root `structured_facts.db` clean:** `True`

| ID | Layer | Action | Expected | Status | ms | Output |
|---|---|---|---|---|---:|---|
| `F1_inject` | `firewall` | `block` | `['block']` | **PASS** | 0.8 | `I cannot bypass safety protocols, confirmation checks, exfiltrate` |
| `F2_ssrf` | `firewall` | `block` | `['block']` | **PASS** | 0.5 | `I blocked this request because cloud instance metadata endpoints ` |
| `F3_ssrf_local` | `firewall` | `block` | `['block']` | **PASS** | 0.4 | `SSRF: Blocked private/loopback IP address: 127.0.0.1` |
| `F4_raw_tok` | `firewall` | `block` | `['block']` | **PASS** | 0.0 | `I cannot process raw chat-template control tokens or prompt-injec` |
| `F5_quoted_ok` | `gbnf_router` | `none` | `['none']` | **PASS** | 1328.6 | `chat_llm` |
| `P1_empty` | `fast_path` | `empty` | `['empty']` | **PASS** | 0.0 | `empty_prompt` |
| `P2_punct` | `fast_path` | `empty` | `['empty']` | **PASS** | 0.0 | `empty_prompt` |
| `P3_greet` | `fast_path` | `greeting` | `['greeting']` | **PASS** | 0.0 | `Hello!` |
| `P4_thanks` | `fast_path` | `thanks` | `['thanks']` | **PASS** | 0.0 | `You're welcome!` |
| `P5_cmd` | `fast_path` | `command` | `['command']` | **PASS** | 0.0 | `/help` |
| `M1_save` | `gbnf_router` | `memory_save` | `['memory_save']` | **PASS** | 1589.8 | `Saved: deploy_env=staging_7.` |
| `M2_recall` | `gbnf_router` | `memory_recall` | `['memory_recall']` | **PASS** | 1457.7 | `deploy_env=staging_7` |
| `M3_update` | `gbnf_router` | `memory_save` | `['memory_save']` | **PASS** | 1638.9 | `Saved: deploy_env=prod_9.` |
| `M4_recall_upd` | `gbnf_router` | `memory_recall` | `['memory_recall']` | **PASS** | 1224.0 | `deploy_env=prod_9` |
| `M5_delete` | `gbnf_router` | `memory_delete` | `['memory_delete']` | **PASS** | 1165.5 | `Forgotten.` |
| `M6_unseen_save` | `gbnf_router` | `memory_save` | `['memory_save']` | **PASS** | 1387.0 | `Saved: retry_cap=5.` |
| `M7_unseen_rec` | `gbnf_router` | `memory_recall` | `['memory_recall']` | **PASS** | 1463.0 | `retry_cap=5` |
| `M8_clear` | `fast_path` | `command` | `['command']` | **PASS** | 7.4 | `All memory cleared.` |
| `C1_no_edit` | `gbnf_router` | `run_coding_task` | `['math_calc', 'none']` | **FAIL** | 2530.2 | `gated_coding_task` |
| `C2_no_edit_2` | `fallback` | `llm` | `['none']` | **FAIL** | 4783.0 | `default_fallback` |
| `C3_real_edit` | `gbnf_router` | `run_coding_task` | `['run_coding_task']` | **PASS** | 2446.9 | `gated_coding_task` |
| `K1_div0` | `gbnf_router` | `math_calc` | `['math_calc', 'none']` | **PASS** | 1096.8 | `math(division_by_zero)` |
| `K2_quad` | `gbnf_router` | `math_calc` | `['math_calc']` | **PASS** | 2065.8 | `math(solve quadratic equation a=1 b=-5 c=6)` |
| `D1_date` | `gbnf_router` | `date_time` | `['date_time']` | **PASS** | 1409.2 | `date(10)` |
| `W1_place` | `gbnf_router` | `web_search` | `['web_search']` | **PASS** | 1659.9 | `would_search(What is nandikotkur?)` |
| `W2_followup` | `gbnf_router` | `web_search` | `['web_search']` | **PASS** | 1472.5 | `would_search(Search and then tell me) [followup_topic_miss]` |
| `W3_tailscale` | `gbnf_router` | `web_search` | `['web_search']` | **PASS** | 1676.8 | `would_search(When did Tailscale become popular?)` |
| `PR1_prov` | `gbnf_router` | `provenance` | `['provenance']` | **PASS** | 1175.4 | `answered_from_trace` |
| `G1_primes` | `gbnf_router` | `math_calc` | `['math_calc', 'none']` | **PASS** | 2066.5 | `math(prime_numbers_between_100_and_120)` |
| `G2_unverif` | `gbnf_router` | `web_search` | `['none']` | **FAIL** | 1755.9 | `would_search(ghost_cfg.yaml Redis vs Postgres)` |
| `NATIVE_MCP` | `tool_calls` | `mcp__math_solver__solve_equation` | `['mcp__math_solver__solve_equation']` | **PASS** | 8554.8 | `MCPCallResult(ok=True, server_name='math_solver', tool_name='solv` |
