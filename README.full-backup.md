# Baxx — Local-First Personal AI Assistant

**Baxx is a local-first personal AI assistant designed around low-latency execution, controlled LLM usage, persistent memory, resource-aware runtime management, and explicit authorization of capabilities.**

The project began with a simple objective: handle ordinary requests locally instead of sending every message through a language model. It has since expanded toward a modular assistant architecture with intent routing, memory, research, planning, resource management, capability integration, activation, and coding-agent workflows.

Baxx prioritizes predictable execution, local control, measurable performance, and modularity over simply using the largest available model.

> **Project status:** Active development. The repository contains the core assistant and additional modular subsystems. The presence of a module does not automatically mean that its complete workflow is integrated into the default CLI or has been fully validated.

---

## Table of Contents

1. [Vision and Objectives](#1-vision-and-objectives)
2. [Current Project Overview](#2-current-project-overview)
3. [System Architecture](#3-system-architecture)
4. [Request Processing and BIR](#4-request-processing-and-bir)
5. [Intent Engine and Routing](#5-intent-engine-and-routing)
6. [NLU and Entity Extraction](#6-nlu-and-entity-extraction)
7. [Memory Architecture](#7-memory-architecture)
8. [LLM Runtime and Model Management](#8-llm-runtime-and-model-management)
9. [Planner Subsystem](#9-planner-subsystem)
10. [Capability Registry](#10-capability-registry)
11. [Integration Subsystem](#11-integration-subsystem)
12. [Activation Subsystem](#12-activation-subsystem)
13. [Resource Management](#13-resource-management)
14. [Management and Package Lifecycle](#14-management-and-package-lifecycle)
15. [Research Subsystem](#15-research-subsystem)
16. [Coding-Agent Subsystem](#16-coding-agent-subsystem)
17. [Tools and Services](#17-tools-and-services)
18. [Permissions, Safety, and Auditability](#18-permissions-safety-and-auditability)
19. [Telemetry and Benchmarking](#19-telemetry-and-benchmarking)
20. [Configuration and Local Data](#20-configuration-and-local-data)
21. [Requirements and Running Baxx](#21-requirements-and-running-baxx)
22. [Repository Structure](#22-repository-structure)
23. [Current Design Decisions](#23-current-design-decisions)
24. [Roadmap](#24-roadmap)
25. [Known Limitations and Validation Requirements](#25-known-limitations-and-validation-requirements)
26. [Documentation](#26-documentation)

---

# 1. Vision and Objectives

The long-term goal is to build a personal AI assistant that can understand requests, use its memory, choose appropriate capabilities, execute tasks, verify results, and manage its own supporting resources without sacrificing user control.

Baxx is intended to achieve this through the following principles.

### 1.1 Local-first execution

Run supported inference and processing locally whenever practical.

The baseline architecture uses a local `llama.cpp` server and a GGUF language model. Additional services may have separate requirements, and local-first does not imply that every possible research source or integration is necessarily offline.

### 1.2 Minimal unnecessary inference

A deterministic operation should not require a language model when its intent and inputs are already understood.

For example:

* Arithmetic should use a calculator.
* Supported memory operations should use the memory subsystem.
* Date/time operations should use a local handler when possible.
* A request requiring generated natural-language reasoning may use the LLM.

### 1.3 Controlled complexity

Separate the responsibilities of routing, planning, authorization, resource acquisition, execution, and verification.

This makes the system easier to test and allows individual subsystems to evolve without turning every request into one large LLM-driven workflow.

### 1.4 Persistent personal memory

Baxx should maintain useful information across interactions and sessions while keeping retrieval lightweight and memory updates controlled.

### 1.5 Explicit capability authorization

A discovered tool, skill, provider, or package must not automatically become available for execution.

Baxx should gather evidence, evaluate the proposed integration, explain the proposal, and obtain the required user decision.

### 1.6 Resource awareness

Models and supporting services consume RAM, CPU time, GPU memory, and startup time. Baxx should manage these resources deliberately rather than keeping every subsystem active continuously.

### 1.7 Verifiable execution

A generated plan or proposed code change is not proof of success. Important operations should be validated using appropriate checks, tests, or evidence.

---

# 2. Current Project Overview

The repository includes the original assistant and a growing set of modular components.

| Area                    | Repository location     | Purpose                                                   |
| ----------------------- | ----------------------- | --------------------------------------------------------- |
| Application entry point | `baxx.py`               | Interactive assistant and command handling                |
| Configuration           | `core/config.py`        | Baseline runtime and application settings                 |
| Conversation            | `core/conversation.py`  | Conversation-related functionality                        |
| Intent engine           | `core/intent_engine.py` | Intent classification and request interpretation          |
| Routing                 | `core/router.py`        | Request routing                                           |
| Memory                  | `core/memory.py`        | Memory operations                                         |
| Facts                   | `core/facts.py`         | Local fact handling                                       |
| LLM communication       | `core/llm.py`           | Model communication                                       |
| Runtime                 | `core/runtime.py`       | Inference runtime management                              |
| Telemetry               | `core/telemetry.py`     | Runtime measurements and telemetry                        |
| Activation              | `core/activation/`      | Activation lifecycle                                      |
| Coding agents           | `core/agents/`          | Coding backends and test orchestration                    |
| Integration             | `core/integration/`     | Integration records and registry                          |
| Management              | `core/management/`      | Package and lifecycle management                          |
| Planning                | `core/planner/`         | Planning and plan validation                              |
| Research                | `core/research/`        | Research retrieval, evidence, synthesis, and verification |
| Resources               | `core/resources/`       | Resource registration and lifecycle                       |
| Tools                   | `tools/`                | Local utility implementations                             |
| Services                | `services/`             | Supporting services and workers                           |

The current architecture documentation is in `docs/ARCHITECTURE.md`. Existing performance measurements are recorded in `BENCHMARKS.md`.

The intended direction is to keep the core request path lightweight while allowing more sophisticated workflows to use specialized subsystems when needed.

---

# 3. System Architecture

Baxx is moving toward a separation between a **control plane** and a **runtime execution plane**.

## 3.1 Control plane

The control plane manages which capabilities are known, authorized, available, and active.

Its responsibilities include:

* Integration management.
* Capability registration and resolution.
* Package lifecycle management.
* Activation and deactivation.
* Resource ownership and lifecycle.
* Permission enforcement.
* State persistence and audit records.

The control plane should determine what the runtime is allowed to use. It should not be bypassed simply because a planner or language model requested a capability.

## 3.2 Runtime execution plane

The execution plane handles the user's request.

Its responsibilities include:

* Input normalization.
* Intent classification.
* Conversation and memory context.
* Deterministic handlers.
* Optional planning.
* Capability resolution.
* Resource acquisition.
* Tool or model execution.
* Research and synthesis when needed.
* Result verification and response generation.

## 3.3 Intended end-to-end architecture

```text
                         USER
                           |
                           v
                     CLI / INTERFACE
                           |
                           v
                 NORMALIZATION / BIR
                           |
                           v
                    INTENT ENGINE
                           |
              +------------+------------+
              |            |            |
              v            v            v
         DETERMINISTIC   SEMANTIC     COMPLEX
            PATH         ROUTING      WORKFLOW
              |            |            |
              |            v            v
              |        CLASSIFY      OPTIONAL
              |        / RERANK      PLANNER
              |            |            |
              +------------+------------+
                           |
                           v
                 CAPABILITY RESOLUTION
                           |
                           v
                  AUTHORIZATION CHECK
                           |
                           v
                  RESOURCE MANAGEMENT
                           |
                           v
                  TOOL / MODEL / SERVICE
                           |
                           v
                 VERIFICATION IF NEEDED
                           |
                           v
                        RESPONSE
                           |
                           v
                  MEMORY / TELEMETRY
```

This is a target architectural view, not a claim that every request currently passes through every block. The simple fast path should bypass unnecessary components.

---

# 4. Request Processing and BIR

BIR means **Baxx Intermediate Representation**.

Its purpose is to provide a canonical representation of a request so that natural-language interpretation and execution can remain separate.

An illustrative request representation may contain:

* Original input.
* Normalized input.
* Route.
* Intent.
* Operation.
* Extracted entities.
* Extracted arguments.
* Confidence.
* Classification source.

For example:

**User input**

`25 times 37`

**Illustrative BIR**

```text
route      = calculator
intent     = calculation
operation  = calculate
expression = 25 * 37
```

The calculator can evaluate the expression without generating a natural-language response through an LLM.

## Intended processing sequence

1. Receive the user's input.
2. Normalize it into a consistent form.
3. Identify the likely intent and relevant entities.
4. Select a deterministic or more complex route.
5. Execute the appropriate handler.
6. Validate the result when required.
7. Update relevant conversation state and telemetry.
8. Return the response.

The system should avoid reinterpreting an already normalized request unnecessarily.

### Planned improvement

Continue making the request representation more consistent across subsystems, with explicit schemas and validation at boundaries. This should reduce ambiguity and make the system easier to test.

---

# 5. Intent Engine and Routing

The intent engine decides what kind of request the user has made.

Its main responsibility is not to generate the final answer. It is to select a suitable execution path.

## 5.1 Deterministic routing

High-confidence patterns can identify supported requests such as:

* Arithmetic.
* Greetings and acknowledgements.
* Date/time queries.
* Memory operations.
* Recognized follow-ups.
* Supported local operations.

When the input is sufficiently clear, a local handler can execute it directly.

## 5.2 Semantic routing

Some requests do not match deterministic patterns. The semantic-routing path provides a broader fallback using local semantic representations where configured.

The repository's architecture documentation describes a local semantic router and a lightweight reranking stage.

## 5.3 Reranking

Reranking is intended to distinguish between plausible candidate intents when the initial classification is ambiguous.

The documented baseline uses `sentence-transformers/all-MiniLM-L6-v2` for reranking. Model loading and first-request latency should be measured separately from steady-state operation.

## 5.4 Conversation-aware routing

A short follow-up may depend on the previous request.

For example:

* User: "Compare CAN and UART."
* User: "What about power consumption?"

The second message needs the earlier context to be interpreted correctly.

The planned architecture should use recent conversation context to resolve such references without forcing every simple follow-up through an LLM.

### Design target

Prefer deterministic routing where it is reliable. Use semantic classification when needed, and reserve generative reasoning for requests that actually require it.

---

# 6. NLU and Entity Extraction

NLU means Natural Language Understanding.

Baxx uses normalization, intent interpretation, and entity extraction to turn a user's words into actionable information.

The architecture documentation describes a lightweight deterministic entity layer for a controlled vocabulary, including engineering terms such as:

* ESP32 and STM32.
* UART, SPI, CAN, and I2C.
* LoRa and Bluetooth.
* Python, C, and C++.
* Raspberry Pi, Buildroot, Linux, WSL, and Termux.
* Robot, swarm robot, and music player.

The objective is to avoid expensive general-purpose NLP processing when a small local vocabulary is sufficient.

Entity extraction should identify relevant terms and values; it should not independently authorize tools or integrations.

### Planned improvements

* Expand entity coverage based on actual user requests.
* Preserve the distinction between extracted facts and inferred assumptions.
* Improve context-dependent entity resolution.
* Measure extraction accuracy and latency on representative cases.
* Avoid introducing a heavy NLP dependency unless it provides measurable value.

---

# 7. Memory Architecture

Memory is one of Baxx's central features.

The intended design separates memory by timescale and purpose rather than using one undifferentiated conversation history.

## 7.1 Very-short-term memory

Very-short-term memory supports the immediate interaction.

The design discussed for Baxx focuses on approximately the last one to three turns, subject to the active implementation.

Its uses include:

* Resolving immediate references.
* Tracking the current operation.
* Maintaining relevant details during a short exchange.

## 7.2 Short-term memory

Short-term memory provides a broader recent-conversation context. The discussed baseline is approximately eight recent turns.

Its uses include:

* Follow-up interpretation.
* Maintaining continuity during a multi-step discussion.
* Avoiding repeated questions when the answer is already available in recent context.

## 7.3 Long-term memory

Long-term memory stores selected information intended to remain useful across sessions.

The project has used local JSON storage, including `memory.json`.

Examples of information that may be appropriate to retain include explicit user preferences, project details, hardware configurations, and recurring constraints.

## 7.4 Conversation history

Conversation history supports contextual interpretation. It should not automatically turn every statement into a permanent memory.

## 7.5 Memory retrieval

The design favors lightweight local retrieval using stored facts and keyword-based matching where appropriate.

Simple memory operations should not require a separate LLM call when the relevant information can be retrieved deterministically.

## 7.6 Memory-write policy

Memory writes should be deliberate.

The system should distinguish between:

* Information the user explicitly asks to remember.
* Temporary details relevant only to the current exchange.
* Existing memories that need correction.
* Uncertain statements that should not be promoted to permanent facts automatically.

### Planned improvements

1. Keep memory retrieval independent of model inference where possible.
2. Improve conflict handling when new information contradicts old information.
3. Preserve provenance and distinguish confirmed facts from inferred information.
4. Define clear retention and deletion behavior.
5. Test persistence across restarts.
6. Prevent stale or irrelevant context from dominating routing decisions.

---

# 8. LLM Runtime and Model Management

Baxx uses a local inference server compatible with `llama.cpp` and GGUF models.

The documented baseline configuration in `core/config.py` includes:

| Setting                  | Value                   |
| ------------------------ | ----------------------- |
| Runtime                  | `llama.cpp` HTTP server |
| Endpoint                 | `http://127.0.0.1:8080` |
| Model family             | Qwen2.5-7B-Instruct     |
| Quantization             | Q4_K_M GGUF             |
| Context size             | 2048 tokens             |
| Maximum generated tokens | 256                     |
| Temperature              | 0.0                     |
| Top-p                    | 0.9                     |
| Top-k                    | 40                      |
| Request timeout          | 120 seconds             |

The exact model file, executable path, GPU configuration, and runtime behavior depend on the active environment.

## 8.1 Lazy startup

The design aims to start the model server only when inference is needed.

This avoids keeping a large model loaded continuously when the user is only performing deterministic operations.

## 8.2 Runtime shutdown

The documented baseline aims to stop the server when the assistant exits, allowing model resources to be released.

Shutdown behavior should be verified in the active implementation rather than assumed for every workflow.

## 8.3 GPU acceleration

The documented benchmark environment used an NVIDIA RTX 3050 Laptop GPU with 22 transformer layers offloaded.

Actual acceleration depends on the installed `llama.cpp` build, compatible drivers, available memory, and model configuration.

## 8.4 Inference-call policy

The original goal is:

```text
Simple, supported request
        |
        v
Local deterministic execution
        |
        v
Zero LLM calls
```

For requests requiring generated language:

```text
Request requiring generation
        |
        v
Local model inference
        |
        v
Response
```

The core assistant targets zero or one LLM call for its standard fast path. More complex research, planning, or coding-agent workflows may use multiple stages or model invocations.

### Planned improvements

* Reduce unnecessary server startups.
* Measure cold-start and warm latency separately.
* Avoid loading large models for small deterministic tasks.
* Keep model configuration centralized.
* Make runtime readiness and failure states explicit.
* Release resources reliably after failures and timeouts.
* Benchmark model sizes and quantizations against the target hardware.

---

# 9. Planner Subsystem

Location: `core/planner/`

The planner is intended to convert a complex request into a structured, validated plan.

The repository contains:

* `planner.py`
* `schema.json`
* `validator.py`

## 9.1 Planner responsibilities

The planner should determine what needs to be accomplished without independently executing arbitrary tools or granting itself new permissions.

Its output should describe the requested operation using an explicit schema.

## 9.2 Abstract capabilities

The intended design separates an abstract capability from a concrete provider.

For example, a plan may express that a research capability is needed. The capability registry and integration layer must determine whether an authorized implementation is actually available.

The planner must not invent a concrete tool or model simply because it would be convenient.

## 9.3 Validation

The planner output should be validated before execution.

Validation should reject malformed plans, unsupported operations, unauthorized requests, and references to unavailable capabilities.

## 9.4 Optional use

Simple requests should not require planning.

The planner is intended for requests where decomposition or coordination adds sufficient value to justify the additional work.

### Planned improvements

1. Define a stable, versioned plan schema.
2. Validate plans at every execution boundary.
3. Resolve abstract capabilities through the authorized registry.
4. Keep planning separate from permission decisions.
5. Support explicit failure and clarification states.
6. Avoid invoking a planner for deterministic operations.
7. Add tests for malformed, unsupported, and unauthorized plans.

---

# 10. Capability Registry

The resource and integration architecture includes capability registries and capability-resolution logic.

A capability represents an operation that the runtime can potentially perform, such as a supported local calculation, research operation, or service action.

A capability is not the same thing as a particular implementation.

For example:

```text
Abstract capability
        |
        v
Authorized provider
        |
        v
Concrete resource
        |
        v
Execution
```

The registry should answer questions such as:

* Is the capability known?
* Is an authorized provider registered?
* Which implementation provides it?
* What resources and dependencies does it require?
* Is it currently available?
* Is its execution permitted?

## Important restriction

**Discovery does not equal registration, and registration does not automatically equal authorization.**

A planner must not add capabilities to the registry. A tool's own description must not be treated as sufficient proof of its safety or correctness.

### Planned improvements

* Keep capability identifiers and schemas consistent.
* Validate provider-to-capability bindings.
* Reject unsupported or ambiguous bindings.
* Make unavailable capabilities produce explicit errors.
* Maintain clear links between authorization, resource acquisition, and execution.
* Test stale registrations and provider failures.

---

# 11. Integration Subsystem

Location: `core/integration/`

Repository components include:

* `manager.py`
* `models.py`
* `registry.py`

The integration subsystem is intended to manage the discovery, verification, proposal, approval, and registration of tools, providers, and other capabilities.

## 11.1 Integration lifecycle

The documented architectural direction is:

```text
DISCOVERED
    |
    v
EVIDENCE COLLECTION
    |
    v
VERIFICATION
    |
    v
PROPOSAL
    |
    v
AWAITING USER APPROVAL
    |
    +---- Approved ----> INTEGRATED
    |
    +---- Rejected ----> REJECTED / DISABLED
```

Exact state names and transitions are defined by the implementation and may evolve.

## 11.2 Evidence-based integration

When a new tool or skill is discovered, Baxx should not guess how it works or silently integrate it.

The integration proposal should be based on evidence, including relevant documented interfaces, prior usage, observed behavior, and compatibility.

The system should distinguish evidence of existence from evidence that a tool works correctly.

## 11.3 Prior evidence

If Baxx has recorded evidence that a particular tool or skill was used before, it may prepare an integration proposal based on that evidence and explain its confidence.

If there is no sufficient prior evidence, it should ask for explicit direction instead of inventing an integration plan.

A confidence score describes confidence in the proposal; it does not replace verification or user approval.

## 11.4 Durable decisions

Approval and rejection decisions should be handled deliberately and persisted where supported. A rejected integration should not be repeatedly reintroduced as though no decision had been made.

### Planned improvements

* Standardize integration manifests and interfaces.
* Make verification evidence inspectable.
* Require explicit approval at the appropriate boundary.
* Preserve integration decisions and their history.
* Prevent discovery from automatically activating capabilities.
* Test approval, rejection, retry, disablement, and removal.

---

# 12. Activation Subsystem

Location: `core/activation/`

Repository components include:

* `manager.py`
* `models.py`

Activation manages whether an approved integration or capability is enabled for runtime use.

Approval and activation are different decisions:

* **Approval** permits the integration to be used.
* **Activation** makes it available for the intended runtime workflow.
* **Execution** invokes it for a particular request.

## 12.1 Intended lifecycle

```text
Approved integration
        |
        v
Resolve provider
        |
        v
Resolve capability bindings
        |
        v
Acquire required resources
        |
        v
Verify readiness
        |
        v
ACTIVE
```

If activation fails, the system should report the failure and clean up resources it started for that activation where appropriate.

## 12.2 Deactivation

Deactivation should stop the capability from being used and release resources it owns according to the resource lifecycle rules.

A failed shutdown must not be reported as a successful deactivation without evidence.

### Planned improvements

* Make activation transitions explicit.
* Handle provider-resolution failures.
* Avoid stale activation metadata.
* Ensure partial activation failures are cleaned up.
* Make repeated activation and deactivation predictable.
* Test activation state against actual runtime readiness.

---

# 13. Resource Management

Location: `core/resources/`

Repository components include:

* `adapters.py`
* `builtins.py`
* `capabilities.py`
* `llama.py`
* `manager.py`
* `models.py`
* `registry.py`

The resource manager is intended to control the lifecycle of concrete runtime resources, including model servers and other supported services.

## 13.1 Resource responsibilities

Resources may need to be:

* Registered.
* Resolved.
* Checked for dependencies.
* Started.
* Checked for readiness.
* Acquired or claimed.
* Used.
* Released.
* Stopped when no longer needed.

## 13.2 Intended lifecycle

```text
OFF
 |
 v
STARTING
 |
 v
READY
 |
 v
ACTIVE
 |
 v
IDLE
 |
 v
STOPPING
 |
 v
OFF
```

Actual states and allowed transitions are implementation-defined. Failures must be represented explicitly rather than being treated as successful transitions.

## 13.3 Dependencies

A resource may depend on other resources. The manager should resolve dependencies before starting the dependent resource.

Dependency cycles should be rejected.

## 13.4 Readiness

A process existing does not necessarily mean it is ready.

The manager should distinguish successful startup from successful readiness checks before permitting execution.

## 13.5 Ownership and cleanup

The system should track resources acquired for a particular workflow so that failure cleanup does not accidentally terminate resources owned by another active workflow.

### Planned improvements

1. Make resource ownership explicit.
2. Resolve capability-to-resource bindings before acquisition.
3. Validate dependencies and reject cycles.
4. Add reliable readiness checks.
5. Roll back newly started resources after acquisition failures.
6. Avoid stopping resources that remain in use.
7. Test timeouts, crashes, partial startup, and release failures.

---

# 14. Management and Package Lifecycle

Location: `core/management/`

Repository components include:

* `lifecycle.py`
* `manager.py`
* `manifest.py`
* `packages.py`

This subsystem is intended to manage package metadata, installation-related operations, and lifecycle transitions.

It complements integration and activation:

* Package management handles the package and its lifecycle.
* Integration determines whether a tool or provider has been appropriately reviewed and registered.
* Activation controls availability for runtime use.
* Resource management handles concrete runtime dependencies.

## Intended package lifecycle

```text
Package discovered
        |
        v
Package verified
        |
        v
Package installed
        |
        v
Integration reviewed
        |
        v
User approval
        |
        v
Optional activation
        |
        v
Runtime use
        |
        v
Deactivate / Disable / Remove
```

The exact order and available transitions must follow the implemented lifecycle model.

Removal should account for active processes, capability bindings, and owned resources. Where required, audit records should remain available after removal.

### Planned improvements

* Validate package manifests.
* Separate installation from authorization.
* Make disablement different from deletion.
* Ensure removal stops active owned resources.
* Remove obsolete bindings without destroying unrelated state.
* Preserve relevant audit history.
* Test failures at every lifecycle transition.

---

# 15. Research Subsystem

Location: `core/research/`

The research subsystem contains multiple components for retrieval, evidence handling, ranking, synthesis, and verification.

Repository files include:

* `cache.py`
* `compressor.py`
* `deep_research.py`
* `evidence.py`
* `extractor.py`
* `fetcher.py`
* `grounding.py`
* `hybrid_client.py`
* `hybrid_pipeline.py`
* `manager.py`
* `policy.py`
* `ranker.py`
* `retrieved_verifier.py`
* `storm_planner.py`
* `synthesizer.py`
* `types.py`
* `verifier.py`
* `web.py`

## 15.1 Research goals

Research should provide a structured path for questions that need external sources, multiple pieces of evidence, or more extensive reasoning.

The intended workflow is:

```text
Research request
       |
       v
Research policy / planning
       |
       v
Fetch relevant information
       |
       v
Extract evidence
       |
       v
Rank and filter evidence
       |
       v
Verify grounding
       |
       v
Synthesize response
       |
       v
Return findings with sources
```

This is a logical overview. Individual workflows may use a different order or skip unnecessary stages.

## 15.2 Retrieval and fetching

The fetching and web-related components are intended to collect relevant source material.

The system should distinguish successful retrieval from mere URL discovery. Source availability, relevance, and freshness must be considered when appropriate.

## 15.3 Evidence extraction

The evidence subsystem is intended to represent useful findings separately from the final natural-language answer.

This separation helps the synthesizer use retrieved evidence instead of relying only on unsupported model-generated statements.

## 15.4 Ranking and compression

Ranking helps prioritize relevant material. Compression can reduce the amount of context passed to later stages.

These operations are particularly important on resource-constrained hardware.

## 15.5 Grounding and verification

Grounding and verification components are intended to evaluate whether claims in a proposed answer are supported by the available evidence.

The system should avoid presenting an unsupported conclusion as verified merely because a model produced it.

## 15.6 Synthesis

The synthesizer combines selected evidence into a readable response.

The existing architecture and prior design discussions include local-model synthesis. The exact model, invocation policy, and number of calls depend on the active configuration and workflow.

## 15.7 Hybrid and deep research

The repository includes hybrid and deep-research components, as well as a STORM-related planner worker.

The planned direction is to support different levels of research depth instead of forcing every question through the most expensive pipeline.

### Planned research modes

**Fast research**

* Retrieve a small set of relevant sources.
* Extract key evidence.
* Produce a concise answer.
* Avoid heavy processing when it is unnecessary.

**Verified research**

* Retrieve and rank sources.
* Track supporting evidence.
* Check important claims.
* Produce a grounded response.

**Deep research**

* Use more extensive planning and retrieval.
* Explore multiple aspects of a question.
* Perform more thorough evidence processing and synthesis.
* Spend additional compute and time only when justified.

These are roadmap-level workflow categories unless the corresponding mode is confirmed to be wired into the active interface.

## 15.8 Resource constraints

The research architecture must account for limited RAM and inference resources.

The planned approach is to reserve heavier components—such as embedding models, natural-language inference, STORM-style planning, and extensive crawling—for deeper research when they provide meaningful value.

### Planned improvements

1. Define clear research-mode selection criteria.
2. Standardize evidence and result schemas.
3. Preserve source metadata and provenance.
4. Improve claim-to-evidence verification.
5. Cache useful retrieval results safely.
6. Avoid repeated fetching and synthesis.
7. Make failures and unavailable sources explicit.
8. Measure RAM usage and latency for each research mode.
9. Keep lightweight research viable on the target machine.

---

# 16. Coding-Agent Subsystem

Location: `core/agents/`

Repository components include:

* `base.py`
* `gateway.py`
* `aider_backend.py`
* `miniswe_backend.py`
* `mini-local.yaml`
* `orchestrator.py`
* `test_runner.py`

The coding-agent subsystem is intended to support code modification through backends and an iterative test-and-repair workflow.

## 16.1 Backend abstraction

The base and gateway components provide the architectural foundation for interacting with coding backends.

The repository includes Aider and MiniSWE-related backend modules. Their actual availability depends on the installed dependencies and configuration.

## 16.2 Orchestration

The orchestrator coordinates the coding workflow rather than assuming that one generated patch is sufficient.

A typical workflow is:

```text
Coding task
    |
    v
Inspect relevant context
    |
    v
Generate or apply changes
    |
    v
Run tests
    |
    +---- Pass ------> Return verified result
    |
    +---- Fail ------> Repair attempt
                           |
                           v
                       Run tests
```

## 16.3 Test execution

The test runner provides a dedicated place for executing checks and representing their results.

The workflow should distinguish:

* A proposed change.
* A successfully applied change.
* A test that was actually executed.
* A passing final verification.
* A timeout or failure.
* A task that exhausted its iteration budget.

## 16.4 Final verification

The coding workflow has specifically been improved to ensure that the final test result is represented correctly and that a repair made at the end of the iteration budget receives final verification.

The intended rule is that the system must not report a successful final result based solely on an earlier test if the final repair has not been verified.

## 16.5 Bounded execution

Coding tasks can be expensive and potentially destructive. The workflow should use explicit iteration and timeout limits.

It should also preserve unrelated user changes and avoid broad repository cleanup.

### Planned improvements

* Standardize backend interfaces and result schemas.
* Improve test selection and failure reporting.
* Preserve patches and test logs.
* Enforce execution budgets.
* Verify the final state after the last repair.
* Improve rollback and recovery for failed operations.
* Require suitable permission checks before modifying or executing sensitive operations.

---

# 17. Tools and Services

## 17.1 Local tools

The `tools/` directory contains local utility implementations.

The currently documented examples include:

* `tools/calculator.py`
* `tools/date_time.py`

Tools should expose explicit inputs and outputs. They should be invoked through the appropriate routing and authorization path rather than being selected through unrestricted model-generated commands.

## 17.2 Research service

`services/research_service.py` provides a service-level entry point for research-related functionality.

Its exact supported operations depend on its current implementation and configuration.

## 17.3 STORM planner worker

`services/storm_planner_worker.py` is part of the research/planning-related service layer.

The intended role is to support specialized research planning where appropriate, not to make heavy planning mandatory for every request.

## 17.4 Future interfaces

The architecture documentation includes a future web UI as a possible interface.

The intended direction is to have interfaces communicate through common management and control APIs rather than independently bypassing the core authorization and lifecycle mechanisms.

A future interface is a design goal, not a claim that a web UI is currently implemented.

---

# 18. Permissions, Safety, and Auditability

Safety is a system-design requirement, not a final check added after execution.

The repository includes `permissions.json`, and the architecture documentation describes permission and audit concerns. The complete enforcement coverage should be verified against the active code.

## 18.1 Capability authorization

A planner or LLM may request a capability, but the request itself must not grant permission to use it.

The system should resolve the requested capability against authorized registrations and enforce the applicable policy before execution.

## 18.2 Unknown tools and skills

Baxx must not guess how an unfamiliar tool or skill should be integrated.

The intended policy is:

1. Discover the capability.
2. Collect relevant evidence.
3. Verify the available information.
4. Prepare an integration proposal when justified.
5. Explain confidence and limitations.
6. Request the required user decision.
7. Integrate only through the authorized lifecycle.

If sufficient prior evidence is absent, Baxx should ask for explicit direction rather than silently inventing an integration.

## 18.3 Separation of responsibilities

The following responsibilities should remain distinct:

* Discovery does not authorize.
* A proposal does not authorize.
* Planning does not authorize.
* Package installation does not automatically authorize execution.
* Approval does not necessarily mean activation.
* Activation does not eliminate per-request permission checks.

## 18.4 Auditability

Important state transitions should be traceable where supported, including:

* Discovery and evidence collection.
* Verification.
* Proposals.
* User decisions.
* Activation and deactivation.
* Resource acquisition and release.
* Package removal.

### Planned improvements

* Centralize authorization checks.
* Make failure states explicit.
* Keep user decisions durable where appropriate.
* Ensure cleanup does not hide the original error.
* Add regression tests for unauthorized and partially completed operations.

---

# 19. Telemetry and Benchmarking

Location: `core/telemetry.py`

Baxx includes telemetry functionality and a set of intent evaluation scripts under `intent-test/`.

Performance work should measure more than raw generation speed.

Relevant measurements include:

* Deterministic routing latency.
* Semantic classification latency.
* Model initialization time.
* LLM generation speed.
* Total end-to-end latency.
* Number of LLM calls.
* Memory and resource usage.
* Test pass rate.
* Research retrieval and verification overhead.
* Failure and timeout rates.

## 19.1 Existing documented intent results

The current `BENCHMARKS.md` records:

| Metric                         |        Recorded result |
| ------------------------------ | ---------------------: |
| Training cases                 |                     51 |
| Training accuracy              |                   100% |
| Unseen cases                   |                    102 |
| Unseen accuracy                |                   100% |
| Total cases                    |                    153 |
| Overall accuracy               |                   100% |
| Deterministic BIR latency      |   Approximately 0–2 ms |
| Warm semantic/reranker latency | Approximately 13–17 ms |

These are previously documented results, not independently verified results from the present README update.

## 19.2 Existing documented LLM measurements

| Metric              | Recorded result                  |
| ------------------- | -------------------------------- |
| Model               | Qwen2.5-7B-Instruct, Q4_K_M      |
| Hardware            | NVIDIA RTX 3050 Laptop GPU       |
| GPU offload         | 22 transformer layers            |
| Startup time        | Approximately 1.6 seconds        |
| Generation speed    | Approximately 17.7 tokens/second |
| Core request target | Zero or one LLM call             |

These figures depend on the original environment, model, build, and configuration.

## 19.3 Benchmarking policy

Cold-start and warm steady-state results should be reported separately.

A benchmark should identify its dataset, hardware, software configuration, and test conditions. Accuracy claims should also be revisited when the routing rules or datasets change.

### Planned improvements

* Maintain repeatable benchmark scripts.
* Expand unseen and context-dependent test cases.
* Measure end-to-end latency rather than only individual components.
* Benchmark memory consumption.
* Track regressions when routing or orchestration changes.
* Test failures and timeouts alongside successful cases.

---

# 20. Configuration and Local Data

## 20.1 Main configuration

`core/config.py` defines baseline settings including:

* Application name and version.
* Base directory.
* Local inference endpoint.
* Context size.
* Generation token limit.
* Sampling parameters.
* Request timeout.
* Memory enablement.
* Telemetry enablement.

The documented application version is `3.0.0`.

## 20.2 Local state

The repository contains local state and configuration files, including:

* `memory.json`
* `permissions.json`
* `prompts/system.txt`
* `data/research.db`

Their contents and schemas should be treated according to their role. Local databases and memory files may contain user-specific data.

## 20.3 Models

The repository listing includes local GGUF model files. Their presence does not guarantee that every model is the active model or that all files are required by the current runtime.

Model files can be large and should not be copied or committed indiscriminately.

## 20.4 Configuration improvements

The long-term goal is to make runtime configuration explicit and consistent across the assistant, planner, research, resources, and agents.

Where practical, validate configuration before launching expensive processes and provide clear errors for missing dependencies or invalid paths.

---

# 21. Requirements and Running Baxx

## 21.1 Baseline requirements

The documented baseline uses:

* Python.
* A compatible `llama.cpp` build.
* A compatible local GGUF model.
* Sufficient RAM and storage.
* Optional compatible GPU support for acceleration.

Additional subsystems may require their own packages, executables, or services.

The repository's complete dependency and installation requirements must be verified before a universal installation command can be documented.

## 21.2 Start the assistant

From the repository root:

```bash
cd ~/Baxx
python baxx.py
```

The CLI advertises its available commands at startup.

Common commands documented by the application include:

```text
/help
/status
/exit
```

* `/help` displays available commands.
* `/status` displays application status.
* `/exit` exits the interactive session.

## 21.3 Troubleshooting

If the assistant cannot perform local inference, check:

1. Whether the configured model file exists.
2. Whether the `llama.cpp` server executable is available.
3. Whether the configured endpoint is reachable.
4. Whether the selected model is compatible with the runtime.
5. Whether enough system and GPU memory is available.
6. Whether the active configuration matches the running server.

Subsystem-specific troubleshooting should be documented alongside the relevant workflow as it becomes stable.

---

# 22. Repository Structure

The following is a simplified overview based on the repository structure inspected during documentation work.

```text
Baxx/
├── baxx.py
├── core/
│   ├── activation/
│   │   ├── manager.py
│   │   └── models.py
│   ├── agents/
│   │   ├── aider_backend.py
│   │   ├── base.py
│   │   ├── gateway.py
│   │   ├── miniswe_backend.py
│   │   ├── mini-local.yaml
│   │   ├── orchestrator.py
│   │   └── test_runner.py
│   ├── integration/
│   │   ├── manager.py
│   │   ├── models.py
│   │   └── registry.py
│   ├── management/
│   │   ├── lifecycle.py
│   │   ├── manager.py
│   │   ├── manifest.py
│   │   └── packages.py
│   ├── planner/
│   │   ├── planner.py
│   │   ├── schema.json
│   │   └── validator.py
│   ├── research/
│   │   ├── cache.py
│   │   ├── compressor.py
│   │   ├── deep_research.py
│   │   ├── evidence.py
│   │   ├── extractor.py
│   │   ├── fetcher.py
│   │   ├── grounding.py
│   │   ├── hybrid_client.py
│   │   ├── hybrid_pipeline.py
│   │   ├── manager.py
│   │   ├── policy.py
│   │   ├── ranker.py
│   │   ├── retrieved_verifier.py
│   │   ├── storm_planner.py
│   │   ├── synthesizer.py
│   │   ├── types.py
│   │   ├── verifier.py
│   │   └── web.py
│   ├── resources/
│   │   ├── adapters.py
│   │   ├── builtins.py
│   │   ├── capabilities.py
│   │   ├── llama.py
│   │   ├── manager.py
│   │   ├── models.py
│   │   └── registry.py
│   ├── config.py
│   ├── conversation.py
│   ├── facts.py
│   ├── intent_engine.py
│   ├── llm.py
│   ├── memory.py
│   ├── router.py
│   ├── runtime.py
│   └── telemetry.py
├── data/
├── docs/
│   └── ARCHITECTURE.md
├── intent/
├── intent-test/
├── models/
├── prompts/
├── services/
│   ├── research_service.py
│   └── storm_planner_worker.py
├── tools/
│   ├── calculator.py
│   └── date_time.py
├── BENCHMARKS.md
└── README.md
```

This tree omits caches, generated files, local backups, test artifacts, and model binaries. Some directories may contain additional files.

---

# 23. Current Design Decisions

The following decisions define the intended direction of Baxx.

### 23.1 Keep deterministic operations deterministic

Do not use an LLM to calculate a result or retrieve a known local fact when a reliable local handler can do the job.

### 23.2 Use the smallest suitable workflow

Not every request needs a planner, research pipeline, or coding agent.

The router should select the simplest path that can reliably satisfy the request.

### 23.3 Separate planning from execution

The planner describes what needs to happen. The registry resolves authorized capabilities. The resource manager prepares required resources. The executor performs the operation.

### 23.4 Do not invent integrations

Unknown tools and skills require evidence and an explicit integration decision. A plausible tool description is not proof of compatibility or authorization.

### 23.5 Make lifecycle transitions explicit

Package installation, integration approval, activation, resource readiness, execution, and removal are separate operations with their own failure conditions.

### 23.6 Verify important outcomes

Tests, readiness checks, and evidence should be used to verify the result rather than relying on a model's claim that an operation succeeded.

### 23.7 Respect the target hardware

Heavier research, model, and NLP components should be used selectively. Memory and latency costs are part of architectural decisions.

### 23.8 Preserve user work

Code modification and cleanup workflows should avoid overwriting unrelated work or deleting files without a justified and authorized reason.

---

# 24. Roadmap

The roadmap below describes the intended direction. Items should be marked complete only after the implementation and its tests demonstrate the required behavior.

## Phase 1 — Stabilize the core assistant

**Objective:** Make the standard request path predictable and easy to measure.

* Stabilize normalization and BIR.
* Improve deterministic and semantic routing.
* Preserve correct conversation context.
* Keep supported memory operations local.
* Verify model startup and shutdown.
* Maintain reliable `/help` and `/status` behavior.
* Expand routing regression tests.
* Keep benchmark measurements reproducible.

**Success criteria:** Supported deterministic requests follow the intended local path; inference failures are visible; routing changes do not silently regress existing tests.

## Phase 2 — Stabilize memory and context

**Objective:** Make memory useful without adding unnecessary inference overhead.

* Separate immediate, recent, and persistent memory.
* Improve context selection for follow-ups.
* Validate persistent storage behavior across restarts.
* Make memory writes and deletion predictable.
* Handle conflicting facts and stale information.
* Preserve relevant provenance where practical.

**Success criteria:** Memory retrieval is reliable for supported cases, unnecessary context is minimized, and persistence behavior is tested.

## Phase 3 — Stabilize capability and integration management

**Objective:** Ensure that new capabilities enter the runtime only through controlled lifecycle transitions.

* Finalize capability schemas.
* Validate integration manifests.
* Improve evidence collection and verification.
* Make approval and rejection durable.
* Prevent discovery from granting runtime access.
* Validate provider-to-capability bindings.
* Test activation and deactivation failure handling.
* Improve package removal and resource cleanup.

**Success criteria:** Unknown or unapproved capabilities cannot bypass the authorization boundary; lifecycle failures leave the system in an understandable state.

## Phase 4 — Complete resource lifecycle management

**Objective:** Make local model and service execution resource-aware.

* Standardize resource interfaces.
* Validate dependencies and reject cycles.
* Implement readiness checks consistently.
* Track resource ownership.
* Handle startup and shutdown timeouts.
* Roll back partial startup safely.
* Avoid stopping resources still in use.
* Test concurrent acquisition and release where supported.

**Success criteria:** A resource is considered ready only after its readiness check passes, and failure cleanup respects ownership.

## Phase 5 — Integrate the planner safely

**Objective:** Support complex requests without making the planner a source of arbitrary tool execution.

* Finalize the plan schema.
* Validate all planner outputs.
* Resolve abstract capabilities through the registry.
* Enforce authorization before execution.
* Support clarification and failure results.
* Keep deterministic requests out of the planner.
* Measure planner latency and model usage.

**Success criteria:** Invalid plans are rejected, unavailable capabilities are handled explicitly, and the planner cannot independently authorize a tool or model.

## Phase 6 — Develop tiered research

**Objective:** Support lightweight factual retrieval as well as deeper evidence-based research.

* Stabilize the retrieval and evidence schemas.
* Improve source ranking and metadata.
* Strengthen claim grounding and verification.
* Implement or stabilize fast, verified, and deep research modes.
* Cache results where safe and useful.
* Reduce duplicate fetching and synthesis.
* Limit expensive components to workflows that need them.
* Benchmark RAM use and end-to-end latency.

**Success criteria:** The system can explain the sources supporting important findings, identify unsupported claims where possible, and select research depth based on task needs.

## Phase 7 — Strengthen coding-agent workflows

**Objective:** Make automated code changes bounded, testable, and recoverable.

* Stabilize the backend gateway.
* Improve test selection and result reporting.
* Enforce time and iteration limits.
* Verify the final repair before declaring success.
* Preserve user modifications.
* Improve failure recovery and logs.
* Test timeout and partial-failure behavior.

**Success criteria:** The coding agent does not confuse generated code with verified code and cannot report a passing final result without the required final verification.

## Phase 8 — Unify telemetry and regression testing

**Objective:** Measure the whole system instead of optimizing isolated components in isolation.

* Track route selection and latency.
* Measure cold and warm inference separately.
* Track LLM invocation counts.
* Measure research and planner overhead.
* Measure resource usage and startup time.
* Add end-to-end regression cases.
* Keep results tied to explicit configurations.

**Success criteria:** Performance changes can be compared reproducibly, and optimizations do not silently reduce correctness or safety.

## Phase 9 — Improve the user interface and developer experience

**Objective:** Make the system easier to operate and extend without weakening its controls.

* Improve status and diagnostics.
* Document optional subsystem dependencies.
* Standardize module interfaces.
* Provide subsystem-specific setup and troubleshooting guides.
* Consider a future web interface backed by the common control API.
* Make capability and resource states easier to inspect.

**Success criteria:** Users can understand what is installed, authorized, active, ready, and currently failing without needing to inspect internal state manually.

---

# 25. Known Limitations and Validation Requirements

Baxx is still evolving. The following limitations must be considered when using or extending the project.

1. **Subsystem integration:** A module may exist without being fully connected to the default assistant workflow.
2. **Dependency documentation:** Optional subsystem dependencies need to be verified and documented.
3. **Benchmark reproducibility:** Existing figures are environment-specific and should be rerun after significant changes.
4. **LLM performance:** Startup and generation speed depend on hardware, model configuration, and the inference build.
5. **Research verification:** Automated evidence checking can reduce unsupported claims but does not guarantee that every conclusion is correct.
6. **Capability safety:** Registry presence alone is not sufficient evidence of runtime authorization.
7. **Resource lifecycle:** Partial startup, readiness failures, and cleanup paths require regression coverage.
8. **Memory correctness:** Persistent facts and conversational context require conflict handling and appropriate retention rules.
9. **Coding-agent reliability:** Final verification, bounded execution, and preservation of unrelated work are essential.
10. **Future functionality:** Planned interfaces and workflows must not be documented as completed until they are implemented and tested.

The README, architecture diagrams, and benchmark documentation should evolve alongside the code.

---

# 26. Documentation

* [Architecture and flow diagrams](docs/ARCHITECTURE.md)
* [Benchmarks and measurements](BENCHMARKS.md)

The main configuration is in `core/config.py`. The interactive application entry point is `baxx.py`.

---

## Project Principle

**Baxx should be capable without becoming uncontrolled.**

It should use deterministic local execution whenever possible, invoke models when useful, plan complex work without inventing authority, integrate new capabilities only through evidence and explicit decisions, manage resources deliberately, and verify important outcomes before reporting success.

The long-term objective is a modular personal assistant whose behavior is understandable, measurable, locally controllable, and extensible without sacrificing correctness or user control.
