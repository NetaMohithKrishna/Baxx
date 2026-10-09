# Baxx

**Baxx is a local-first AI assistant written in Python.** It combines deterministic request handling, conversational memory, local LLM inference, research pipelines, and modular subsystems for future capability expansion.

> **Version:** 3.0.0
> **Primary goal:** Build a lightweight, extensible assistant with local inference and explicit control over tools and integrations.

## Features

- **Request processing:** Canonicalizes user input into a structured representation and uses routing logic to select a response path.
- **Local LLM:** Supports a local `llama.cpp`-compatible inference server.
- **Memory:** Provides conversation context and persistent memory operations.
- **Deterministic tools:** Includes calculator and date/time functionality.
- **Research:** Supports standard and deep-research paths through dedicated research managers and pipelines.
- **Management:** Exposes assistant status through the management subsystem.
- **Modular architecture:** Contains separate planner, resource, capability, integration, activation, and package-management components.
- **Coding agents:** Includes an agent gateway and coding-loop infrastructure.

The presence of a subsystem does not necessarily mean every workflow is exposed through the main CLI or fully validated.

## Architecture

```text
User
 |
 v
Baxx CLI (baxx.py)
 |
 v
Canonicalizer / BIR
 |
 v
Request Routing
 |
 +--> Deterministic responses and tools
 +--> Memory operations
 +--> Research / Deep Research
 +--> Local LLM
 |
 v
Response
```

Supporting components provide management, planning, resources, integrations, activation, and coding-agent functionality.

## Repository Structure

```text
Baxx/
├── baxx.py                 # Main assistant and CLI
├── core/
│   ├── agents/             # Coding-agent infrastructure
│   ├── activation/         # Activation subsystem
│   ├── integration/        # Integration registry and manager
│   ├── management/         # Management and package lifecycle
│   ├── planner/            # Planning and validation
│   ├── resources/          # Resource and capability management
│   ├── research/           # Research pipelines and verification
│   ├── config.py           # Application configuration
│   └── router.py           # Request routing
├── services/               # Research and supporting services
├── tools/                  # Deterministic tools
├── prompts/                # System prompts
├── models/                 # Local model files, if installed
├── data/                   # Local application data
├── memory.json             # Persistent memory, if present
└── permissions.json        # Permission data, if present
```

## Requirements

- Python 3
- A compatible local LLM runtime for LLM-backed requests
- A compatible GGUF model if using `llama.cpp`
- Python dependencies required by the enabled subsystems

Some research and coding-agent features may require additional dependencies or configuration.

## Running Baxx

From the project directory:

```bash
cd ~/Baxx
python baxx.py
```

Available CLI commands include:

- `/help` — show help
- `/status` — show assistant status
- `/memory` — inspect memory
- `/remember` — save a memory
- `/forget` — remove a memory
- `/clear-short` — clear short-term context
- `/clear-memory` — clear persistent memory
- `/exit` — exit Baxx

Use `/help` in the running application to confirm the commands supported by your current checkout.

## Configuration

Main settings are defined in `core/config.py`.

| Setting | Default |
|---|---|
| Application version | `3.0.0` |
| LLM server | `http://127.0.0.1:8080` |
| Completion endpoint | `/completion` |
| Context size | `2048` tokens |
| Maximum output | `256` tokens |
| Temperature | `0.0` |
| Top-p | `0.9` |
| Top-k | `40` |
| LLM timeout | `120` seconds |

Check the configuration file before changing model paths, runtime settings, or local data locations.

## Subsystem Status

| Subsystem | Purpose | Status note |
|---|---|---|
| Request processing | Canonicalization and routing | Used by the main assistant |
| Memory | Persistent memory and conversation context | Integrated into the main assistant |
| Deterministic tools | Calculator and date/time | Available through request handling |
| Research | Standard and deep research | Invoked by the main assistant |
| Management | Assistant status and management | Status is exposed through the CLI |
| Planner | Planning and validation | Separate subsystem; verify individual call paths |
| Resources and capabilities | Resource registration and capability mapping | Separate subsystem; verify factory and runtime integration |
| Integrations and activation | Integration lifecycle and activation | Verify supported workflows before relying on them |
| Coding agents | Agent gateway and coding loop | Available infrastructure; verify dependencies and invocation path |

These labels describe the known architecture, not a guarantee that every feature has passed end-to-end testing.

## Roadmap

- Improve request-routing accuracy and reduce unnecessary LLM calls.
- Keep short-term context and persistent memory efficient.
- Strengthen capability and integration lifecycle validation.
- Improve research evidence handling and answer verification.
- Validate coding-agent changes with reliable final test results.
- Add focused tests for subsystem integration and failure handling.
- Document installation and configuration requirements as they are verified.

## Limitations

- Local model performance depends on available memory, hardware, model size, and runtime configuration.
- Research quality depends on source availability and verification.
- Some modular subsystems may not yet be connected to the main CLI.
- Configuration and dependency requirements can vary by enabled feature.

## Development Principles

- Prefer local execution where practical.
- Keep deterministic behavior separate from LLM-generated responses.
- Make integrations explicit and validate them before use.
- Avoid claiming a feature is complete solely because its files exist.
- Preserve existing user data and unrelated working-tree changes.
