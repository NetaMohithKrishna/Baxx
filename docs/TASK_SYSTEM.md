Task System

Version: 1.0

Status: Draft

Applies to: Baxx v2 AI Agent Architecture

---

Purpose

The Task System manages the lifecycle of work inside Baxx.

Every meaningful user request is represented as a task.

The Task System provides structure, tracking, and state management for tasks.

It does not perform reasoning, planning, execution, or user communication.

---

Core Responsibility

The Task System is responsible for:

- Creating task records.
- Assigning unique task IDs.
- Validating task structure.
- Tracking task status.
- Tracking task progress.
- Managing multiple tasks.
- Handling task completion and failure states.

---

Design Principle

The Task System manages tasks.

It does not decide how tasks are completed.

The Planner decides actions.

The Executor performs actions.

The Task System only manages lifecycle.

---

System Position

                  USER
                    |
                    v
          Conversation Manager
                    |
                    v
              Task System
                    |
                    v
               Planner
                    |
                    v
              Execution Flow

---

Task Structure

A task contains metadata required for management.

Example:

Task ID:
T000001

Title:
Create Python application

Status:
Planning

Priority:
Normal

Created:
Timestamp

Owner:
User

---

Task Storage Rules

The Task System stores only task metadata.

It should NOT store:

- Full conversations.
- User private information.
- File contents.
- Tool outputs.
- Model reasoning.
- Internal thoughts.

Those belong to other systems.

---

Task Lifecycle

A task moves through different states.

Created

↓

Validated

↓

Planning

↓

Awaiting Approval

↓

Executing

↓

Completed

Possible failure states:

Rejected

Failed

Cancelled

Paused

---

Task Validation

When a task is created, the Task System checks:

- Does the task have a clear title?
- Does the task contain a valid request?
- Does it have a unique ID?
- Is the task format correct?
- Is the task empty or invalid?

If invalid:

The task is rejected or clarification is requested.

---

Task States

Created

The task has been created but not checked.

---

Validated

The task structure is valid and can be processed.

---

Planning

The Planner is deciding required actions.

---

Awaiting Approval

The plan requires permission confirmation.

---

Executing

The Executor is performing approved actions.

---

Completed

The task has successfully finished.

---

Failed

The task could not be completed.

---

Paused

The task is temporarily stopped and can continue later.

---

Cancelled

The task was stopped by the user or system.

---

Multiple Tasks

The Task System supports multiple active tasks.

Example:

Task T001

Write program

Status:
Executing


Task T002

Download software

Status:
Waiting


Task T003

Answer question

Status:
Completed

Each task maintains its own state.

---

Task Priority

Tasks may have priority levels:

Low

Normal

High

Critical

Priority affects scheduling decisions.

---

Task Recovery

If a task fails:

The Task System records:

- Failure state.
- Error information.
- Current progress.

The task may be:

- Retried.
- Resumed.
- Cancelled.
- Replanned.

---

Background Tasks

Future versions may support tasks running without active conversation.

Examples:

- File processing.
- Downloads.
- Scheduled operations.
- Long computations.

Background tasks must maintain independent task IDs.

---

Security

The Task System must:

- Maintain task ownership.
- Prevent unauthorized task execution.
- Preserve task history.
- Respect permission states.

---

Communication Rules

The Task System communicates with:

- Conversation Manager.
- Planner.
- Executor.
- Scheduler.

It does not communicate directly with tools.

---

Future Expansion

The Task System may support:

- Task queues.
- Dependencies between tasks.
- Parallel execution.
- Task scheduling.
- Distributed tasks.
- Long-running autonomous tasks.

---

Summary

The Task System is the workflow memory of Baxx.

It tracks what needs to be done, what is happening, and what has completed.

It does not think or execute.

It only manages the lifecycle of tasks.

End of Document.
