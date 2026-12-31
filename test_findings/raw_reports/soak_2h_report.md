# Baxx 2-Hour Comprehensive Test & Soak Report

## 1. Unit Tests & Static Gates
| Check | Exit | Time (s) |
|---|---:|---:|
| `pytest` | `1` | 60.2 |
| `ruff` | `0` | 0.0 |
| `file_size_ratchet` | `0` | 0.0 |
| `bare_except_ratchet` | `0` | 0.6 |

## 2. RAG, PDF, sqlite-vec & Vision
- PDF matrix exit: `0` in `1.0s` (see `ab_matrix_stack_report.md`)
- `sqlite-vec` available: `True` | `Qwen2.5-VL-3B` vision available: `True`

## 1. Local LLM Inference Matrix (12 Prompts)
| Config | PASS | Avg (s) | p50 (s) | Max (s) | Exact tg tok/s | Avg PE (ms) | VRAM Peak (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `A_base` | 12/12 | 15.62 | 15.12 | 29.07 | 13.04 | 677.1 | 2736 |
| `B_cache256` | 12/12 | 16.0 | 17.02 | 38.16 | 12.98 | 679.6 | 2736 |
| `B_cache512` | 12/12 | 15.41 | 16.99 | 38.24 | 13.52 | 672.8 | 2736 |
| `D_draft8` | 12/12 | 17.68 | 20.93 | 34.28 | 11.56 | 791.4 | 2170 |

## 2. Coding Model Swap Matrix (6 Tasks, Clean WS + pytest)
| Config | File OK | pytest OK | Avg (s) | p50 (s) | Max (s) | Total (s) |
|---|---:|---:|---:|---:|---:|---:|
| `A_general_7b` | 6/6 | 3/6 | 86.83 | 62.66 | 151.34 | 520.96 |
| `B_coder_7b` | 6/6 | 5/6 | 93.32 | 82.46 | 131.56 | 559.9 |

## 5. Web / Fetch A/B Matrix
- Exit code: `-6` in `486.3s`

## 3. Minimal Full Check (Candidate Default)
- Exit code: `1` in `135.1s` (see `minimal_full_check_report.md`)

## 4. Randomized Live Soak
- Seed: `20261229` | Turns: `299` | PASS: `294` | WARN: `5` | FAIL: `0`
