Baxx Architecture

Version: 0.1
Status: Draft
Applies to: Baxx v2

---

Overview

Baxx is a modular, offline-first Personal AI Operating System (PAIOS).

The architecture separates reasoning from execution.

- The Large Language Model (LLM) performs reasoning and decision making.
- The execution layer performs actions requested by the LLM.
- Every component has a single responsibility.
- Components communicate through well-defined interfaces.

---

High-Level Architecture

                 User
                   │
                   ▼
             Input Interface
                   │
                   ▼
                Router
                   │
                   ▼
         Conversation Manager
                   │
                   ▼
              Agent Core
                   │
        ┌──────────┴──────────┐
        │                     │
        ▼                     ▼
      Memory                Planner
        │                     │
        └──────────┬──────────┘
                   ▼
               Executor
                   │
         ┌─────────┴─────────┐
         │                   │
         ▼                   ▼
    Tool Registry       Permission Manager
         │
         ▼
      Local Tools

---

Core Components

Input Interface

Responsible for receiving requests from the user.

Examples:

- Terminal
- Desktop UI
- Mobile App
- Voice Interface
- API

---

Router

Responsibilities:

- Receive raw user input.
- Handle local commands.
- Forward AI requests.
- Keep routing logic simple.
- Never perform reasoning.

---

Conversation Manager

Responsibilities:

- Maintain conversation history.
- Build context.
- Decide what information should be sent to the LLM.
- Keep context efficient.

The planner should not maintain conversation history directly.

---

Agent Core

The Agent Core coordinates the entire system.

Responsibilities:

- Receive user requests.
- Ask the Planner for decisions.
- Execute plans.
- Collect observations.
- Continue reasoning until the task is complete.

Future versions will implement a continuous autonomous reasoning loop.

---

Planner

Responsibilities:

- Interpret user intent.
- Decide what actions are required.
- Determine whether tools should be used.
- Produce execution plans.
- Never execute tools.

The planner is purely a reasoning component.

---

Memory

Responsibilities:

- Store long-term knowledge.
- Store user preferences.
- Store learned information.
- Retrieve relevant information.
- Support efficient indexing and search.

Memory is independent of the planner.

---

Executor

Responsibilities:

- Execute the plan produced by the Planner.
- Invoke tools.
- Collect results.
- Return observations to the Agent Core.
- Handle execution failures gracefully.

The Executor never performs reasoning.

---

Tool Registry

Responsibilities:

- Register available tools.
- Provide tool discovery.
- Store metadata about each tool.
- Allow modular extension through plugins.

---

Permission Manager

Responsibilities:

- Protect sensitive operations.
- Request user approval when required.
- Enforce security policies.
- Prevent unauthorized execution.

---

Local Tools

Examples:

- Calculator
- Memory
- Date and Time
- File Management
- Shell
- Git
- Code Generation
- Search
- Networking
- Cybersecurity
- Plugin Tools

Every tool performs one specific task.

---

Architectural Principles

- Separation of reasoning and execution.
- Modular design.
- Offline-first.
- Privacy-first.
- LLM-driven decision making.
- Explicit permissions for sensitive actions.
- Extensible through plugins.
- Minimal coupling between components.
- Replaceable implementations.

---

Data Flow

Normal request flow:

User
  │
  ▼
Input Interface
  │
  ▼
Router
  │
  ▼
Conversation Manager
  │
  ▼
Agent Core
  │
  ▼
Planner
  │
  ▼
Executor
  │
  ▼
Tool
  │
  ▼
Observation
  │
  ▼
Agent Core
  │
  ▼
User

---

Future Evolution

The current architecture supports a single planning step.

Future versions will extend the Agent Core to support autonomous multi-step reasoning using a continuous:

Reason → Plan → Execute → Observe → Reflect

loop while maintaining the same modular architecture.

---

End of Architecture Document.
