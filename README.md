<div align="center">

<img src="docs/baxx_banner.jpg" alt="Baxx — Local-First AI Workbench" width="100%" style="max-width:920px; border-radius:14px;" />

**A private, local-first personal AI workbench — fast, autonomous, and inspectable on a 4 GB laptop.**

Run chat, persistent memory, offline voice, chat-scoped document RAG, web research, isolated browsing, MCP tools, and a permission-gated coding agent directly on your own machine — with fail-closed security and full live trace inspection.

[![CI](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/ci.yml/badge.svg)](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/ci.yml)
[![Android APK](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/build-android.yml/badge.svg)](https://github.com/NetaMohithKrishna/Baxx/actions/workflows/build-android.yml)
![Version](https://img.shields.io/badge/version-5.0.0-6366f1)
![Python](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)
![Local--First](https://img.shields.io/badge/privacy-local--only%20default-10b981)
![License](https://img.shields.io/badge/license-MIT-blue)

[Quickstart](#-quickstart) •
[Screenshots](#-see-it-in-action) •
[Features](#-what-baxx-does) •
[Architecture](#-architecture) •
[Voice & Mobile](#-voice-artifacts--mobile-companion) •
[MCP & Swappable Brains](#-swappable-brains--auto-discovered-tools) •
[Verification](#-verification--quality-gates)

</div>

---

## Why Baxx?

Most local AI tools are either **thin chat wrappers** with no real tools, or **fragile agent scripts** with no security boundaries or observability. Baxx takes a different path:

| | Cloud Assistants | Basic Local Chat UIs | **Baxx v5.0.0** |
|:---|:---:|:---:|:---:|
| **Runs offline on 4 GB VRAM** | ❌ | ✅ | **✅** (`llama.cpp` + CUDA/CPU) |
| **0-LLM deterministic fast-paths** (`<5 ms`) | ❌ | ❌ | **✅** (math, date, memory, commands) |
| **Default-deny permissions + OS sandbox** | N/A | ❌ | **✅** (`ToolGate` + `bwrap` + SecretVault) |
| **Offline neural voice (STT + TTS)** | ❌ | Rare | **✅** (`faster-whisper` + Piper `.onnx`) |
| **Per-account & per-chat document RAG** | Paid | Rare | **✅** (SQLite FTS5 + MiniLM + optional Docling) |
| **Standard OpenAI/MCP tool-call bridge** | ✅ | Rare | **✅** (auto-discovers enabled MCP tools) |
| **Full execution trace inspector (`/inspector`)** | ❌ | ❌ | **✅** (live SSE + saved JSON/Markdown) |
| **Mobile companion APK (zero lock-in)** | ✅ | Rare | **✅** (LAN / WireGuard / Tailscale / Headscale) |

> **Honest framing:** Baxx is built for **privacy, local ownership, tool permissions, and full inspectability** on consumer hardware. For maximum raw reasoning on hard open-ended tasks, you can plug in any OpenAI-compatible API without throwing away your memory, tools, or traces.

---

## 📸 See It In Action

<img width="1920" height="1046" alt="Baxx Web Workbench" src="https://github.com/user-attachments/assets/27634cb9-be19-4533-9afc-2c623a34b9e7" />
<img width="1920" height="1046" alt="Baxx Live Inspector & Tools" src="https://github.com/user-attachments/assets/6a54e5e4-388c-4910-a77b-5c7f879dd268" />
<img width="1920" height="1046" alt="Baxx Notes & Document Workbench" src="https://github.com/user-attachments/assets/af9e6aee-7934-448c-8ff7-edbaeb970619" />

```text
# 1. Deterministic fast-path (0 LLM calls, <3 ms)
Baxx > ((245.5 * 8.2) - 113.1) / 16
Baxx: 118.75

# 2. Structured memory lifecycle (account-isolated JSON + SQLite history)
Baxx > Save: job_id is B-904, worker is node_3, status is queued.
Baxx: Saved: job_id=B-904, worker=node_3, status=queued.
Baxx > Recall job_id and worker.
Baxx: job_id: B-904, worker: node_3.
Baxx > Remove only worker.
Baxx: Forgotten.

# 3. Live MCP database & symbolic math tools
Baxx > list tables in demo.db
{"db_name": "demo.db", "tables": ["tasks"]}
Baxx > Solve x^2 - 5*x + 6 = 0
Solutions (Eq(x**2 - 5*x + 6, 0)): x = 2, x = 3

# 4. Chat-scoped RAG, grounded web research & isolated browser agent
Baxx > /rag query propulsion ratio
Baxx > /research OpenTelemetry Python SDK release highlights
Baxx > /browser agent Open news.ycombinator.com and summarize the top 3 links

# 5. Scoped local coding agent (Coder-7B + Search/Replace patches + pytest verification)
Baxx > /agents Add add(a, b) to calculator.py | python3 -m pytest
```

---

## ⚡ Quickstart

### 1. Clone & Install
```bash
git clone https://github.com/NetaMohithKrishna/Baxx.git
cd Baxx
./setup.sh
```
`setup.sh` checks Python 3.10+ and GPU/CPU hardware, creates `.venv`, installs `requirements.txt`, initializes `data/` and `models/`, enforces `0600` permissions on `.env` and `permissions.json`, and registers the core built-in tools (`calculator`, `date_time`, `memory`, `facts`, `obsidian`, `rag`).

### 2. Launch
```bash
python baxx.py --ui          # Web Workbench at http://127.0.0.1:8765
./scripts/baxx-run           # Interactive CLI
python baxx.py --quiet       # CLI without per-turn telemetry footer

# Extra host isolation on Linux (bubblewrap; hides host $HOME)
./scripts/baxx-sandbox --ui
./scripts/baxx-sandbox
```

### 3. Local LLM Engine *(optional for tools, required for chat & coding)*
Calculator, date/time, memory, hardware facts, Obsidian notes, and RAG work **without any LLM**.
- **Recommended:** Open **Engine & Setup** in the Web UI (`python baxx.py --ui`) and let Baxx match a GGUF model + `llama-server` to your RAM/VRAM.
- **Manual:** Build [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) and drop a GGUF model (e.g. `Qwen2.5-7B-Instruct-Q4_K_M.gguf`) into `models/`.

### 4. Docker / Windows / Remote Access
```bash
# Docker (non-root, read-only rootfs, no host $HOME mount)
docker compose up -d baxx-ui
docker compose run --rm baxx

# Dedicated Linux service user (/opt/baxx)
sudo ./setup.sh --isolated
sudo -u baxx-svc /opt/baxx/scripts/baxx-run

# Remote / Mobile Companion access (LAN, WireGuard, Tailscale, Headscale, NetBird)
BAXX_UI_BIND=0.0.0.0 BAXX_UI_REMOTE=1 BAXX_UI_REMOTE_TOKEN=your-passcode python baxx.py --ui
```
> **Windows 10/11:** Run via Docker Desktop (`docker compose up -d baxx-ui`), or natively with `.\scripts\setup.ps1` and `.\scripts\baxx-win.bat --ui`.

---

## ✨ What Baxx Does

<table>
<tr>
<td width="50%" valign="top">

### 🧠 Unified Memory & Continuity
- Account-isolated [`core/memory_api.py`](core/memory_api.py) facade uniting legacy `memory.json` and SQLite `StructuredMemoryStore` (`ADD / UPDATE / DELETE / NOOP` + `superseded_at` history).
- Singular-slot deduplication (`name`, `location`, `timezone`) with junk-value filtering.
- Background idle-debounced extraction queue with last-write-wins coalescing (`0 ms` chat wait).
- Every write, delete, and `/clear-memory` logs automatically into `memory_ops` traces.

</td>
<td width="50%" valign="top">

### 🔀 Pure Parallel-Safe Routing
- [`core/turn_handler/unified_router.py`](core/turn_handler/unified_router.py): immutable `TurnInput → UnifiedRouteDecision → TurnOutput` boundary with zero side effects during routing.
- Bounded `TurnPipeline` for concurrent multi-account execution (always-on ready).
- Quote-safe multi-sentence task planner (`plan_prompt_tasks`) merges related sentences and queues distinct ones.
- Tiered fallback: `tier0` Safety/SSRF → `tier1` deterministic handlers → `tier2` MiniLM → `tier3` GBNF/logit router.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 📚 Documents (RAG) & Floating Notes
- Upload PDF, DOCX, HTML, Markdown, CSV, or source code per account *and* per chat.
- Hybrid SQLite FTS5 BM25 + `all-MiniLM-L6-v2` embeddings with `pymupdf4llm` extraction and opt-in Docling (`BAXX_PDF_ENGINE=docling`).
- Local Obsidian-compatible `.md` vault with a persistent floating **Notes** window across every Web UI tab.

</td>
<td width="50%" valign="top">

### 🌐 Web Research & Isolated Browser
- Multi-source search (local SearXNG, zero-key APIs, DDGS) with `trafilatura` Markdown extraction and inline citations.
- SQLite `SemanticSearchCache` for near-instant repeat research hits.
- Isolated Playwright (Firefox/Chromium) Comet-Lite browser agent with DOM-ref batching and human CAPTCHA handoff.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🛠️ Coding Agent & Sandboxed MCP
- Local `Coder-7B` auto-swap with single-pass decomposition, surgical `<<<SEARCH / === / >>>REPLACE` patches, and scoped `pytest` verification.
- Built-in MCP servers: `browser_mcp`, `code_intel_mcp`, `github_mcp`, `math_solver_mcp`, `sqlite_db_mcp`.
- Category-first plugin loader (`core/category_loader.py`) with `CategoryToolResult` envelopes and optional SHA-256 hash-pinned plugins.

</td>
<td width="50%" valign="top">

### 🔐 Fail-Closed Security & Observability
- Default-deny `ToolGate` (`enforce`), Linux `bwrap` sandboxing, and child-env secret stripping.
- AES-256-GCM SecretVault with automatic trace redaction and `0600` local state files.
- SSRF/private-IP blocking, prompt-injection & raw control-token guards, and `local_only` cloud privacy default.
- Live SSE `/inspector` trace viewer recording `unified_input`, `unified_decision`, `turn_contract`, `memory_ops`, `mcp_calls`, and `turn_telemetry`.

</td>
</tr>
</table>

---

## 🎙️ Voice, Artifacts & Mobile Companion

> **Status:** Voice and the Android Mobile Companion App are currently **under active development** (experimental). Core Web UI chat, memory, RAG, research, MCP tools, coding agent, and `/inspector` are the primary focus.

- **Offline Voice Engine (`core/media/voice.py` — *under development*):** Local `faster-whisper` (`tiny.en`, CPU thread-capped) for speech-to-text + 3 offline **Piper neural voices** (`en_GB-alan-medium`, `en_US-lessac-medium`, `en_US-ryan-medium`). Includes an inline mic button in the composer and a mobile-friendly `/voice` PWA.
- **Sandboxed Artifacts Drawer:** Renders interactive previews safely inside `<iframe sandbox="allow-scripts">` (no `allow-same-origin`).
- **Android Companion App (`mobile/` — *under development*):** Thin Capacitor app — zero heavy AI on the phone. Build an `.apk` in the cloud via **Actions → Build Android Companion APK → Run workflow**, download `baxx-companion-debug-apk`, and connect over LAN, WireGuard, Headscale, NetBird, or Tailscale. See **[mobile/README.md](mobile/README.md)**.

---

## 🔌 Swappable Brains & Auto-Discovered Tools

[`core/tool_schemas.py`](core/tool_schemas.py) bridges Baxx's registry to the standard OpenAI/MCP `tool_calls` protocol:

- **Auto-discovery:** `build_tool_schemas(baxx)` exposes the 5 core tools (`memory_save`, `memory_delete`, `memory_recall`, `web_search`, `run_coding_task`) **plus every enabled MCP tool** as `mcp__<server>__<tool>` — zero manual glue when adding or toggling tools.
- **2-hop native loop (opt-in):** Set `BAXX_NATIVE_TOOLS=1` to offer all discovered schemas to any OpenAI-compatible `/v1/chat/completions` endpoint (local `llama-server`, Ollama, vLLM, or cloud proxy), execute via `ToolGate`, and feed results back as standard `role: "tool"` messages.
- **Fail-open safety:** Plain-text replies or unsupported endpoints fall back cleanly without breaking normal chat.

---

## 🏗️ Architecture

[![Baxx v5.0.0 Full Ecosystem Architecture](docs/baxx_ecosystem.png)](docs/baxx_ecosystem.png)

*Click for full resolution (`2600×1740`). Deep internals, FSM states, security invariants, and full module map live in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.*

```mermaid
flowchart TD
    User["User (CLI / Web UI / /voice / Android APK)"] --> UR["Unified Router\n(TurnInput → UnifiedRouteDecision)"]

    UR -->|block / empty| Safe["Tier 0 Refusal / SSRF Guard"]
    UR -->|greeting / thanks / cmd| Fast["Instant Fast-Path\n(0 LLM calls, <5 ms)"]
    UR -->|memory_write / delete / recall| Mem["Unified memory_api\n(memory.json + SQLite history)"]
    UR -->|coding_edit / det / research / llm| PR["Pre-Router & Subsystem Dispatch\n(Deterministic → MiniLM → GBNF / MCP / Browser)"]

    PR --> Gate["ToolGate (enforce, default-deny)\n+ bwrap + SecretVault"]
    Gate --> Brain["Local llama.cpp (7B / 1.5B / Coder-7B)\nor OpenAI-compatible API (BAXX_NATIVE_TOOLS=1)"]

    Safe --> Out["TurnOutput + Live SSE Trace (/inspector)"]
    Fast --> Out
    Mem --> Out
    Brain --> Out
```

---

<details>
<summary><b>⚙️ Environment Configuration (click to expand)</b></summary>

Copy `.env.example` to `.env` and adjust as needed:

| Variable | Default | Description |
|:---|:---|:---|
| `BAXX_TOOL_GATE` | `enforce` | Permission gate: `enforce`, `dry-run`, or `off` |
| `BAXX_MCP_SANDBOX` | `auto` | Linux `bwrap` sandbox for MCP tools: `auto`, `enforce`, or `off` |
| `BAXX_AGENT_SANDBOX` | `auto` | Linux `bwrap` sandbox for coding agent/tests: `auto`, `enforce`, or `off` |
| `BAXX_ACCELERATOR` | `auto` | Compute target: `auto`, `cuda`, or `cpu` |
| `BAXX_PRIVACY_LEVEL` | `local_only` | Cloud policy: `local_only`, `no_training`, `any_free`, or `any` |
| `BAXX_CODING_PRIVACY_LEVEL` | _(inherits global)_ | Opt-in override for coding cloud escalation (fails closed to `local_only`) |
| `BAXX_NATIVE_TOOLS` | `0` | `1` enables standard OpenAI 1/2-hop `tool_calls` loop in `llm` route |
| `BAXX_PDF_ENGINE` | _(default)_ | Set to `docling` for opt-in Docling PDF→Markdown parsing |
| `BAXX_AUTO_CODER_SWAP` | `1` | Auto-swap to `Qwen2.5-Coder-7B` during coding-agent turns |
| `BAXX_BROWSER_ENGINE` | `auto` | Playwright engine (`auto`, `firefox`, or `chromium`) |
| `BAXX_LOW_RESOURCE` | `0` | `1` forces headless browser and lightweight worker mode |
| `BAXX_SEARXNG_URL` | `http://127.0.0.1:8888/search` | Loopback local SearXNG endpoint |
| `BAXX_AGENT_WORKSPACE` | `agent-sandbox` | Default coding agent workspace |
| `BAXX_OBSIDIAN_VAULT` | `data/vault` | Obsidian Markdown notes directory |
| `BAXX_MEMORY_FILE` | `memory.json` | Persistent memory file path |
| `HF_HUB_OFFLINE` | `1` | Keep MiniLM embeddings offline |
| `GROQ_API_KEY` / `CEREBRAS_API_KEY` | _(blank)_ | Optional cloud API keys (unused while `local_only`) |

</details>

<details>
<summary><b>⌨️ Essential CLI & Slash Commands (click to expand)</b></summary>

Run `baxx --help` or `/help` inside the CLI for the full list:

| Command | Purpose |
|:---|:---|
| `/status`, `/tools`, `/models` | Live runtime state, registered tools, local GGUF models |
| `/memory`, `/remember <text>`, `/forget <text>`, `/clear-memory` | Manage unified persistent memory |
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

</details>

---

## 🧪 Verification & Quality Gates

Every check runs against isolated temp state and is enforced in [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

| Gate | Status | Command |
|:---|:---|:---|
| **Full test suite** (`73` files) | `414+` passed *(all 5 recent fixes verified green)* | `pytest -rs -q tests/` |
| **File-size ratchet** | **`268` files OK** (`0` grandfathered, `600`-line cap) | `python scripts/check_file_size_ratchet.py` |
| **Bare-except ratchet** | **`unnamed=0/0 silent_pass=0/0`** | `python scripts/check_bare_except_ratchet.py` |
| **Critical lint (`ruff`)** | **`All checks passed!`** | `ruff check --select E9,F63,F7,F82,F811,F821,F841,B006,B007,B012,S110 core/ tools/ baxx.py` |
| **Linked multi-turn soak** | **`31,879/31,879 PASS`** (`1,450` cycles, `101.9 min`) | `python scripts/run_6h_linked_soak.py --hours 3.0` |
| **Offline 100-case benchmark** | **`0` FAIL** | `python scripts/run_benchmark_100.py --mode all` |

---

## 📦 Tech Stack & Project Info

| Layer | Built With |
|:---|:---|
| **Runtime & Routing** | Python 3.10+ (CI on 3.12), `unified_router`, `ToolGate`, `bwrap`, `memory_api` |
| **Local Inference** | `llama.cpp` (`Qwen2.5-7B-Instruct`, `Coder-7B`, `VL-3B`, `1.5B`, `0.5B` GGUF) |
| **Voice & Media** | `faster-whisper` (`tiny.en`), Piper `.onnx` neural TTS, `matplotlib`, `rapidocr` |
| **Documents & Notes** | SQLite FTS5 + `sentence-transformers` (`all-MiniLM-L6-v2`), `pymupdf4llm`, Docling, Markdown |
| **Web & Browser** | Local SearXNG, `httpx`, `ddgs`, `trafilatura`, Playwright (Firefox / Chromium) |
| **Tools, Math & Coding** | `sympy`, JSON-RPC 2.0 MCP (stdio/HTTP), OpenAI `tool_calls` bridge, Search/Replace patcher |
| **Security & Vault** | `cryptography` (AES-256-GCM SecretVault), SSRF/path guards, `0600` local state |
| **UI & Mobile** | Zero-build HTML/CSS/JS Workbench, SSE `/inspector`, `/voice` PWA, Capacitor Android APK |

- **Creator:** [Neta Mohith Krishna](https://github.com/NetaMohithKrishna)
- **History:** Started **July 13, 2026** (`51d7cf5`) → **`v5.0.0`** over **411 commits**
- **Docs:** [Architecture](docs/ARCHITECTURE.md) · [Benchmarks](BENCHMARKS.md) · [Mobile App](mobile/README.md) · [Changelog](CHANGELOG.md) · [CI](.github/workflows/ci.yml)
- **License:** MIT — see [LICENSE](LICENSE)

<div align="center">

If you find Baxx useful or interesting, consider giving the repo a ⭐.

</div>
