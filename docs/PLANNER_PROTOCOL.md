# Baxx Planner Protocol

The Planner decides what Baxx should do.

The Planner does not execute tools.
It only creates a plan.

## Direct Response

Example:

User:
What is the capital of India?

Planner output:

{
  "action": "respond",
  "response": "The capital of India is New Delhi."
}


## Tool Usage

Example:

User:
What is my name?

Planner output:

{
  "action": "tool",
  "tool": "memory.recall",
  "arguments": {
    "key": "name"
  }
}


## Remember Information

Example:

User:
Remember my name is Mohith.

Planner output:

{
  "action": "tool",
  "tool": "memory.remember",
  "arguments": {
    "key": "name",
    "value": "Mohith"
  }
}
