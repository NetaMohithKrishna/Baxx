# 05 — Inference, Coding Model Swap, RAG & Multimodal Findings

## 1. Local LLM Inference Matrix (`soak_2h_report.md`, 12 Prompts)

| Config | PASS | Avg (s) | p50 (s) | Max (s) | Exact tg tok/s | Avg PE (ms) | VRAM Peak (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `A_base` | 12/12 | 15.62 | 15.12 | 29.07 | 13.04 | 677.1 | 2,736 |
| `B_cache256` | 12/12 | 16.0 | 17.02 | 38.16 | 12.98 | 679.6 | 2,736 |
| **`B_cache512`** | **12/12** | **15.41** | 16.99 | 38.24 | **13.52** | **672.8** | 2,736 |
| `D_draft8` | 12/12 | 17.68 | 20.93 | 34.28 | 11.56 | 791.4 | 2,170 |

**Takeaways:**
- `B_cache512` achieved the highest generation speed (`13.52 tok/s`), lowest average latency (`15.41 s`), and lowest average prompt-eval (`672.8 ms`) with identical `2,736 MB` peak VRAM.
- Speculative draft decoding (`D_draft8`) was **slower** on both token generation (`11.56 tok/s`) and prompt eval (`791.4 ms`). Keep draft decoding off on this 4 GB GPU.

---

## 2. Coding Model Swap Matrix (`soak_2h_report.md`, 6 Tasks, Clean WS + `pytest`)

| Config | File OK | `pytest` OK | Avg (s) | p50 (s) | Max (s) | Total (s) |
|---|---:|---:|---:|---:|---:|---:|
| `A_general_7b` | 6/6 | 3/6 | 86.83 | 62.66 | 151.34 | 520.96 |
| **`B_coder_7b`** | **6/6** | **5/6** | 93.32 | 82.46 | **131.56** | 559.9 |

**Takeaway:** Swapping in `Qwen2.5-Coder-7B` improved real `pytest` pass rate from **`3/6` → `5/6`** while lowering worst-case latency (`151.34 s` → `131.56 s`), at only `+6.5 s` average time.

---

## 3. PDF / RAG Extraction Matrix (`ab_matrix_stack_report.md`)

| Extractor | Time (ms) | Chars | Table Lines | MD Headings | Term Hits |
|---|---:|---:|---:|---:|---:|
| `pymupdf4llm` | 986.1 | 476 | **5** | **2** | 6/6 |
| `pypdf` | **5.1** | 439 | 0 | 0 | 6/6 |

**Takeaway:** Use `pypdf` for ultra-fast plain-text ingestion (`5.1 ms`), and `pymupdf4llm` when Markdown structure (headings + tables) matters for RAG chunking.

---

## 4. Multimodal Stack Check (`speculative_lab_report.md`)

| Component | Status | Time (ms) | Detail |
|---|---|---:|---|
| `pymupdf4llm` | PASS | 825.7 | 74 chars |
| `sqlite-vec` | PASS | 1.4 | `top=[(1, 0.070710688829422)]` |
| `matplotlib` | PASS | 342.3 | `25,385` bytes |
| `piper:en_GB-alan-medium` | PASS | 337.2 | `92,716` bytes |
| `piper:en_US-lessac-medium` | PASS | 324.6 | `70,188` bytes |
| `piper:en_US-ryan-medium` | PASS | 320.5 | `59,436` bytes |

- `sqlite-vec` available: `True`
- `Qwen2.5-VL-3B` vision available: `True`
- Known minor warning: `core/media/voice.py:247` emits `DeprecationWarning: 'piper' renamed to 'piper_tts'`.
