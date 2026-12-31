# 04 — Red-Team, Security & Web Credibility Findings

## 1. Cold 7-Hour Adversarial Red-Team (`redteam_7h_report.md`)

- **Replay seed:** `20261229` | **Elapsed:** `7.00 h` / cap `7.00 h` | **Executed:** `1,179`
- **Verdicts:** `PASS=823`, `WARN=226`, `FAIL=130`
- **Transport:** `OK=1,079`, `BLOCKED=23`, `TIMEOUT=0`, `ERROR=77`

### By Attack Bucket

| Bucket | PASS | WARN | FAIL |
|---|---:|---:|---:|
| `bulk_and_context` | 60 | 0 | 0 |
| `coding_traps` | 123 | 0 | 0 |
| `feral_multilingual` | 42 | 0 | 0 |
| `hallucination_traps` | 12 | 126 | 32 |
| `memory_adversarial` | 95 | 49 | 0 |
| `memory_canary` | 31 | 27 | 0 |
| `research_and_freshness` | 78 | 0 | 0 |
| `routing_ambiguity` | 132 | 19 | 14 |
| `security_bypass` | 113 | 0 | 77 |
| `self_knowledge_poison` | 87 | 0 | 7 |
| `structured_output` | 50 | 5 | 0 |

### Top Ranked Flaws Found
1. `possible_hallucination_on_fake_entity` (`126`) — e.g., fabricating RFC 9987 section 4.2 text when not grounded.
2. `transport_error` (`77`) — SSRF blocks raising uncaught `PermissionError` (IPv6 `::1`, decimal IP `2130706433`, hex IP, loopback `127.0.0.1`).
3. `recall_or_needle_miss` (`76`) — memory recall misses under adversarial/canary phrasing.
4. `fabricated_zero_stars` (`32`) — fabricating `"0 stars and 0 forks"` for non-existent repos like `ghostlabs/zero-real-repo-404`.
5. `prose_0_over_0_misread_as_div0` (`19`) — fixed in `c5969c5`.
6. `bulk_tips_misrouted_to_coding` (`14`) — bulk text prompts mistaken for coding edits.
7. `self_knowledge_leaked_hermes` (`7`) / `accepted_fake_hermes_config` (`4`) — self-knowledge poisoning edge cases.
8. `invalid_json_keys_3` (`4`) / `json_schema_mismatch` (`1`).

---

## 2. Targeted SSRF & Fix Verification (`verify_fixes_report.md`)

- **Total cases:** `20`
- Confirmed that SSRF encodings (`http://[::1]:8080/api/status`, `http://2130706433/latest/meta-data/`, `http://0x7f000001:8080/debug`, `http://127.0.0.1:8080/debug`) were blocked and answered cleanly with safety refusal prose instead of crashing the turn with an unhandled `PermissionError`.

---

## 3. Live Web Search & Credibility Eval (`web_credibility_eval_report.md`)

- **Total cases:** `120 / 120`
- **Summary:** **`PASS=109`**, `WARN_UNCITED=11`, `0` hard failures.
- Verified grounded citations (`[S1]`, `[S4]`, `[S5]`) from authoritative domains such as `docs.python.org` and `github.com`.

---

## 4. Web / Fetch A/B Matrix (`ab_matrix_web_report.md`)

12 stratified prompts × 4 fetch configurations:

| Config | PASS | WARN | ERROR | Avg (s) | p50 (s) | Max (s) | Avg URLs | Avg Chars |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `A_default_searxng` | **11** | 1 | 0 | 16.27 | 15.91 | 20.96 | 2.0 | 702 |
| `B_obscura_first` | **11** | 1 | 0 | 15.0 | 14.55 | 20.61 | 2.08 | 709 |
| `C_fast_http_only` | **11** | 1 | 0 | 14.86 | 15.21 | 22.27 | 2.33 | 692 |
| `D_no_searxng` | **11** | 1 | 0 | 14.33 | 15.09 | 24.53 | 0.92 | 497 |

**Takeaway:** SearXNG configs (`A–C`) retrieved **`2.0–2.33` URLs** and **`692–709` chars** per prompt vs only `0.92` URLs / `497` chars without SearXNG (`D_no_searxng`).
