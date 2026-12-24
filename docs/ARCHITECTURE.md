# Baxx v4.0.0 Architecture

## 1. System Goal

Baxx is a local-first personal assistant and modular microkernel designed around:

- Minimal latency (<3ms deterministic response time)
- 0 or 1 LLM call per request policy
- Local model inference via `llama.cpp` (GPU-offloaded)
- Dynamic capability-based tool dispatching
- Active runtime activation leases & policy enforcement
- Stateful 5-state integration lifecycle with live telemetry
- Schema-validated composite task planning
- Local persistent memory with owner-only (0600) security

---

## 2. High-Level Architecture

```text
                         USER
                           |
                           v
                    +-------------+
                    |  Normalizer |
                    +-------------+
                           |
                           v
                    +-------------+
                    |     BIR     |
                    | Canonical   |
                    |  Request    |
                    +-------------+
                           |
                           v
                    +-------------+
                    | Intent      |
                    | Engine      |
                    +-------------+
                      /         \
                     /           \
                    v             v
          Single/Compound      Ambiguous /
          Deterministic        Open-Ended
             request             request
                |                   |
                v                   v
     +--------------------+   +--------------+
     | Capability         |   | Semantic     |
     | Dispatcher         |   | Router       |
     +--------------------+   +--------------+
        |        |                  |
        |        v                  v
        |  +---------------+  +------------+
        |  | ToolGate      |  | Reranker   |
        |  | (Activation & |  +------------+
        |  |  Permission)  |        |
        |  +---------------+        v
        |        |              1 LLM call
        |        v                  |
        |  +---------------+        v
        |  | Integration   |  +-------------+
        |  | FSM & Tools   |  | llama.cpp   |
        |  | (Calc/Time/   |  | Qwen2.5 7B  |
        |  |  Memory/Facts)|  +-------------+
        |  +---------------+        |
        |        |                  |
        +--------+---------+--------+
                           |
                           v
                        RESPONSE
```

---

## 3. Microkernel Subsystems

Baxx operates on a modular microkernel design where all tools and package providers resolve dynamically through five core subsystems:

```mermaid
flowchart TD
    UserReq["User Input"] --> BIR["BIR Canonicalizer"]
    BIR --> Dispatcher["CapabilityDispatcher"]

    subgraph Microkernel["Baxx Microkernel Core"]
        direction TB
        Dispatcher --> CapReg["CapabilityRegistry\n(Maps canonical capabilities to providers)"]
        CapReg --> ActMgr["ActivationManager\n(Manages active tool & package runtime leases)"]
        ActMgr --> ResMgr["ResourceManager\n(Resource dependency graph & claims)"]
        ActMgr --> ToolGate["ToolGate\n(Enforces activation state & permissions)"]
        ToolGate --> Exec["Tool Execution\n(Calculator, DateTime, Facts, Memory)"]
        Exec --> FSM["IntegrationManager\n(5-state FSM & live evidence telemetry)"]
    end

    Dispatcher -->|Complex / Multi-Step| Planner["Task Planner (Qwen 1.5B/7B)\nJSON Schema Validation"]
    Planner -->|Validated Plan| Dispatcher

    Exec --> Output["Assistant Response"]
```

1. **`CapabilityRegistry` (`core/resources/capabilities.py`)**: Maps canonical capabilities (e.g. `calculation`, `date_time`, `factual_question`, `memory_write`, `coding`) to concrete tool providers and resources.
2. **`ActivationManager` (`core/activation/manager.py`)**: Manages the runtime lifecycle of tools and packages (`INACTIVE` $\rightarrow$ `ACTIVATING` $\rightarrow$ `ACTIVE` $\rightarrow$ `DEACTIVATING`). Ensures resources are acquired and validated before execution.
3. **`ResourceManager` (`core/resources/manager.py`)**: Manages the resource dependency graph, hardware adapters (`LlamaRouterAdapter`, `ProcessAdapter`), and resource consumer ownership (`claim`/`release`).
4. **`ToolGate` (`core/integration/tool_gate.py`) & `PermissionPolicy` (`core/integration/security.py`)**: Fail-closed policy enforcement (`BAXX_TOOL_GATE=enforce`, `default_policy=deny` in `permissions.json`). Evaluates activation, integration, `allow`/`ask`/`deny` policies, SSRF/path/argument validation, stripped subprocess environments (`build_safe_child_env`), and logs decisions to `data/audit.jsonl`.
5. **`IntegrationManager` (`core/integration/manager.py`)**: Finite State Machine (`DISCOVERED` $\rightarrow$ `AWAITING_APPROVAL` $\rightarrow$ `APPROVED` $\rightarrow$ `INTEGRATED` / `DISABLED`) with persistent, thread-safe telemetry (`total_uses`, `successful_uses`, `capability_usage`, `workflow_usage`).
6. **`MCPManager` (`core/mcp/`), `RepoInstaller` (`core/installer/`), & Local Web UI (`core/ui/`)**: JSON-RPC 2.0 `stdio`/HTTP MCP integration plus safe static archive inspection, isolated tool installation, and a CSRF-protected `127.0.0.1` management UI (`/ui` + live SSE `/inspector` trace viewer). Offline `npx` MCP packs (e.g. `mcp_filesystem_npx`) pin exact semver versions, run with `--offline` and `allow_network=False` (`bwrap --unshare-net`), and surface an explicit cache-miss preflight hint via `check_npx_offline_cache()` if the local npm cache is empty (`npm --cache <dir> exec -- <pkg> --help`; prefer built-in offline `code_intel`).
7. **`SecretVault`, `WebAPIManager`, & Comet-Lite Browser (`core/vault.py`, `core/apis.py`, `core/browser.py`, `core/browser_agent.py`)**: Per-account AES-256-GCM credential vault, SearXNG/keyed Web APIs, `trafilatura` HTML-to-Markdown extraction, Playwright Firefox/Chromium warm reuse, visible-default / auto-headless resource scaling, and a local `1.5B`/`7B` DOM-ref browser loop with `browser_submit` ToolGate confirmation and post-scrape privacy boundaries.
8. **Adaptive Learning & Training (`core/adaptive/`, `core/training/`)**: Episodic `Context.md` continuity, `SKILL.md` workflows, gated curiosity, redacted training pair curation, offline eval regression gating, and `--lora` GGUF loading.

---

## 4. BIR (Baxx Intermediate Representation)

Every input is converted into a canonical request containing:

- Raw text
- Normalized text
- Route
- Intent
- Operation
- Entities
- Optional extracted data
- Confidence
- Classification sources

Example:
```text
Input:
25 times 37

BIR:
route      = calculator
intent     = calculation
operation  = calculate
expression = 25 * 37
```

This strictly decouples language understanding from execution.

---

## 5. Intent Routing & Composite Planning

Baxx combines deterministic rule-matching, local embeddings, and schema-driven planning:

### Layer 1: Hard Rules (<1ms)
High-confidence deterministic regex patterns handle:
- Greetings, thanks, and general chat
- Calculations and arithmetic
- Current date and time
- Explicit memory operations (`remember`, `recall`, `forget`)
- Hardware and tech facts

### Layer 2: Composite Intent Decomposition (<3ms)
When a user provides a compound query with multiple actions (e.g., `"calculate 25 * 37 and remember that as my project cost"`), [`CapabilityDispatcher`](../core/dispatcher.py) automatically decomposes the clauses, passes context across stages, and executes both capabilities through `ToolGate` with 0 LLM calls.

### Layer 3: Schema-Driven Task Planner (`core/planner/`)
For complex, multi-step requests or explicit `/plan [-x]` commands, Baxx invokes the local Qwen Task Planner with JSON Schema enforcement ([`core/planner/schema.json`](../core/planner/schema.json)), ensuring all requested capabilities are validated against `CapabilityRegistry`.

### Layer 4: Semantic Router & Reranker
Ambiguous queries use local sentence embeddings (`sentence-transformers/all-MiniLM-L6-v2`) with steady-state reranking latency of 13–17 ms.

---

## 6. Memory System

Baxx uses a tiered local persistent memory system:

- **Conversation Memory**: Short-term and turn context.
- **Long-Term Memory**: Categorized persistent records stored in `memory.json`.
- **Security**: Atomically written with `0600` permissions.
- **Latency**: Fully deterministic local operations requiring 0 LLM calls.

---

## 7. LLM Runtime & Call Policy

Baxx uses `llama.cpp` (`llama-server`) with local GGUF models:

- **Primary Model:** `baxx-qwen2.5-7b.gguf` (Q4_K_M)
- **Worker / Browser Action Model:** `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` (fits inside 4 GB VRAM; automatically swapped for parallel coding workers and 3+ step Comet-Lite browser loops, and retained under `BAXX_ACCELERATOR=cpu` / `BAXX_LOW_RESOURCE=1`).
- **GPU Acceleration:** Auto-detected CUDA / CPU (`core/compute/`).
- **Latency & Privacy Policy:**
  - Simple / Deterministic requests $\rightarrow$ **0 LLM calls** (<3ms).
  - Natural language generation / Research $\rightarrow$ **1 LLM call**.
  - Raw browser DOM, cookies, and refs stay **100% local** (`llm.chain` stripped during browser planning); only non-authenticated, secret-free sanitized facts may optionally route onward if `BAXX_CLOUD_POST_SCRAPE=1` and `BAXX_PRIVACY_LEVEL != local_only`.
- **Lazy Runtime Management:** `llama-server` is started on demand and stopped cleanly, releasing GPU VRAM when idle.

---

## 8. CLI Command Surface

| Command | Subsystem | Description |
|:---|:---|:---|
| `/help` | Core | Show available commands |
| `/status` | Core | Display assistant and compute status |
| `/tools` | Capabilities | Inspect registered capabilities, provider tools, resources, and ToolGate status |
| `/memory` | Memory | Inspect stored conversation and persistent records |
| `/remember <text>` | Memory | Store a new record in persistent memory |
| `/forget <text>` | Memory | Remove a record from persistent memory |
| `/clear-short` | Memory | Clear short-term conversation context |
| `/clear-memory` | Memory | Clear all persistent memory |
| `/subsystems` | Microkernel | Report health of all 9 core subsystems |
| `/activation` | Activation | View active tool runtime leases and capabilities |
| `/activate <tool>` | Activation | Activate a tool provider runtime lease |
| `/deactivate <tool>` | Activation | Deactivate a tool provider runtime lease |
| `/resources` | Resources | View resource registry, states, and dependencies |
| `/plan [-x] <task>` | Planner | Generate schema plan; `-x` executes across capabilities |
| `/nlu <text>` | NLU | Inspect canonical BIR parse and extracted entities |
| `/research <query>`| Research | Execute deep research query with neural synthesis |
| `/agents <task> \| <cmd>` | Agents | Run autonomous coding feedback loop in workspace |
| `/obsidian [cmd]` | Notes | Personal Obsidian markdown vault manager (symlink & path-confined) |
| `/rag [cmd]` | Knowledge | Local SQLite hybrid vector + FTS5 document search |
| `/account [cmd]` | Accounts | Strictly partitioned per-account runtime isolation |
| `/chats [cmd]` | Chats | Multi-chat sessions, takeaways & archival |
| `/vault [cmd]` | Vault | AES-256-GCM credential, API key & encrypted cookie store |
| `/api [cmd]` | Web APIs | 26 active free zero-key APIs + 78+ indexed on-demand Free API Directory (`ai_llms`, `communication`, `sync-catalog`) + SearXNG/keyed APIs |
| `/browser [cmd]` | Browser | Playwright Firefox/Chromium profile, `agent` (Comet-Lite), `watch` visibility & CAPTCHA handoff |
| `/adaptive`, `/curiosity`, `/skill` | Adaptive | Continuity context, gated curiosity questions & `SKILL.md` workflows |
| `/eval`, `/train` | Training | Offline eval regression gate & QLoRA / `--lora` pipeline |
| `/mcp [cmd]` | MCP | Manage and authorize external MCP servers (`ask` / `allow` / `deny`) |
| `/ui [port\|remote\|stop]` | Web UI | Local Web Workbench (`/ui`) + Live Execution Trace Inspector (`/inspector`) |
| `/privacy`, `/persona`, `/report` | Settings | Privacy fallback level, persona styling & trace debug reports |
| `/exit` | Core | Safely stop runtimes and exit |

---

## 9. Validation & Test Suites

- **Unit & Integration Suite (`pytest`):** Runs `tests/` with temporary-directory state isolation (`tests/conftest.py`).
- **Extensive Prompt, Scale & Security Suite (`scripts/test_extensive_v4_suite.py`):** Prompt matrix, large-scale RAG/Vault stress, SSRF/CSRF/origin/archive/sandbox checks.
- **Subsystem Smoke Check (`verify_all.py`):** Imports and hardware/microkernel sanity checks.
- **Deep Audits (`scripts/audit_all.py`, `scripts/audit_full.py --fast`):** Compilation, AST hygiene, SQLite, and policy checks.
