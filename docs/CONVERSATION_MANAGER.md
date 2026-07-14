Conversation Manager

Version: 1.0

Status: Draft

Applies to: Baxx v2 AI Agent Architecture

---

Purpose

The Conversation Manager is the entry point of the Baxx AI system.

Every interaction between the user and Baxx passes through the Conversation Manager.

Its responsibility is to coordinate communication between internal components while maintaining the current conversation state.

The Conversation Manager does not perform reasoning, planning, execution, memory storage, or tool usage.

Its only responsibility is coordination.

---

Core Responsibilities

The Conversation Manager shall:

- Receive all user requests.
- Maintain temporary conversation context.
- Create new tasks from user requests.
- Send tasks to the Task Manager.
- Receive task status updates.
- Send validated tasks to the Planner.
- Send execution plans to the Approver.
- Send approved plans to the Executor.
- Receive execution results.
- Maintain conversation state.
- Forward execution results to the Assistant.
- Return the Assistant's response to the user.

---

System Position

                    USER
                      │
                      ▼
          Conversation Manager
                      │
                      ▼
               Task Manager
                      │
                      ▼
                  Planner
                      │
                      ▼
          Approver / Permission Manager
                      │
                      ▼
                  Executor
                      │
                      ▼
                Tool Manager
                      │
                      ▼
                    Tools
                      │
                      ▼
                 Observations
                      │
                      ▼
          Conversation Manager
                      │
                      ▼
                  Assistant
                      │
                      ▼
                    USER

---

Responsibilities

1. Input Handling

The Conversation Manager receives every request from the user.

Examples:

- Questions
- Commands
- Coding requests
- File requests
- Automation requests
- Cybersecurity requests
- General conversation

Every request is treated as a potential task.

---

2. Conversation Context

The Conversation Manager maintains temporary conversation context.

Context may include:

- Recent conversation
- Current task
- Previous responses
- Active operations
- Session information

Temporary context exists only during the current conversation.

Long-term information belongs to the Memory System.

---

3. Task Creation

Every meaningful request becomes a task.

Example:

Task ID:
T000042

Title:
Write a Python calculator

Status:
Created

The Conversation Manager does not validate tasks.

It only creates them.

---

4. Task Communication

After creating a task, the Conversation Manager sends it to the Task Manager.

The Task Manager decides whether the task is valid.

Invalid tasks are returned to the Conversation Manager.

The Conversation Manager may ask the user for clarification if required.

---

5. Planner Communication

Validated tasks are sent to the Planner.

The Planner returns an execution plan.

The Conversation Manager never modifies the Planner's decision.

---

6. Permission Communication

Execution plans are forwarded to the Approver.

The Approver decides whether user permission is required.

If permission is required:

- The Conversation Manager asks the user.
- The user's decision is forwarded to the Approver.

Only approved plans continue.

---

7. Execution Communication

Approved plans are sent to the Executor.

The Executor performs the requested actions.

The Conversation Manager never executes actions itself.

---

8. Observation Handling

After execution, the Conversation Manager receives:

- Results
- Errors
- Status updates
- Observations

These observations become part of the current conversation context.

---

9. Response Generation

Execution results are forwarded to the Assistant.

The Assistant generates a natural response for the user.

The Conversation Manager returns the Assistant's response.

---

Conversation States

The Conversation Manager maintains one of the following states:

- Idle
- Receiving Input
- Creating Task
- Waiting For Validation
- Planning
- Waiting For Permission
- Executing
- Receiving Results
- Responding
- Completed
- Failed

Only one primary conversation state exists at a time.

---

Component Responsibilities

The Conversation Manager does not perform the responsibilities of other components.

Planner:
Responsible for reasoning and planning.

Task Manager:
Responsible for task validation and lifecycle.

Approver:
Responsible for permission decisions.

Executor:
Responsible for execution.

Tool Manager:
Responsible for tool invocation.

Assistant:
Responsible for communicating with the user.

Memory System:
Responsible for long-term information.

---

Communication Rules

The Conversation Manager communicates with:

- User
- Task Manager
- Planner
- Approver
- Executor
- Assistant

It does not communicate directly with individual tools.

All tool interactions occur through the Executor.

---

Error Handling

If an error occurs:

- Record the error.
- Update the conversation state.
- Notify the appropriate component.
- Inform the user when necessary.

An execution failure must not terminate the Conversation Manager.

---

Security

The Conversation Manager must never bypass the Permission System.

Every restricted operation must pass through the Approver before execution.

---

Future Expansion

The Conversation Manager should support:

- Multiple simultaneous conversations
- Voice interaction
- Image interaction
- Background tasks
- Remote devices
- Plugin communication
- Multi-agent coordination

---

Summary

The Conversation Manager is the communication coordinator of Baxx.

It owns the conversation.

It coordinates every interaction between the user and the internal AI system.

It does not think.

It does not execute.

It does not store long-term memory.

It only manages the flow of information between components.

End of Document.
