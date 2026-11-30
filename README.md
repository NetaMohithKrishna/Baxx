# Baxx

**Baxx is a local-first AI assistant and extensible microkernel operating system written in Python.** It combines sub-millisecond deterministic tool dispatching, conversational memory, local LLM inference via `llama.cpp`, research pipelines, and an active capability-gated subsystem architecture.

> **Version:** 3.1.0  
> **Latency Policy:** 0-or-1 LLM call policy (sub-millisecond deterministic fast-path).  
> **Security Model:** Dual-mode ToolGate policy enforcement (`dry-run` vs `enforce`).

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
* **Dual-Mode Security ToolGate**: Gating mode (`BAXX_TOOL_GATE=enforce` or `dry-run`) validates activation state and permissions before any tool executes.
* **5-State Integration FSM & Telemetry**: Every tool execution feeds live metrics (`total_uses`, `successful_uses`, `capability_usage`, `workflow_usage`) into [`IntegrationManager`](file:///home/mohith/Project/Baxx/core/integration/manager.py).
* **Private & Secure**: Sensitive memory, integration, and activation records are stored atomically with mode `0600` (owner-only) permissions.

---

## Repository Structure

```text
Baxx/
├── baxx.py                 # Core engine & CLI entrypoint
├── core/
│   ├── activation/         # Activation subsystem & runtime lease management
│   ├── agents/             # Autonomous coding feedback loop & test runners
│   ├── compute/            # Hardware acceleration & compute planner
│   ├── integration/        # 5-state Integration FSM, registry & ToolGate
│   ├── management/         # Package lifecycle & proposal manager
│   ├── nlu/                # Canonicalizer, Duckling & Spacy NLU layers
│   ├── planner/            # Task planner, schema & validator
│   ├── providers/          # Model provider registry & chain manager
│   ├── research/           # Hybrid research, web scrapers & synthesizers
│   ├── resources/          # CapabilityRegistry, ResourceManager & adapters
│   ├── config.py           # Configuration settings
│   ├── dispatcher.py       # Dynamic CapabilityDispatcher & composite router
│   ├── memory.py           # Persistent memory storage
│   ├── router.py           # Intent router & rule engine
│   └── runtime.py          # Local llama.cpp process manager
├── data/
│   ├── activation/         # Runtime activation records (0600)
│   ├── integrations/       # Capabilities & integration registry (0600)
│   └── research/           # Search caches & research DB
├── tools/                  # Deterministic tools (calculator, date_time, facts)
├── models/                 # Local GGUF models
├── scripts/
│   ├── baxx-run            # Environment launcher script
│   ├── verify_tools.py     # End-to-end tool verification suite
│   ├── audit_all.py        # System health & compilation audit
│   └── audit_full.py       # Deep audit (security, SQLite, route matrix, drift)
└── memory.json             # Persistent long-term memory (0600)
```

---

## Installation & Requirements

* **Python:** 3.10+ (tested on Python 3.12)
* **Inference Backend:** `llama-server` (compiled with CUDA or CPU support)
* **Local Models (in `models/`):**
  * `baxx-qwen2.5-7b.gguf` (primary chat, coding, and synthesis)
  * `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` (planner & lightweight tasks)

### Launching Baxx

```bash
# Using the launcher script
./scripts/baxx-run

# Or directly with Python virtual environment
./.venv-trial/bin/python baxx.py
```

### Environment Configuration

| Variable | Values | Description |
|:---|:---|:---|
| `BAXX_TOOL_GATE` | `dry-run` (default) \| `enforce` \| `off` | Enforces activation and permission gates on all tool invocations |
| `BAXX_ACCELERATOR` | `auto` (default) \| `cuda` \| `cpu` | Hardware accelerator preference for inference |
| `BAXX_PLANNER_URL` | URL string | Custom endpoint for the Task Planner |
| `BAXX_AGENT_WORKSPACE` | Path | Directory for autonomous coding agent tasks |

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
* `/rag [status|index|query]` — Local SQLite vector database & document RAG search.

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
# 1. Full Unit & Integration Test Suite (40 tests)
./.venv-trial/bin/pytest

# 2. End-to-End Tool Verification
./.venv-trial/bin/python scripts/verify_tools.py

# 3. System Compilation, Imports & Route Matrix Audit
./.venv-trial/bin/python scripts/audit_all.py

# 4. Deep Security, SQLite, Latency Drift & Permissions Audit
./.venv-trial/bin/python scripts/audit_full.py --fast
```
