# Changelog

All notable changes to Baxx are documented in this file.

## [4.0.0] - 2026-12-17

### Live Trace Inspector, Comet-Lite Browser & Adaptive Learning
- **Tier-1 Comet-Lite Local Browser Agent (`core/browser_agent.py`, `core/browser.py`):** Added stateful Playwright Firefox/Chromium interactive sessions (`run_interactive_session`) with direct `data-baxx-ref="eN"` DOM tagging, secret/password masking, batched local actions, 2-try `dom_hash` stall detection, visible-by-default windowing with automatic headless fallback under high CPU/RAM cost (`/browser watch`), a 3+ step `Qwen2.5-1.5B` worker split (`switch_to_browser_worker`), strict local-only planning (`llm.chain` cleared), `browser_submit` ToolGate confirmation banners, and post-scrape privacy sanitization.
- **Browser Extraction, Dual-Engine, Zero-Key APIs & Search Reliability (`core/research/fetcher.py`, `core/apis.py`, `core/api_directory.py`, `core/browser.py`):** Added `trafilatura` HTML-to-Markdown boilerplate pruning, Playwright Firefox + Chromium warm worker reuse with sandbox fallback, transparent gzip response decoding, a loopback `searxng` API preset, 21 additional zero-key built-in public APIs (`pypi`, `npm`, `huggingface_hub`, `hacker_news`, `stackexchange`, `openalex`, `pubmed`, `frankfurter`, `dictionary`, `rest_countries`, `open_library`, `usgs_earthquakes`, `crates_io`, `osv_cve`, `crossref`, `semantic_scholar`, `wayback_machine`, `reddit_json`, `coingecko`, `nominatim_osm`, `spaceflight_news` — 26 total built-in free APIs), a searchable 60-entry on-demand Free API Directory in Vault/CLI (`/api directory`, `/api install`), and an interactive `"Open in Baxx Browser"` → `"Continue / Retry"` CAPTCHA UI banner.
- **Live Execution Trace Inspector (`/inspector`, `core/trace_store.py`):** Added real-time SSE trace streaming (`/api/trace/stream`), per-account Markdown & JSON archival (`data/traces/`), `runtime_config` / `browser` engine & watch-mode telemetry, and downloadable trace exports.
- **Adaptive Continuity & Eval-Gated LoRA Pipeline (`core/adaptive/`, `core/training/`):** Added `Context.md` continuity, `SKILL.md` recipes, gated curiosity prompts, redacted feedback curation, offline eval regression gate, and `--lora` GGUF adapter loading.

### Security & Isolation
- **Zero-trust `ToolGate` (`enforce`) + `PermissionPolicy` (`default_policy=deny`):** Every built-in tool, MCP tool, and coding agent invocation is gated, audited in `data/audit.jsonl`, and protected with interactive `[y/N]` prompts for `ask` policies.
- **Layered OS sandboxing (`bubblewrap`):** Shared `build_bwrap_command` / `wrap_sandbox_command` in `core/integration/security.py` isolates MCP stdio servers, `TestRunner`, `AiderBackend`, and `MiniSWEBackend` (read-only `review_dir`), stripping host secrets via `build_safe_child_env` and hiding `$HOME` with `--tmpfs`.
- **Whole-system wrappers:** Added `scripts/baxx-sandbox` (with read-only sibling `llama.cpp` + CUDA `/dev/nvidia*` binding), `Dockerfile` (non-root `uid=1000`, CPU-PyTorch layer caching), `docker-compose.yml` (`read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`), and `setup.sh --isolated`.
- **SSRF, path & `0600` protections:** Private/loopback IP & redirect guards on web research and MCP HTTP clients, symlink checks on Obsidian notes, and atomic `0600` file permissions across memory, permissions, integration records, RAG SQLite DB, staging proposals, and installed tool manifests.

### Unified Web Workbench, Catalog, Profiles & Zero-Config Setup (`/ui`, `--ui`)
- **Curated Tool Store & GitHub URL Fetch (`core/installer/catalog.py`, `core/installer/repo_installer.py`):** Browse/search pre-vetted open-source packages (`CURATED_CATALOG`) or paste any public `https://github.com/owner/repo` link—Baxx safely downloads the archive via SSRF-guarded `safe_stream_download` (no manual `.zip` hunting required).
- **Class Methods, CLI Entrypoints, Private `.venv`s & Smoke Tests:** Wrapped Python public zero-arg class methods (`ClassName.method`) and `pyproject.toml`/`setup.py` `console_scripts` (`cli_<cmd>`) alongside top-level functions, with 1-click isolated `.venv` installation and automatic sandboxed MCP startup smoke tests.
- **Plain-English Trust Tiers & Permissions:** Translated static AST security checks into readable warnings and 3 Trust Tiers (`Offline & Read-Only`, `Needs Workspace Access`, `Needs Internet Access`) plus clear permission controls (`Blocked (off)`, `Ask before running`, `Always allowed`), while keeping strict `bwrap` and `ToolGate` isolation intact underneath.
- **AI Profiles & Scoped Document Memory (`core/profiles.py`, `tools/rag.py`):** Added starter personas (`General Assistant`, `Research Assistant`, `Study Tutor`, `Data Analyst`, `Code Helper`), 1-sentence profile creation (`create_from_prompt` / `/profile`), tool allowlists, and `source_prefix`-scoped RAG document retrieval.
- **5-Tab Web Workbench & Zero-Config Engine/Model Setup (`core/setup_wizard.py`, `core/ui/server.py`, `core/ui/static/index.html`):** Unified Chat (with inline in-browser permission approval), AI Profiles, Scoped Documents/Obsidian Notes/Research, Tools & Store, and hardware-matched `llama-server` + GGUF download wizard; added `python baxx.py --ui [port]` and `--quiet` CLI modes.

### Web UI & Safe Git Repo Installer (`/ui`)
- Added local-only (`127.0.0.1`) CSRF-protected Web UI (`core/ui/server.py`, `core/ui/static/index.html`) for inspecting `.zip` / `.tar.gz` / `.tgz` Git repo archives statically (AST only, zero execution).
- Added `setup.py` / `pyproject.toml` / `package.json` metadata extraction, Markdown/RST separator filtering for README descriptions, per-function selection checkboxes for Python libraries, and locked installs (`deny`) requiring explicit user approval before entering `CapabilityRegistry`.
- Fixed `/ui` HTTP/1.1 port lifecycle with `Connection: close`, `daemon_threads = True`, `allow_reuse_address = True`, `/ui [port|keep|stop]`, `Close & Lock UI` browser button, idle auto-shutdown, and automatic shutdown on prompt transitions, `/exit`, `atexit`, `SIGTERM`, and `SIGHUP`.

### Canonical NLU, Routing & Developer Experience
- Unified math normalization (`core/nlu/normalizer.py`) with word boundaries, `^` → `**`, and `multiply`/`divide`/`add`/`subtract` phrasings across `Router`, `Canonicalizer`, `IntentEngine`, and `CapabilityDispatcher.dispatch_compound`.
- Preserved leading indentation on multiline MCP outputs (e.g., ASCII art) in CLI responses.
- Improved capability query detection, search query cleaning, Windows launcher helpers (`scripts/setup.ps1`, `scripts/baxx-win.bat`), and full test/audit coverage.
