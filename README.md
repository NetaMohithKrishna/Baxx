# Baxx

[![CI](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/ci.yml/badge.svg)](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/ci.yml)

**A private, local-first AI assistant in Python.** Run math, memory, notes, chat-scoped document search, web research, MCP tools, coding tasks, and an isolated browser directly on your machine—with fail-closed permissions and live trace inspection.

> **Version:** 5.0.0  
> **Latency Policy:** 0 LLM calls for deterministic tools; 1 local `llama.cpp` call for chat/reasoning.  
> **Security Model:** Default-deny `ToolGate` (`enforce`), `bwrap` OS sandboxing, AES-256-GCM SecretVault, `0600` local state.

---

## See It In Action

<img width="1920" height="1046" alt="image" src="https://github.com/user-attachments/assets/27634cb9-be19-4533-9afc-2c623a34b9e7" />
<img width="1920" height="1046" alt="image" src="https://github.com/user-attachments/assets/6a54e5e4-388c-4910-a77b-5c7f879dd268" />
<img width="1920" height="1046" alt="image" src="https://github.com/user-attachments/assets/af9e6aee-7934-448c-8ff7-edbaeb970619" />


<!--
Replace the placeholder lines below with your screenshots or GIFs:
- Web Workbench (Chat + Document Attachments + Floating Notes)
- Live /inspector Execution Trace
- CLI Fast-Path / Coding Agent Demo
-->

&nbsp;

&nbsp;

```text
# 1. Deterministic fast-path (0 LLM calls, <3 ms)
Baxx > ((245.5 * 8.2) - 113.1) / 16
Baxx: 118.75

# 2. Live MCP database query (0 LLM calls via fast-path)
Baxx > list tables in demo.db
{"db_name": "demo.db", "tables": ["tasks"]}

# 3. Chat-scoped documents (attach PDF/DOCX/TXT/MD right in the chat box or via CLI)
Baxx > /rag query propulsion ratio
Found 1 relevant excerpt(s): [spec.txt | score=0.84] ...

# 4. Grounded web research & isolated Playwright browsing
Baxx > /research OpenTelemetry Python SDK release highlights
Baxx > /browser agent Open news.ycombinator.com and summarize the top 3 links

# 5. Scoped local coding agent (7B default, Search/Replace patches, test verification)
Baxx > /agents Add add(a, b) to calculator.py | python3 -m pytest
```

> **Tip:** Launch the Web Workbench (`python baxx.py --ui`) for ChatGPT-style per-chat document attachments, a floating minimizable/maximizable **Notes** window, encrypted SecretVault management, and the live `/inspector` trace viewer.

---

## Quickstart

### 1. Setup
```bash
git clone https://github.com/NetaMohithKrishna/Baxx.git
cd Baxx
./setup.sh
```
`setup.sh` checks Python 3.10+ and GPU/CPU hardware, creates `.venv`, installs `requirements.txt`, initializes `data/` and `models/`, sets `0600` permissions on `.env` and `permissions.json`, and registers the core built-in tools (`calculator`, `date_time`, `memory`, `facts`, `obsidian`, `rag`—with `coding_agent` and `baxx_qwen7b` enabled once configured).

### 2. Launch
```bash
# Standard launchers
./scripts/baxx-run                  # CLI
python baxx.py --ui                 # Web Workbench at http://127.0.0.1:8765
python baxx.py --quiet              # CLI without per-turn telemetry

# Extra host isolation (Linux bwrap; hides host $HOME)
./scripts/baxx-sandbox              # Sandboxed CLI
./scripts/baxx-sandbox --ui         # Sandboxed Web UI
```

### 3. Local LLM Engine (Optional for Tools, Needed for Chat/Coding)
Calculator, date/time, memory, hardware facts, Obsidian notes, and RAG work **without any LLM**. For chat, synthesis, and coding:
- **Zero-config (Recommended):** Run `python baxx.py --ui`, open **Engine & Setup**, and let Baxx match a GGUF model and `llama-server` to your RAM/VRAM.
- **Manual:** Build [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) and drop a GGUF model (e.g., `Qwen2.5-7B-Instruct` or `Qwen2.5-1.5B-Instruct`) into `models/`.

### 4. Isolated Deployment (Docker / Linux Service / Windows)
- **Docker (recommended across OSes, non-root, read-only rootfs, no host `$HOME` mount):**
  ```bash
  docker compose run --rm baxx      # Isolated CLI
  docker compose up -d baxx-ui      # Isolated Web UI (http://127.0.0.1:8765)
  ```
- **Dedicated Linux user (`/opt/baxx`):**
  ```bash
  sudo ./setup.sh --isolated
  sudo -u baxx-svc /opt/baxx/scripts/baxx-run
  ```
- **Windows 10/11:** Use Docker Desktop (`docker compose up -d baxx-ui`), or run natively with `.\scripts\setup.ps1` and `.\scripts\baxx-win.bat --ui`.

---

## Key Features

- **Instant Local Tools:** Calculator, date/time/timezone math, hardware facts, and persistent memory respond directly without waking the LLM.
- **Per-Account & Per-Chat Documents (RAG):** Upload PDF, DOCX, HTML, Markdown, CSV, or code directly in chat or in **Documents & Notes**; hybrid SQLite FTS5 + MiniLM search stays isolated per account *and* per chat, with automatic prompt grounding.
- **Notes Vault + Floating Notes Window:** Built-in local Markdown (`.md`, Obsidian-compatible) vault accessible from **Documents & Notes** or a persistent floating Notes button (compact dock or maximized workspace) on any tab.
- **Unified Declarative Routing & 1,100 Verified Recipes:** Single lazy `HandlerRegistry` (`core/handler_registry.py`, 12 built-in handlers, 0 collisions) driving Tier 1 deterministic fast paths, Tier 2 `SemanticRouter` (revision-aware MiniLM), and Tier 3 `GrammarRouter` (GBNF 7B, triggered only on Tier 2 `"clarify"` with top-K pruning and pinned `clarify`/`llm_synthesis`). Coding turns automatically inject up to 2 syntax-verified local recipes from `data/recipes/verified_recipes.json` (11 categories × 100, pre-tokenized `<0.5 ms` lookup, 0 extra VRAM).
- **Typed `ToolResult` Boundaries & Opt-In Hash-Pinned Plugins:** Structured `{ok, code, retryable, data, error, gate_decision}` envelopes across APIs, browser, MCP, and mutating slash commands (`core/mutating_commands.py`), pure `ContextVar` output capture (`core/output.py`), centralized `core/paths.py`, and an opt-in SHA-256 hash-pinned plugin loader (`core/plugins.py`, disabled by default).
- **Web Research & Comet-Lite Browser:** Multi-source search (local SearXNG, zero-key APIs, DDGS) with `trafilatura` Markdown extraction, citation grounding, isolated Playwright Firefox/Chromium browsing, DOM-ref batching, and same-engine CAPTCHA handoff.
- **MCP Servers & Safe Tool Store:** Connect stdio/HTTP MCP servers or install GitHub repos/archives into isolated `.venv`s with trust tiers and automatic smoke checks.
- **Autonomous Coding Agent:** Single-pass task decomposition, surgical `<<<SEARCH / === / >>>REPLACE` patching, scoped test execution, and failure reports on local 7B by default.
- **Multi-Account Web Workbench & Remote Tunnel:** Strictly partitioned accounts, persistent chats, live `/inspector` SSE execution traces (saved as Markdown + JSON), and optional passcode-gated Cloudflare Quick Tunnels (`baxx ui remote`).
- **Adaptive Continuity & Gated Curiosity:** Episodic chat continuity, zero-LLM Compact Profile Summary & Lazy Cross-Chat Recall (`core/memory_profile.py`), opt-in `SKILL.md` recipes, Curiosity v2 (TTL, known-preference skip, friction triggers, per-topic mute), redacted feedback curation, eval gating, and optional QLoRA/`--lora` adapter loading.
- **Fail-Closed Security:** Default-deny permissions, AES-256-GCM SecretVault with trace redaction, SSRF/path-traversal guards, child-env secret stripping, and `local_only` privacy inheritance by default (including coding escalation).

---

## How It Works

[![Baxx v5.0.0 Full Ecosystem Architecture](docs/baxx_ecosystem.png)](docs/baxx_ecosystem.png)

*Click the diagram for full resolution (`2600×1740`).* **5-layer flow:** CLI/Web UI → Turn Handler & Tiered Routing (Tier 0 Safety Guard → Tier 1 deterministic handlers → Tier 2 MiniLM → Tier 3 GBNF) → centralized fail-closed `ToolGate` / `bwrap` / SecretVault chokepoint → 4 subsystems (Memory & Continuity, Knowledge & RAG, Web/APIs/Browser, Tools/MCP/Coding Agent) → Local `llama.cpp` inference, `FactsBundle` grounding guard, and live SSE traces. Verify the diagram's claims directly via [`check_file_size_ratchet.py`](scripts/check_file_size_ratchet.py) (`256` modules, `0` grandfathered), [`check_bare_except_ratchet.py`](scripts/check_bare_except_ratchet.py) (`0/0`), [`tests/test_recipes.py`](tests/test_recipes.py) (`1,100` recipes), and [`tests/test_eval_audit_regressions.py`](tests/test_eval_audit_regressions.py).

[![Architecture diagram of netamohithkrishna/baxx](https://gitdiagram.com/netamohithkrishna/baxx/diagram.png)](https://gitdiagram.com/netamohithkrishna/baxx?utm_source=readme&utm_medium=picture)

```mermaid
flowchart TD
    User["User Input"] --> NLU["Intent Router / Fast-Path"]

    NLU -->|Math / Time / Memory / Facts| Fast["Deterministic Tools\n(0 LLM calls)"]
    NLU -->|Simple MCP / SQL / Code Intel| MCP["Sandboxed MCP Tools"]
    NLU -->|Web / Browse| Research["Research & Playwright Browser"]
    NLU -->|Coding Task| Coding["Coding Agent\n(7B + Patch Hunks + Tests)"]
    NLU -->|General Chat / Complex Plan| LLM["Local llama.cpp (7B / 1.5B)"]

    Fast --> Gate["ToolGate (enforce, default-deny)"]
    MCP --> Gate
    Research --> Gate
    Coding --> Gate
    Gate --> Out["Reply + Saved Trace (/inspector)"]
    LLM --> Out
```

For internal microkernel details (capability registry, leases, FSM states, security invariants, and full module map), see **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## Environment Configuration

Copy `.env.example` to `.env` and adjust as needed:

| Variable | Default | Description |
|:---|:---|:---|
| `BAXX_TOOL_GATE` | `enforce` | Permission gate: `enforce`, `dry-run`, or `off` |
| `BAXX_MCP_SANDBOX` | `auto` | Linux `bwrap` sandbox for MCP tools: `auto`, `enforce`, or `off` |
| `BAXX_AGENT_SANDBOX` | `auto` | Linux `bwrap` sandbox for coding agent/tests: `auto`, `enforce`, or `off` |
| `BAXX_ACCELERATOR` | `auto` | Compute target: `auto`, `cuda`, or `cpu` |
| `BAXX_PRIVACY_LEVEL` | `local_only` | Global cloud policy: `local_only`, `no_training`, `any_free`, or `any` |
| `BAXX_CODING_PRIVACY_LEVEL` | _(inherits global)_ | Explicit opt-in override for coding cloud escalation (fails closed to `local_only`) |
| `BAXX_BROWSER_ENGINE` | `auto` | Playwright engine (`auto` prefers Firefox when installed, or `firefox`/`chromium`) |
| `BAXX_BROWSER_HEADLESS` | _(auto)_ | Unset = visible when display allows; `1` = headless; `0` = visible |
| `BAXX_LOW_RESOURCE` | `0` | `1` forces headless browser and 1.5B worker mode (e.g. while gaming) |
| `BAXX_SEARXNG_URL` | `http://127.0.0.1:8888/search` | Loopback local SearXNG endpoint |
| `BAXX_AGENT_WORKSPACE` | `agent-sandbox` | Default coding agent workspace |
| `BAXX_OBSIDIAN_VAULT` | `data/vault` | Obsidian Markdown notes directory |
| `BAXX_MEMORY_FILE` | `memory.json` | Override path to persistent memory file |
| `HF_HUB_OFFLINE` | `1` | Keep MiniLM embeddings offline |
| `GROQ_API_KEY` / `CEREBRAS_API_KEY` | _(blank)_ | Optional cloud API fallback keys (unused while `local_only`) |

---

## Essential Commands

Run `baxx --help` or `/help` inside the CLI for the full list. The ones you'll use most:

| Command | Purpose |
|:---|:---|
| `/status`, `/tools`, `/models` | Live runtime state, registered tools, local GGUF models |
| `/memory`, `/remember <text>`, `/forget <text>` | Manage persistent memory |
| `/obsidian [list\|read\|write\|daily\|search]` | Manage Markdown notes |
| `/rag [status\|index\|query]` | Manage chat-scoped local document search |
| `/research <query>` | Multi-source web research with citations |
| `/browser [status\|fetch\|agent\|watch]` | Isolated Playwright browser & Comet-Lite agent |
| `/mcp [list\|connect\|tools\|call\|remove]` | Manage MCP servers |
| `/agents <task> \| <test_cmd>` | Run the autonomous coding agent |
| `/vault [status\|init\|unlock\|lock\|list]` | AES-256-GCM SecretVault |
| `/api [list\|directory\|test\|call]` | Manage zero-key & keyed Web APIs |
| `/curiosity [on\|off\|status\|clear\|mute\|unmute]` | Control gated curiosity questions & muted topics |
| `/skill [list\|save\|delete]` | Save/manage opt-in `SKILL.md` workflow rules |
| `/ui [port\|remote\|stop]` | Start/stop Web Workbench & mobile tunnel |
| `/traces [list\|show\|clear]` | Inspect or clear saved execution traces |
| `/privacy [local_only\|no_training\|any_free\|any]` | View or set cloud privacy policy |
| `/account`, `/chats`, `/persona`, `/eval`, `/train` | Accounts, conversations, tone, eval gate, and LoRA pipeline |

---

## Testing & Verification

All suites run isolated against temporary state and are verified in GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):

```bash
./.venv/bin/pytest -rs -q                              # 309 unit, integration & isolation tests
./.venv/bin/python verify_all.py                       # 11-subsystem import smoke check
./.venv/bin/python scripts/doctor.py                   # <2s health, collision, trace & plugin audit
./.venv/bin/python scripts/check_bare_except_ratchet.py # 0/0 bare except Exception ratchet
./.venv/bin/python scripts/check_file_size_ratchet.py  # 256 files within ceiling (0 grandfathered, 600-line cap)
./.venv/bin/python -m core.training.benchmark_20 --offline # 26-task offline benchmark
./.venv/bin/python scripts/run_benchmark_100.py --mode all # 100-case routing & guard ablation
./.venv/bin/python scripts/smoke_live_behaviors.py     # Live 7B smoke check (GPU)
./.venv/bin/python scripts/test_extensive_v4_suite.py  # 202 prompt, scale & security checks
```

---

## About Baxx

**What it is:** Baxx is a private, local-first personal AI assistant built to run directly on your own computer—combining fast deterministic Python tools (`0` LLM calls), local GGUF inference via `llama.cpp`, sandboxed MCP tools, chat-scoped document search, web/browser research, and an autonomous coding loop under strict fail-closed security.

**How it was created:** Started on **July 13, 2026** (`51d7cf5`) as a portable local AI CLI (`v1.0-alpha`), Baxx grew iteratively over **370+ commits** into **v5.0.0** around a single design goal: keep everyday actions instant, private, inspectable, and safely gated even on consumer laptop hardware.

| Layer | Built With |
|:---|:---|
| **Core Runtime & CLI** | Python 3.10+ (CI on 3.12), dynamic capability dispatcher, `ToolGate`, `bwrap` |
| **Local Inference** | `llama.cpp` (`Qwen2.5-7B-Instruct` & `Qwen2.5-1.5B-Instruct` GGUF, CUDA/CPU hybrid) |
| **Documents & Notes** | SQLite FTS5 BM25 + `sentence-transformers` (`all-MiniLM-L6-v2`), `pypdf`, Obsidian Markdown |
| **Web & Browser** | `httpx`, `requests`, `ddgs`, `trafilatura`, local SearXNG, Playwright (Firefox / Chromium) |
| **Tools, Math & Coding** | `sympy`, JSON-RPC 2.0 MCP (stdio/HTTP), isolated tool `.venv` installer, Search/Replace patcher |
| **Security & Vault** | `cryptography` (AES-256-GCM SecretVault), SSRF/path guards, `0600` files, child-env stripping |
| **UI & Remote Access** | Zero-build HTML/CSS/JS Web Workbench, SSE `/inspector` traces, Cloudflare Quick Tunnel |

### Repository & Project Info
- **Creator / Maintainer:** Neta Mohith Krishna
- **GitHub Repository:** [https://github.com/NetaMohithKrishna/Baxx](https://github.com/NetaMohithKrishna/Baxx)
- **Clone URL:** `https://github.com/NetaMohithKrishna/Baxx.git`
- **Default Branch:** `master`
- **Current Version:** `5.0.0` (MIT License)
- **Docs:** [Architecture](docs/ARCHITECTURE.md) · [Changelog](CHANGELOG.md) · [CI Workflow](.github/workflows/ci.yml) · [License](LICENSE)

---

## License & Changelog

- **License:** MIT — see [LICENSE](LICENSE).
- **Release Notes:** See [CHANGELOG.md](CHANGELOG.md).
- **Internals:** See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
