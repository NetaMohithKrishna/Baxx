# Baxx

**Baxx is a local-first AI assistant and extensible microkernel operating system written in Python.** It combines sub-millisecond deterministic tool dispatching, conversational memory, local LLM inference via `llama.cpp`, research pipelines, and an active capability-gated subsystem architecture.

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
* **Dynamic Capability Dispatch**: Replaced static if/else branching with [`CapabilityDispatcher`](file:///home/mohith/Project/Baxx/core/dispatcher.py), resolving providers dynamically via [`CapabilityRegistry`](file:///home/mohith/Project/Baxx/core/resources/capabilities.py).
* **Composite Intent Planning & Execution**: Automatically decomposes multi-action user queries (e.g., `"calculate 25 * 37 and remember that as my project budget"`) and pipes context across tools with zero LLM overhead for deterministic queries.
* **Schema-Validated Task Planner**: Leverages local Qwen models with strict JSON schema validation ([`core/planner/schema.json`](file:///home/mohith/Project/Baxx/core/planner/schema.json)) to decompose multi-step tasks (`/plan [-x] <task>`).
* **Active Activation Subsystem & Tool Leases**: Tools and packages acquire runtime leases through [`ActivationManager`](file:///home/mohith/Project/Baxx/core/activation/manager.py) and [`ResourceManager`](file:///home/mohith/Project/Baxx/core/resources/manager.py).
* **Zero-Trust Security & Isolation**: `BAXX_TOOL_GATE=enforce` and `default_policy=deny` gate all tools, MCP servers, and coding agents; SSRF/path/secret filters protect files and memory; external MCP and test runner subprocesses receive a stripped environment with no API keys or `.env` secrets.
* **MCP & Safe Tool Store / GitHub Installer (`/mcp`, `/ui`, `--ui`)**: Browse a curated directory of ready-to-install open-source tools, paste any public GitHub repository URL (`https://github.com/owner/repo`), or upload `.zip`/`.tar.gz` archives through the local `127.0.0.1` Web Workbench (`http://127.0.0.1:8765`). Supports Python top-level functions, class methods, and CLI `console_scripts`, isolated per-tool `.venv` provisioning, automatic sandboxed smoke tests, and plain-English Trust Tiers (`Offline & Read-Only`, `Needs Workspace Access`, `Needs Internet Access`) backed by strict `deny`-by-default locking.
* **AI Profiles & Scoped RAG (`/profile`)**: Switch personas (`Research Assistant`, `Study Tutor`, `Data Analyst`, `Code Helper`) or describe a new AI in one sentence—each profile bundles a role prompt, scoped tools, and its own isolated RAG document namespace.
* **Zero-Config Hardware-Matched Setup**: Detects system RAM and GPU VRAM to recommend and download a matching GGUF model and `llama-server` directly inside the Workbench UI.
* **5-State Integration FSM & Telemetry**: Every tool execution feeds live metrics (`total_uses`, `successful_uses`, `capability_usage`, `workflow_usage`) into [`IntegrationManager`](file:///home/mohith/Project/Baxx/core/integration/manager.py).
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
│   ├── ui/                 # Local-only (127.0.0.1) CSRF-protected Web UI (/ui)
│   ├── config.py           # Configuration settings
│   ├── dispatcher.py       # Dynamic CapabilityDispatcher & composite router
│   ├── memory.py           # Persistent memory storage (with secret filtering)
│   ├── router.py           # Intent router & rule engine
│   └── runtime.py          # Local llama.cpp process manager
├── data/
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

Baxx's calculator, memory, date/time, facts, Obsidian notes, and RAG all work **without any model**. For general conversation and coding assistance you need:

1. **Build `llama.cpp`** (one time):
   ```bash
   git clone https://github.com/ggml-org/llama.cpp.git
   cmake -B llama.cpp/build llama.cpp && cmake --build llama.cpp/build -j
   ```
2. **Download a GGUF model** into `models/`:
   ```bash
   # 8 GB RAM (recommended entry point)
   huggingface-cli download Qwen/Qwen2.5-3B-Instruct-GGUF qwen2.5-3b-instruct-q4_k_m.gguf --local-dir models

   # 16 GB RAM (better quality)
   huggingface-cli download Qwen/Qwen2.5-7B-Instruct-GGUF qwen2.5-7b-instruct-q4_k_m.gguf --local-dir models
   ```
3. Baxx auto-starts and auto-stops `llama-server` on demand — no manual management needed.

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
* `/rag [status|index|query]` — Local SQLite vector database & document RAG search (automatically scoped when an AI Profile namespace is active).
* `/profile [list|use <id>|create <goal>|delete <id>]` — List, switch, or build persona AI Profiles with scoped tools and documents.
* `/mcp [list|add|add-http|import|connect|approve|deny|tools|call|remove]` — Manage and authorize external MCP servers.
* `/ui [port|keep|stop]` — Launch/stop the local `127.0.0.1` Web Workbench (`python baxx.py --ui` launches standalone without CLI prompts).

---

## Subsystem Status & Verification

| Subsystem | Components | Verification Status |
|:---|:---|:---|
| **Deterministic Dispatch** | `CapabilityDispatcher`, `Calculator`, `DateTime`, `Facts` | **PASSED (50/50)** in `verify_tools.py` |
| **Obsidian Vault** | `tools/obsidian.py`, markdown vault notes & daily log | **PASSED** (atomic 0600 writes & path isolation) |
| **Local Vector RAG** | `tools/rag.py`, SQLite database, MiniLM embeddings | **PASSED** (vector cosine similarity & auto-chunking) |
| **Memory System** | `core/memory.py`, semantic embeddings, short/long tiers | **PASSED** (tested with persistence & retrieval) |
| **Integration FSM** | `IntegrationRegistry`, `IntegrationManager`, `ToolGate` | **ACTIVE** (live usage & telemetry tracked) |
| **Activation Engine** | `ActivationManager`, `ResourceManager` | **ACTIVE** (`activation:ok\|permission:ok`, `/activation`) |
| **Task Planner** | `Planner`, `PlannerValidator`, `schema.json` | **ACTIVE** (tested with composite execution & `/plan -x`) |
| **Research Pipeline** | `PageFetcher`, `ContentExtractor`, DDGS, Wikipedia fallback | **PASSED** (fallback & extraction verified) |
| **Local LLM Runtime** | `llama.cpp`, `LLMRuntime`, CUDA offloading | **PASSED** (healthy startup, generation, shutdown) |

---

## Test & Audit Suites

Run all automated test and validation suites using the virtual environment:

```bash
# 1. Core Unit & Integration Test Suite
./.venv-trial/bin/pytest core

# 2. 110-Scenario End-to-End Suite
./.venv-trial/bin/python scripts/test_all_scenarios.py

# 3. Subsystem & Import Smoke Check (11 checks)
./.venv-trial/bin/python verify_all.py

# 4. System Compilation, Imports & Route Matrix Audit
./.venv-trial/bin/python scripts/audit_all.py

# 5. Deep Security, SQLite, Latency Drift & Permissions Audit
./.venv-trial/bin/python scripts/audit_full.py --fast
```

---

## License & Changelog

- **License:** MIT License — see [LICENSE](LICENSE).
- **Release Notes:** See [CHANGELOG.md](CHANGELOG.md).
