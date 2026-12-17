# Baxx

[![CI](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/ci.yml/badge.svg)](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/ci.yml)

**Baxx is a local-first AI assistant and extensible microkernel runtime written in Python.** It combines sub-millisecond deterministic tool dispatching, conversational memory, local LLM inference via `llama.cpp`, web/browser research pipelines, and an active capability-gated subsystem architecture.

> **Version:** 4.0.0  
> **Latency Policy:** 0-or-1 LLM call policy (sub-millisecond deterministic fast-path).  
> **Security Model:** Fail-closed `ToolGate` (`enforce` default) + `permissions.json` (`default_policy: deny`) + child-env secret stripping.

---

## Architecture Overview

Baxx operates on a microkernel architecture where all tool invocations, composite plans, and package providers resolve dynamically through capabilities, stateful FSM evidence tracking, and runtime activation leases.

```mermaid
flowchart TD
    User["User Input"] --> NLU["BIR Canonicalizer / Router"]

    NLU -->|Single Intent| Dispatcher["CapabilityDispatcher"]
    NLU -->|Compound Intent| Dispatcher

    subgraph Microkernel["Baxx Microkernel Core"]
        direction TB
        Dispatcher --> CapReg["CapabilityRegistry\n(Maps capabilities to tool providers)"]
        CapReg --> ActMgr["ActivationManager\n(Manages active tool & package runtime leases)"]
        ActMgr --> ResMgr["ResourceManager\n(Resource dependency graph & claims)"]
        ActMgr --> ToolGate["ToolGate\n(Enforces activation state & permissions)"]
        ToolGate --> Exec["Tool Execution\n(Calculator, DateTime, Facts, Memory)"]
        Exec --> FSM["IntegrationManager\n(5-state FSM & live evidence telemetry)"]
    end

    NLU -->|Complex / Multi-Step| Planner["Task Planner (Qwen 1.5B/7B)\nJSON Schema Validation"]
    Planner -->|Validated Plan| Dispatcher

    NLU -->|Deep Research| Research["Research Pipeline\n(DDGS, Scraping, Multi-Source Synthesis)"]
    NLU -->|General / Coding| LLM["Local LLM Runtime\n(llama.cpp GPU/CPU Offload)"]

    Exec --> Response["Assistant Response"]
    LLM --> Response
    Research --> Response
```

---

## Key Features

* **Deterministic Fast-Path (0 LLM Calls, <3ms)**: Mathematical calculations, date/time queries, hardware facts, and memory writes/recalls execute deterministically without invoking the LLM.
* **Dynamic Capability Dispatch**: Replaced static if/else branching with [`CapabilityDispatcher`](core/dispatcher.py), resolving providers dynamically via [`CapabilityRegistry`](core/resources/capabilities.py).
* **Composite Intent Planning & Execution**: Automatically decomposes multi-action user queries (e.g., `"calculate 25 * 37 and remember that as my project budget"`) and pipes context across tools with zero LLM overhead for deterministic queries.
* **Schema-Validated Task Planner**: Leverages local Qwen models with strict JSON schema validation ([`core/planner/schema.json`](core/planner/schema.json)) to decompose multi-step tasks (`/plan [-x] <task>`).
* **Active Activation Subsystem & Tool Leases**: Tools and packages acquire runtime leases through [`ActivationManager`](core/activation/manager.py) and [`ResourceManager`](core/resources/manager.py).
* **Zero-Trust Security & Isolation**: `BAXX_TOOL_GATE=enforce` and `default_policy=deny` gate all tools, MCP servers, and coding agents; SSRF/path/secret filters protect files and memory; external MCP and test runner subprocesses receive a stripped environment with no API keys or `.env` secrets.
* **MCP & Safe Tool Store / GitHub Installer (`/mcp`, `/ui`, `--ui`)**: Browse curated tools, paste any public GitHub repository URL (`https://github.com/owner/repo`), or upload `.zip`/`.tar.gz` archives through the local `127.0.0.1` Web Workbench (`http://127.0.0.1:8765`). Supports isolated per-tool `.venv` provisioning, automatic sandboxed smoke tests, and Trust Tiers (`Offline & Read-Only`, `Needs Workspace Access`, `Needs Internet Access`).
* **Encrypted SecretVault, Web APIs & Comet-Lite AI Browser (`/vault`, `/api`, `/browser`)**: Per-account AES-256-GCM vault (`secrets.vault.enc`), pinned external APIs (`searxng` local meta-search, `serper`, `tavily`, `brave_search`, `exa`, `finnhub`, custom APIs), `trafilatura` HTML-to-Markdown extraction, Playwright Firefox/Chromium dual-engine warm profile with visible-by-default / auto-headless resource scaling, a local `1.5B`/`7B` DOM-ref interactive agent (`/browser agent`), ToolGate `allow_submit` approval gates, and same-engine CAPTCHA retry banner.
* **Adaptive Learning & Offline LoRA Pipeline (`/adaptive`, `/curiosity`, `/skill`, `/eval`, `/train`)**: Episodic `Context.md` session continuity, reusable `SKILL.md` recipes, gated curiosity prompts, redacted feedback dataset curation, offline eval regression gating, and QLoRA / `--lora` adapter loading.
* **Multi-Account Isolation, Persistent Chats & Live Debug Inspector (`/account`, `/chats`, `/inspector`)**: Strictly partitioned account directories (`AccountPaths`), compressed multi-chat sessions, and a dedicated `/inspector` browser tab streaming live NLU/API/search/browser/LLM traces while archiving Markdown + JSON trace documents.
* **Zero-Config Hardware-Matched Setup**: Detects system RAM and GPU VRAM to recommend and download a matching GGUF model and `llama-server` directly inside the Workbench UI (**Engine & Setup** tab).
* **5-State Integration FSM & Telemetry**: Every tool execution feeds live metrics (`total_uses`, `successful_uses`, `capability_usage`, `workflow_usage`) into [`IntegrationManager`](core/integration/manager.py).
* **Private & Secure**: Sensitive memory, permissions, integration, audit logs, and activation records are stored atomically with mode `0600` (owner-only) permissions.

---

## Repository Structure

```text
Baxx/
├── baxx.py                 # Core engine & CLI entrypoint
├── core/
│   ├── activation/         # Activation subsystem & runtime lease management
│   ├── agents/             # Autonomous coding feedback loop & test runners
│   ├── compute/            # Hardware acceleration & compute planner
│   ├── installer/          # Safe Git repo archive inspector, wrapper gen & isolated venvs
│   ├── integration/        # Integration FSM, Security guards, ToolGate & PermissionPolicy
│   ├── management/         # Package lifecycle records
│   ├── mcp/                # JSON-RPC 2.0 MCP client (stdio/HTTP) & gated manager
│   ├── nlu/                # Canonicalizer, Duckling & Spacy NLU layers
│   ├── planner/            # Task planner, schema & validator
│   ├── providers/          # Model provider registry & chain manager
│   ├── research/           # In-process hybrid research, SSRF-guarded fetcher & synthesizer
│   ├── resources/          # CapabilityRegistry, ResourceManager & adapters
│   ├── ui/                 # Local-only (127.0.0.1) CSRF-protected Web UI (/ui & /inspector)
│   ├── adaptive/           # Episodic Context.md continuity, SKILL.md, gated curiosity & dataset curation
│   ├── training/           # Offline eval regression gate & QLoRA / GGUF --lora pipeline
│   ├── apis.py             # SecretVault-pinned Web/Search/Finance/SearXNG API manager
│   ├── browser.py          # Dual-engine Playwright Firefox/Chromium profile, DOM refs & CAPTCHA UI
│   ├── browser_agent.py    # Tier-1 Comet-Lite local browser loop (1.5B/7B split & privacy guard)
│   ├── config.py           # Configuration settings
│   ├── context_providers.py# Safety guard, URL/Git context, auto-research escalation
│   ├── dispatcher.py       # Dynamic CapabilityDispatcher & composite router
│   ├── memory.py           # Persistent memory storage (with secret filtering)
│   ├── prompt_builder.py   # Prompt assembly & live context budgeting
│   ├── repl.py             # CLI REPL, TTY readline & startup chat selector
│   ├── router.py           # Intent router & rule engine
│   ├── runtime.py          # Local llama.cpp process manager & 1.5B/7B model switching
│   ├── turn_handler.py     # Turn lifecycle, tool/agent/browser dispatch & telemetry
│   └── trace_store.py      # Live SSE trace bus & per-account Markdown/JSON archive
├── tests/                  # Pytest unit, integration, security & isolation suites
├── data/                   # Runtime state directory (per-account isolated data)
│   ├── activation/         # Runtime activation records (0600)
│   ├── installed_tools/    # Verified Git repo tools & isolated .venv environments
│   ├── integrations/       # Capabilities & integration registry (0600)
│   ├── mcp/                # Persisted MCP server configs & tool caches
│   ├── audit.jsonl         # Append-only security & permission decision log
│   └── vault/              # Local Obsidian markdown vault
├── tools/                  # Deterministic tools (calculator, date_time, obsidian, rag)
├── models/                 # Local GGUF models
├── scripts/
│   ├── baxx-run            # Environment launcher script
│   ├── verify_tools.py     # End-to-end tool verification suite
│   ├── audit_all.py        # System health & compilation audit
│   └── audit_full.py       # Deep audit (security, SQLite, route matrix, drift)
└── memory.json             # Persistent long-term memory (0600)
```

---

## Installation & Quickstart

### 1. One-Step Setup
Clone the repository and run the automated setup script:
```bash
git clone https://github.com/NetaMohithKrishna/Baxx.git
cd Baxx
./setup.sh
```
The setup script will:
- Check Python 3.10+ and hardware (CUDA GPU vs CPU fallback).
- Create `.venv` and install core runtime dependencies (`requirements.txt`).
- Initialize local directories (`data/vault`, `data/rag`, `models/`, `workspace/aider/`).
- Set secure `0600` permissions on `.env` and `permissions.json`.
- Bootstrap the 6 basic built-in tools (`calculator`, `date_time`, `memory`, `facts`, `obsidian`, `rag`).
- Detect `llama-server` and report system readiness.

### 2. Launching Baxx

```bash
# Isolated Linux sandbox (hides host $HOME; read-only OS & models/)
./scripts/baxx-sandbox          # CLI
./scripts/baxx-sandbox --ui     # Web UI on http://127.0.0.1:8765

# Standard launcher
./scripts/baxx-run

# Or directly with Python
source .venv/bin/activate
python baxx.py                  # Interactive CLI
python baxx.py --ui             # 5-tab Unified Web Workbench (http://127.0.0.1:8765)
python baxx.py --quiet          # CLI without per-turn telemetry output
```

### 3. Isolated Deployment on Any New Device (Linux / macOS / Windows)

- **Docker Container Isolation (Recommended across all OSes):**
  Runs Baxx as a non-root user (`uid=1000`) with a read-only root filesystem, `--cap-drop=ALL`, `no-new-privileges`, loopback-only UI (`127.0.0.1:8765`), and **no host `$HOME` mount** (only `./data`, `./agent-sandbox`, `./permissions.json`, and read-only `./models` are visible):
  ```bash
  docker compose run --rm baxx        # Isolated CLI
  docker compose up -d baxx-ui        # Isolated Web UI (http://127.0.0.1:8765)
  ```
- **Dedicated Locked Linux System User (`/opt/baxx`):**
  ```bash
  sudo ./setup.sh --isolated
  sudo -u baxx-svc /opt/baxx/scripts/baxx-run
  ```
- **Windows 10/11:**
  - Best isolation: run `docker compose up -d baxx-ui` via Docker Desktop (WSL2 backend) so `C:\Users\<name>\` is never exposed.
  - Native setup/launcher: run `.\scripts\setup.ps1`, then `.\scripts\baxx-win.bat` (or `.\scripts\baxx-win.bat --ui`).

### 4. Local LLM Engine (for chat & reasoning)

Baxx's calculator, memory, date/time, facts, Obsidian notes, and RAG all work **without any model**. For local chat and coding assistance:

- **Recommended (Zero-Config inside Web UI):** Launch `python baxx.py --ui`, open the **Engine & Setup** tab, and let Baxx detect your GPU/RAM to download `llama-server` and a matching GGUF model automatically.
- **Manual Alternative (Optional):** Clone and build [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp), then place a GGUF model (such as `Qwen2.5-3B-Instruct` or `Qwen2.5-7B-Instruct`) inside `models/`. Baxx starts and stops `llama-server` on demand.

### Environment Configuration

Copy `.env.example` to `.env` and edit as needed:

```bash
cp .env.example .env
```

| Variable | Default | Description |
|:---|:---|:---|
| `BAXX_TOOL_GATE` | `enforce` | Permission gate: `enforce` (default), `dry-run`, or `off` |
| `BAXX_MCP_SANDBOX` | `auto` | Per-tool Linux `bwrap` OS sandbox: `auto` (default), `enforce`, or `off` |
| `BAXX_AGENT_SANDBOX` | `auto` | Coding agent & test runner Linux `bwrap` sandbox: `auto` (default), `enforce`, or `off` |
| `BAXX_MEMORY_FILE` | `memory.json` | Override path to persistent memory file (used in read-only containers) |
| `BAXX_ACCELERATOR` | `auto` | Compute: `auto` / `cuda` / `cpu` |
| `BAXX_BROWSER_ENGINE` | `auto` | Playwright engine (`auto` prefers Firefox when cached, or `firefox` / `chromium`) |
| `BAXX_BROWSER_HEADLESS` | _(auto)_ | Unset = visible when display & resources allow; `1` = headless; `0` = visible |
| `BAXX_BROWSER_WORKER_1_5B` | `1` | Swap to `Qwen2.5-1.5B` automatically on multi-step (`3+`) Comet-Lite browser tasks |
| `BAXX_LOW_RESOURCE` | `0` | Force headless browser & avoid reloading `7B` (e.g. while gaming) |
| `BAXX_PRIVACY_LEVEL` | `local_only` | Cloud policy: `local_only`, `no_training`, `any_free`, or `any` |
| `BAXX_CLOUD_POST_SCRAPE` | `0` | `1` allows clean redacted public facts post-scrape if `BAXX_PRIVACY_LEVEL != local_only` |
| `BAXX_SEARXNG_URL` | `http://127.0.0.1:8888/search` | Loopback local SearXNG meta-search endpoint |
| `BAXX_OBSIDIAN_VAULT` | `data/vault` | Path to Obsidian notes directory |
| `BAXX_AGENT_WORKSPACE` | `agent-sandbox` | Sandbox for autonomous coding agent |
| `HF_HUB_OFFLINE` | `1` | Keep embeddings offline (no HuggingFace network calls) |
| `GROQ_API_KEY` | _(blank)_ | Optional cloud API fallback (Groq) |
| `CEREBRAS_API_KEY` | _(blank)_ | Optional cloud API fallback (Cerebras) |

---

## CLI Slash Commands

Baxx provides built-in commands to control the assistant and inspect the microkernel:

### Assistant Commands
* `/help` — Display help information and available commands.
* `/status` — View assistant status and compute telemetry.
* `/memory` — Inspect saved conversation context and long-term memory.
* `/remember <text>` — Explicitly record a memory.
* `/forget <text>` — Remove a specific record from long-term memory.
* `/clear-short` — Reset short-term conversation context.
* `/clear-memory` — Clear all persistent long-term memories.
* `/exit` — Shut down Baxx safely.

### Subsystem & Microkernel Commands
* `/tools` — Inspect registered capabilities, provider tools, resources, and ToolGate status.
* `/subsystems` — Check status across all microkernel subsystems.
* `/activation` — Inspect active tool runtime leases and registered capabilities.
* `/activate <tool>` — Activate a tool provider runtime lease.
* `/deactivate <tool>` — Deactivate a tool provider runtime lease.
* `/resources` — View the resource registry, states, and dependencies.
* `/plan <task>` — Generate a schema-validated task decomposition plan.
* `/plan -x <task>` — Generate a plan and execute each step across integrated capabilities.
* `/nlu <text>` — Inspect the NLU parse, canonical intent, and extracted entities.
* `/research <query>` — Execute a deep research query across web and factual sources.
* `/agents <task> | <test_cmd>` — Run the autonomous coding feedback loop.
* `/obsidian [list|read|write|daily|search]` — Manage personal Obsidian markdown vault notes and daily journals.
* `/rag [status|index|query]` — Local SQLite vector database & document RAG search scoped per account.
* `/account [list|use|create|rename|delete]` — Manage strictly isolated user accounts.
* `/vault [status|init|unlock|lock|list|add-api|add-login|delete|sync-obsidian]` — Manage AES-256-GCM credentials and redacted Obsidian index.
* `/api [list|add|enable|disable|test|call]` — Manage free and vault-keyed external Web/Search/Finance APIs.
* `/browser [status|open|login|sync|fetch|surf|agent|watch|vault-login|clear]` — Isolated Playwright Firefox/Chromium browser profile (`agent` runs Comet-Lite local DOM-ref loop; `watch` sets `auto`/`visible`/`headless`).
* `/curiosity [on|off|status|clear]` — Manage Baxx's gated curiosity question queue.
* `/skill [list|save|delete]` — Manage learned `SKILL.md` workflow recipes.
* `/adaptive`, `/eval [--live]`, `/train [status|collect|run|adapters|activate|rollback]` — Adaptive continuity, offline eval regression gate, and local LoRA pipeline.
* `/privacy [local_only|no_training|any_free|any]`, `/persona`, `/chats`, `/report`, `/pack` — Privacy control, persona preferences, multi-chat sessions, debug reports, and AST context packing.
* `/mcp [list|add|add-http|import|connect|approve|deny|tools|call|remove]` — Manage and authorize external MCP servers.
* `/ui [port|keep|remote|stop]` — Launch/stop the local `127.0.0.1` Web Workbench (`/` chat + `/inspector` live execution trace tab).

---

## Subsystems & Verification

All automated suites run isolated against temporary state (`tests/conftest.py`) and are verified via GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):

| Area | Modules | Automated Coverage |
|:---|:---|:---|
| **Deterministic Dispatch & NLU** | [`core/dispatcher.py`](core/dispatcher.py), [`core/router.py`](core/router.py), [`core/nlu/`](core/nlu/) | `pytest`, `scripts/test_extensive_v4_suite.py` |
| **Security, Sandboxing & Vault** | [`core/integration/tool_gate.py`](core/integration/tool_gate.py), [`core/integration/security.py`](core/integration/security.py), [`core/vault.py`](core/vault.py) | `tests/integration/test_security.py`, `tests/test_vault_apis_browser.py` |
| **Multi-Account, Chats & Traces** | [`core/accounts.py`](core/accounts.py), [`core/chats.py`](core/chats.py), [`core/trace_store.py`](core/trace_store.py) | `tests/test_accounts_isolation.py`, `tests/test_chats.py`, `tests/test_workbench_features.py` |
| **Web Research & AI Browser** | [`core/research/`](core/research/), [`core/apis.py`](core/apis.py), [`core/browser.py`](core/browser.py) | `tests/test_vault_apis_browser.py`, `tests/test_workbench_features.py` |
| **MCP & Git Repo Installer** | [`core/mcp/`](core/mcp/), [`core/installer/`](core/installer/) | `tests/mcp/test_mcp.py`, `tests/installer/test_repo_installer.py` |
| **Coding Agent & Task Planner** | [`core/agents/`](core/agents/), [`core/planner/`](core/planner/) | `tests/test_parallel_coding_workers.py`, `tests/planner/test_planner.py` |

---

## Test & Audit Suites

Run all automated test and validation suites using your virtual environment (`.venv` created by `./setup.sh`):

```bash
# 1. Core Unit & Integration Test Suite (isolated in tmp_path)
./.venv/bin/pytest -rs -q

# 2. Extensive Prompt, Scale & Security Suite (202 checks)
./.venv/bin/python scripts/test_extensive_v4_suite.py

# 3. Subsystem & Import Smoke Check
./.venv/bin/python verify_all.py

# 4. System Compilation, Imports & Route Matrix Audit
./.venv/bin/python scripts/audit_all.py

# 5. Deep Security, SQLite, Latency Drift & Permissions Audit
./.venv/bin/python scripts/audit_full.py --fast
```

---

## License & Changelog

- **License:** MIT License — see [LICENSE](LICENSE).
- **Release Notes:** See [CHANGELOG.md](CHANGELOG.md).
