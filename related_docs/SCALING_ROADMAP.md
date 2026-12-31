# Baxx Hardware Scaling & Architecture Roadmap

This document records **what is verified today on 4 GB VRAM** and the exact, zero-rewrite path to unlock **stronger brains, native tool-calling, and smaller core glue** as hardware grows.

---

## 1. Verified Baseline (4 GB RTX 3050 Laptop, `Qwen2.5-7B-Instruct Q4_K_M`)

All numbers below come directly from live local runs in `data/test_results/`:

| Architecture | Accuracy | Median | p95 | Notes |
|:---|---:|---:|---:|:---|
| **`legacy_router`** (regexes, `0` LLM routing) | `88.9%` (`32/36` matrix) / `58.3%` (`7/12` unseen) | `0.1 ms` | `1.6 ms` | Fastest on covered patterns; misses unseen memory phrasings (`M01`, `M04`, `M05`, `M06`) |
| **`C3_gbnf_min_spine`** (Firewall + `no_edit` + fast-path + GBNF) | **`94.4%`** (`34/36`) / **`100%`** (`12/12` live) | **`936 ms`** *(cached)* | **`1,475 ms`** *(cached)* | Auto-discovers MCP tools via `ToolIndex` + `build_tool_schemas()` (`cd5737c`) |
| **`native_tool_calls`** (`BAXX_NATIVE_TOOLS=1`, OpenAI 2-hop) | `86.1%` (`31/36`) | `5,079 ms` | `30,030 ms` | Auto-discovered `mcp__math_solver__solve_equation` (`111/111`); too noisy/slow on 7B Q4 |

**7-Hour A/B/C Stability Run (`6,660` evals, `421 min`):** `legacy_router` `97.7%`, `native_tool_calls` `85.0%`, `gbnf_tool_loop` `75.0%` (memory omitted in initial prompt). Repo-root `structured_facts.db` remained clean (`False`).  
**3-Hour Linked Soak (`31,879` evals, `101.9 min`):** `31,879/31,879 PASS` (`0` failures).  
**7-Hour Speculative Draft Trial:** `draft_off` (`14.65 tok/s`) beat `draft_on` (`12.62 tok/s`) across all `n_max` (`2/4/8`) — keep `BAXX_DRAFT_MODEL=off` on 4 GB VRAM.

---

## 2. Two Gears, One Universal Body

Baxx already separates the **body** from the **brain gear**:

- **Shared body (never changes across hardware):**
  - Security spine: `safety_guard`, `ssrf_guard`, `edits_files_allowed`, `ToolGate`, `bwrap`, `SecretVault`.
  - Unified memory: [`core/memory_api.py`](../core/memory_api.py) (`memory.json` + SQLite `StructuredMemoryStore` + `memory_ops` trace ledger).
  - Universal tool registry: [`core/tool_schemas.py`](../core/tool_schemas.py) (`build_tool_schemas()` auto-discovers core + enabled MCP tools) + [`core/tool_index.py`](../core/tool_index.py) (SQLite FTS5 top-K pruning).
  - Pure parallel-safe I/O contract: [`core/turn_handler/unified_router.py`](../core/turn_handler/unified_router.py) (`TurnInput → UnifiedRouteDecision → TurnOutput`, `TurnPipeline`).
  - Observability: `/inspector` SSE traces (`unified_input`, `unified_decision`, `turn_contract`, `memory_ops`, `mcp_calls`, `turn_telemetry`).

- **Gear 1 — 4 GB VRAM (`BAXX_ROUTER_MODE=gbnf_spine`):**
  - Firewall → `<1 ms` fast-paths → SQLite FTS5 top-K tools → short `{"t":"<tool>"}` GBNF grammar with `cache_prompt: True`.
- **Gear 2 — Bigger Local GPU or Cloud API (`BAXX_NATIVE_TOOLS=1`):**
  - Firewall → `<1 ms` fast-paths → standard OpenAI/MCP 2-hop `tool_calls` loop over any `/v1/chat/completions` endpoint.

---

## 3. Upgrade Plan by Hardware Tier

### Tier A — Today (`4 GB VRAM` Laptop, `7B Q4`)
1. Finish direct execution for `gbnf_spine`'s `web_search`, `provenance`, `memory_save`, and `memory_recall` picks in [`core/turn_handler/coordinator.py`](../core/turn_handler/coordinator.py) (so it stops falling through to `pre_router.py`).
2. Keep `BAXX_DRAFT_MODEL=off` and background memory extraction `idle_delay_s=8.0` (protects the single-slot `-np 1` KV cache).
3. Flip `BAXX_ROUTER_MODE=gbnf_spine` to default **after** direct execution passes a fresh unseen chat test.

### Tier B — Mid Hardware (`8–12 GB VRAM`, `14B Q4` / `Qwen2.5-Coder-14B` / Dual-Slot)
1. **Run `llama-server` with `-np 2` (2 parallel slots):**
   - Slot 0 serves foreground chat with a **permanently hot KV prefix cache**.
   - Slot 1 runs the background memory extraction daemon + `TurnPipeline` parallel tasks with **zero KV eviction**.
2. **Swap `baxx-qwen2.5-7b` → `14B` model** (no code changes needed — drop GGUF into `models/`).
3. **Re-run `scripts/test_hybrid_matrix_36.py`:** test whether `C4_native_min_spine` (`BAXX_NATIVE_TOOLS=1`) beats `gbnf_spine` on accuracy & tool selection.
4. Keep **Docling** (`BAXX_PDF_ENGINE=docling`), **Whisper**, and **Piper** running smoothly with headroom.

### Tier C — High Hardware (`16–24 GB+ VRAM`, `32B Q4` or Cloud OpenAI-Compatible Hybrid)
1. **Switch primary gear to `BAXX_NATIVE_TOOLS=1`** (standard OpenAI/MCP multi-hop `tool_calls`).
2. **Retire redundant intent-guessing regex layers** (in stages, verified against `scripts/test_hybrid_matrix_36.py`):
   - `core/intent_engine/` (`89` regexes)
   - `core/apis/*_queries.py` (`83` regexes)
   - `core/mcp/intent_router.py` (`23` regexes)
   - Overlapping `core/turn_handler/` heuristics
3. **Keep ONLY the permanent spine:**
   - Security/firewall regexes (`security.py`, control tokens, SSRF, `ToolGate`, `bwrap`, `SecretVault`).
   - Exact parsers/formatters (`citations.py`, `calculator.py`, `date_time.py`, `voice.py`, `archive_scan.py`).
   - `<1 ms` obvious fast-paths (`empty`, `/commands`, `greeting`, `thanks`).
4. **Always-on concurrent service:** Run `TurnPipeline(max_workers=4..6)` across multi-account Web UI, `/voice`, and mobile companion simultaneously.
5. **Skip 2nd hop for already-formatted tool replies** (`Saved: ...`, `Forgotten.`, `Solutions (...): ...`) to keep latency crisp.

### Tier D — Optional Long-Term Upgrades (Any Tier)
- **QLoRA tool-calling adapter** trained on curated `data/traces/` (once `500–1,000+` real verified `(prompt, tool, args)` turns exist) — boosts local 7B/14B accuracy with zero extra VRAM.
- **Stable-signed Android APK + in-app update check** (GitHub Release asset + persistent signing keystore in GitHub Secrets).
- **Scheduled research automations** (Khoj-style morning digest) only once daily use justifies it.

---

## 4. Non-Negotiable Rules When Upgrading
1. **Never remove the deterministic firewall** (`safety_guard`, `ssrf_guard`, `ToolGate`, `bwrap`, `SecretVault`) — an LLM is never the security boundary.
2. **Always keep repo checks green:** `<= 600` lines per module (`0` grandfathered), `0/0` bare/silent excepts, `ruff` clean, and repo-root `structured_facts.db` absent.
3. **Prove every layer deletion with a live matrix run** (`scripts/test_hybrid_matrix_36.py` + real unseen multi-turn chats) before removing old code.
