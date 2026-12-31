# Baxx v5.0.0 Speculative Lab Report (`--hours 0.3`)

## 1. Multi-Turn Follow-Up & Guard Chains
| Chain | Step | PASS | Route | Guards | ms |
|---|---|---:|---|---|---:|
| `nvidia_chain` | 1 | PASS | `research` | `[]` | 19675.9 |
| `nvidia_chain` | 2 | PASS | `research` | `[]` | 15432.8 |
| `personal_ai_chain` | 1 | PASS | `research` | `['logit_router:S:0.89', 'gbnf_routed:web_search']` | 14953.0 |
| `personal_ai_chain` | 2 | PASS | `llm` | `['logit_router:C:0.37']` | 2553.1 |
| `tomllib_guard` | 1 | PASS | `research` | `['logit_router:S:1.00', 'gbnf_routed:web_search']` | 10792.2 |

- Total: **5/5**

## 2. Singular-Slot Memory Stress
- Result: **`PASS`** (junk_blocked=True, name_ok=True, loc_ok=True, hist_ok=True)

## 6. Multimodal Check (PDF, `sqlite-vec`, Chart, Piper Voices)
| Component | OK | Time (ms) | Detail |
|---|---:|---:|---|
| `pymupdf4llm` | PASS | 825.7 | 74 chars |
| `sqlite-vec` | PASS | 1.4 | top=[(1, 0.070710688829422)] |
| `matplotlib` | PASS | 342.3 | 25385 bytes |
| `piper:en_GB-alan-medium` | PASS | 337.2 | 92716 bytes |
| `piper:en_US-lessac-medium` | PASS | 324.6 | 70188 bytes |
| `piper:en_US-ryan-medium` | PASS | 320.5 | 59436 bytes |

## 7. Mutation Fuzzing
- Score: **10/10 PASS** (typos, casing flips, filler clauses)
