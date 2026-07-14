Baxx Internal API Specification

Version: 0.1
Status: Draft
Applies to: Baxx v2

---

Purpose

This document defines the interfaces between the internal components of Baxx.

Components communicate only through these interfaces.

No component should directly depend on another component's internal implementation.

---

Design Principles

- Loose coupling
- High cohesion
- Replaceable modules
- Stable interfaces
- Minimal dependencies

---

System Overview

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
 ├──────────────┐
 ▼              ▼
Planner      Memory
 │              │
 └──────┬───────┘
        ▼
    Executor
        │
        ▼
 Tool Registry
        │
        ▼
      Tools

---

Router API

Responsibilities

- Receive raw user input.
- Handle local commands.
- Forward AI requests.

Input

User request

Output

Routing decision

---

Conversation Manager API

Responsibilities

- Maintain conversation history.
- Build context.
- Prepare information for reasoning.

Input

User request

Previous conversation

Output

Context package

---

Planner API

Responsibilities

- Interpret intent.
- Produce execution plans.
- Decide tool usage.

Input

Context package

Output

Execution plan

The planner never executes tools.

---

Memory API

Responsibilities

- Store memories.
- Retrieve memories.
- Update knowledge.
- Delete memories.

Input

Memory request

Output

Stored or retrieved information

Memory is independent of the planner.

---

Executor API

Responsibilities

- Execute plans.
- Invoke tools.
- Return observations.
- Handle failures.

Input

Execution plan

Output

Execution results

The executor performs no reasoning.

---

Tool Registry API

Responsibilities

- Register tools.
- Discover tools.
- Validate tool availability.
- Provide tool metadata.

Input

Tool request

Output

Tool reference

---

Tool API

Every tool should provide a consistent interface.

Each tool must:

- Accept structured input.
- Perform one task.
- Return structured output.
- Report failures.

---

Permission Manager API

Responsibilities

- Verify permissions.
- Request user approval.
- Enforce security policies.

Input

Permission request

Output

Approved or Denied

---

LLM API

Responsibilities

- Perform reasoning.
- Understand intent.
- Generate plans.
- Produce natural language.

The LLM does not directly execute tools.

---

Plugin API

Plugins should:

- Register themselves.
- Declare capabilities.
- Expose tools.
- Be isolated from the core system.

Plugins should never modify the core architecture.

---

Future Compatibility

These interfaces are designed to remain stable even as Baxx evolves from a single-step planner into an autonomous Reason → Act → Observe agent.

Future modules should extend these interfaces rather than replace them whenever possible.

---

End of API Specification.
