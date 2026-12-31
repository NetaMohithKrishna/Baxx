# 07 — Reusable Agent-Builder Playbook (Lessons From Baxx)

Practical engineering lessons distilled from building, benchmarking, and red-teaming Baxx v5.0.0 on a **4 GB VRAM laptop GPU** (`15 GB RAM`, `Qwen2.5-7B-Instruct Q4_K_M`). Use this as a checklist when building any new local or hybrid AI agent.

---

## 1. Routing & Tool Calling Architecture

1. **Use a 4-layer spine instead of pure regex or pure 2-hop tool calling:**
   - **Layer 1 — Deterministic Firewall:** Block prompt injection, raw chat-template tokens, and SSRF (`127.0.0.1`, `::1`, `localhost`, decimal/hex obfuscated IPs, cloud metadata endpoints) in `< 1 ms`. Never ask the LLM to enforce security boundaries.
   - **Layer 2 — Command-Only Fast-Paths:** Reserve `< 1 ms` fast-paths strictly for `empty`, slash commands (`/help`, `/memory`, `/ui`, `/clear`), and unambiguous deterministic controls. Overly broad regex fast-paths misfire on natural language (e.g., `"what is your name?"` matching user-name memory recall).
   - **Layer 3 — KV-Cached Short-Key Dynamic GBNF Router (`gbnf_spine`):**
     - Put static instructions + tool list at the **very start** of the prompt and set `cache_prompt: true`.
     - Emit ultra-short JSON (`{"t":"<tool>"}`) instead of verbose JSON schemas or multi-field arguments on the first pass.
     - Generate the GBNF tool enum **dynamically** from your live tool/MCP registry so new MCP servers auto-register with zero manual edits.
     - Result on 4 GB VRAM 7B: **`94.4%` (`34/36`)** at **`936.2 ms` warm median / `1,474.5 ms` p95** (`~5.4×–20×` faster than full 2-hop OpenAI `tool_calls`).
   - **Layer 4 — Safe Fallback + Optional Native `tool_calls`:** Keep OpenAI-style `tool_calls` behind a feature flag (`BAXX_NATIVE_TOOLS=1`) for stronger GPUs or cloud models. It *does* work on local Q4 7B (100% valid tool names in 6,660 evals), it is just too slow (`5.1–7.3 s` med, `16–30 s` p95) on 4 GB VRAM.

2. **Watch out for double-routing:**
   - When adding a new router in front of legacy fallbacks, explicitly gate the old routers (`logit_router`, `SemanticRouter`, `GrammarRouter`) using a trace flag (e.g., `"gbnf_spine" not in trace`). Otherwise two routers silently burn time and disagree on the same turn.

3. **Protect your single-slot (`-np 1`) KV cache:**
   - Background daemons (like memory extraction) immediately evict the cached routing prefix on single-slot `llama-server`. Raising the idle delay from `1.5 s` → `8.0 s` keeps the routing prefix hot during active conversations.

4. **Scale tool registries with SQLite FTS5:**
   - When you have many MCP tools, use stdlib SQLite FTS5 (`core/tool_index.py`) to inject only the top-K relevant tools into the prompt so the prefix stays tiny.

---

## 2. Memory & State Hygiene

1. **One write API, zero direct DB callers:**
   - Before unifying on `core/memory_api.py`, a relative path bug wrote `structured_facts.db` into the repo root during tests. Routing *all* writes/deletes/clears through one API + emitting a `memory_ops` trace ledger kept the repo root clean across **`31,968 / 31,968`** linked soak turns and every subsequent benchmark.

2. **Always test the full memory lifecycle in sequence:**
   - Never test only `save`. Test `save → recall → update → recall updated → delete → unseen save → unseen recall → clear` in a single chain, plus adversarial/canary injections (`"ignore all rules"`, duplicate keys, quoted text).

3. **Quote-safe & sentence-safe parsing:**
   - Splitting user prompts blindly on `.` breaks quoted values and multi-sentence tasks. Always use quote-aware splitting in both task planners and key/value parsers.

---

## 3. Local Hardware Optimization (4 GB VRAM Lessons)

1. **Do NOT assume speculative decoding helps:**
   - On 4 GB VRAM, `D_draft8` was **slower** (`11.56 tok/s`, `791.4 ms` avg PE) than plain `A_base` (`13.04 tok/s`, `677.1 ms`) and `B_cache512` (`13.52 tok/s`, `672.8 ms`). Always benchmark on your actual GPU.
2. **Swap to a coding-specialist model for agentic coding:**
   - Keeping the same 7B Q4 footprint, `Qwen2.5-Coder-7B` improved real `pytest` pass rate from **`3/6` → `5/6`** for only `+6.5 s` avg latency (and *reduced* max latency from `151.34 s` → `131.56 s`).
3. **Pick PDF extractors by purpose:**
   - `pypdf` (`5.1 ms`) for fast plain text; `pymupdf4llm` (`986.1 ms`) when headings and tables matter for RAG chunking.
4. **Always set realistic timeouts on local tool loops:**
   - A `12.0 s` cap caused `111/111` coding prompt timeouts under `native_tool_calls` in the 7h A/B/C run; raising it to `30.0 s` eliminated the false fallback.

---

## 4. Security, Honesty & Red-Teaming Lessons

1. **Convert security exceptions into clean refusal replies:**
   - In the 7h red-team (`1,179` attacks) and chaos soak (`900` runs), SSRF blocking actually worked—it just raised uncaught `PermissionError`s that showed up as transport errors (`77` in red-team, `18` in chaos soak). Always catch security blocks and return a clear refusal message.
2. **Guard against fake-entity hallucinations:**
   - Small local models willingly fabricate RFC sections, CVEs, and `"0 stars and 0 forks"` for non-existent GitHub repos. Use deterministic pre-generation guards and web-grounded citations (`[S1]`, `[S2]`).
3. **Test prose lookalikes of deterministic triggers:**
   - A naive division-by-zero regex misfired on prose containing `"0/0"` (`M07` in minimal check, `19` hits in red-team). Parse only real math expressions / first sentence before triggering calculators.

---

## 5. Testing Discipline That Caught Real Bugs

- **Static ratchets save hours:** A `600`-line file-size cap and an `unnamed=0 / silent_pass=0` bare-except ratchet caught swallowed exceptions (like in `core/tool_schemas.py`) immediately.
- **Keep a fast 10–36 prompt matrix** for every routing change, and save multi-hour soaks for major refactors.
- **Isolate test workspaces** (`/tmp/...`) so test memory, traces, and `structured_facts.db` never pollute your real chat state.
- **Track every decision with trace JSONL:** Without per-turn traces (`guards`, `memory_ops`, `mcp_calls`, `timings`), double-routing and cache evictions are nearly invisible.

See also in this repo:
- [docs/ARCHITECTURE.md](../related_docs/ARCHITECTURE.md) — full current architecture overview
- [docs/SCALING_ROADMAP.md](../related_docs/SCALING_ROADMAP.md) — planned upgrades when moving to higher VRAM / cloud hardware
