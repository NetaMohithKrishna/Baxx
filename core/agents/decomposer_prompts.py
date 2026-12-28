"""Task decomposer — converts a user prompt into a TodoList via LLM.

Phase A improvements over baseline:
  - Few-shot prompt covering 4 task shapes
  - Guardrail validator (granularity, kinds, destructive-word check)
  - Self-consistency (2 runs at different temps, intersection)
  - Single-item fallback when both runs fail validation

Public interface unchanged: decompose(task) -> TodoList.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re

from .todo import TodoItem, TodoKind, TodoList

logger = logging.getLogger(__name__)


MAX_ITEMS = 6
MAX_DESCRIPTION_CHARS = 160
MAX_TASK_CHARS = 2000

_DESTRUCTIVE_WORDS = ("delete", "remove", "rm ", "drop", "wipe", "erase")

_VALID_KINDS = {k.value for k in TodoKind}

_PROMPT_TEMPLATE = """You are a task planner. Break the user's request into a small JSON todo list.

USER REQUEST:
{task}

OUTPUT SCHEMA — return ONLY valid JSON, nothing else:
{{"items": [{{"description": "...", "kind": "code|test|fix|info|ask_user", "files": ["file.py"], "depends_on": [1], "contract": "optional short signature/API contract"}}]}}

RULES:
- Max {max_items} items. Typical is 2-4.
- "description" is one short imperative sentence, max {max_desc} chars.
- "kind" must be exactly one of: code, complex, test, fix, info, ask_user.
- Optional "files" lists target filenames for that step; keep disjoint modules in separate items so independent steps can run concurrently!
- Optional "depends_on" lists 1-based item numbers that MUST finish before this item (omit or [] if independent).
- Optional "contract" gives concise shared signatures/interfaces when multiple files collaborate.
- Use "code" for simple single-file additions (one function, one small change).
- Use "complex" for tasks needing multiple files, substantial logic,
  or a full feature implementation. The executor handles complex items
  with a two-stage local-scaffold + cloud-complete flow.
- Use "fix" when the request explicitly says "the test expects",
  "so the test passes", "the test fails", or otherwise references an
  existing failing test. The executor uses cloud-first for fix items.
- Use "code" to create or modify implementation files. Keep a single-file script or small CLI app/game in ONE cohesive "code" item (do not split one small file across 3 items).
- Use "test" to add or run verification tests.
- Use "fix" only to repair a bug in existing code.
- Use "info" for pure question-answering (no files touched).
- Use "ask_user" when the request is too vague to act on.
- Never include "delete", "remove", "wipe", or "drop" in a code item.

EXAMPLES:

User: "Add a factorial function to math_ops.py with tests"
Output:
{{"items": [
  {{"description": "Add factorial(n) to math_ops.py", "kind": "code"}},
  {{"description": "Add test_factorial to test_math_ops.py", "kind": "test"}}
]}}

User: "Create a tic tac toe game that can run on terminal"
Output:
{{"items": [
  {{"description": "Implement playable terminal Tic Tac Toe game in main.py", "kind": "code"}},
  {{"description": "Write unit tests for main.py in test_main.py", "kind": "test"}}
]}}

User: "What is llama.cpp?"
Output:
{{"items": [{{"description": "Explain what llama.cpp is", "kind": "info"}}]}}

User: "Build a Flask app with a /hello endpoint and tests"
Output:
{{"items": [
  {{"description": "Scaffold Flask project structure", "kind": "code"}},
  {{"description": "Create app.py with /hello route", "kind": "code"}},
  {{"description": "Write pytest for /hello endpoint", "kind": "test"}},
  {{"description": "Run pytest to verify", "kind": "test"}}
]}}

User: "Make it better"
Output:
{{"items": [{{"description": "Ask user what to improve", "kind": "ask_user"}}]}}

User: "Add user authentication with login and logout to the Flask app"
Output:
{{"items": [{{"description": "Implement login, logout, and session handling in auth module", "kind": "complex"}}]}}

User: "Add a helper function is_even to utils.py"
Output:
{{"items": [{{"description": "Add is_even(n) to utils.py", "kind": "code"}}]}}

User: "Fix the bug in calc.py so the test passes"
Output:
{{"items": [{{"description": "Correct calculate(a,b) in calc.py so calculate(2,3) returns 6", "kind": "fix"}}]}}

CRITICAL for fix tasks:
- Fix items must be SPECIFIC about what to change. Not "Fix bug in calc.py"
  but "Correct calculate(a,b) in calc.py so calculate(2,3) returns 6".
- Include: filename + function name + what the correct behavior should be.
- Do NOT generate a separate "Run test" item — the executor runs tests
  automatically after each fix. One fix item is enough.
- NEVER include files the user explicitly told you to ignore/exclude/not touch
  (e.g., "ignore test_utils.py").
{lessons_block}
Now process:
{task}

JSON:"""


