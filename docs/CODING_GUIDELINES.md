Baxx Coding Guidelines

Version: 0.1
Status: Draft
Applies to: Baxx v2

---

Purpose

This document defines the software engineering principles used throughout the Baxx project.

Every module, feature, and contribution should follow these guidelines to keep the codebase maintainable, modular, and scalable.

---

General Principles

- Simplicity over complexity.
- Readability over cleverness.
- Modular design.
- Single responsibility for every module.
- Prefer composition over duplication.
- Keep implementation independent of the LLM.
- Documentation is the source of truth.

---

Project Structure

Each module should have one clearly defined responsibility.

Example:

core/
    llm.py
    planner.py
    executor.py
    router.py
    memory.py

Avoid creating modules that perform multiple unrelated tasks.

---

Naming

Use descriptive names.

Examples:

Good

planner.py

executor.py

tool_registry.py

permission_manager.py

Avoid vague names like:

helper.py

utils2.py

misc.py

---

Functions

Functions should:

- Perform one task.
- Be easy to test.
- Return predictable results.
- Avoid hidden side effects.

---

Classes

Classes should represent a single system component.

Examples:

Planner

Executor

Memory

PermissionManager

ToolRegistry

Avoid large classes that combine unrelated responsibilities.

---

LLM Responsibilities

The LLM is responsible for:

- Understanding user intent.
- Reasoning.
- Planning.
- Deciding which tools are required.

The LLM should not execute tools directly.

---

Python Responsibilities

Python is responsible for:

- Executing tools.
- Managing memory.
- Handling permissions.
- Loading plugins.
- File operations.
- System interaction.
- Error handling.

Python should avoid hard-coded intelligence whenever possible.

---

Error Handling

Always:

- Handle expected failures.
- Return meaningful errors.
- Never silently ignore failures.

---

Performance

Prefer:

- Low memory usage.
- Lazy loading.
- Efficient data structures.
- Reusable components.
- Offline execution.

Avoid unnecessary LLM calls.

---

Security

Never perform sensitive operations without permission.

Examples:

- File deletion
- Network scanning
- Software installation
- Shell execution
- System modification

---

Documentation

Every major feature should include:

- Purpose
- Responsibilities
- Inputs
- Outputs

Architecture changes should be documented before implementation.

---

Testing

New functionality should be tested before being merged.

Whenever practical:

- Unit tests
- Integration tests
- Manual validation

---

Git Workflow

Commit frequently.

Use descriptive commit messages.

Avoid committing broken code.

Keep documentation synchronized with implementation.

---

Future Development

As Baxx evolves, these guidelines may expand, but the core principles of modularity, readability, privacy, and LLM-driven reasoning should remain unchanged.

---

End of Coding Guidelines.
