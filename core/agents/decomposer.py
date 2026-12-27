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


class TaskDecomposer:
    """LLM-backed task → TodoList converter with validation."""

    def __init__(
        self,
        max_tokens: int = 400,
        report_manager=None,
        lessons_store=None,
    ):
        self.max_tokens = max_tokens
        self.report_manager = report_manager
        self.lessons_store = lessons_store
        self._llm = None

    def _get_llm(self):
        if self._llm is None:
            from core.llm import LLM
            self._llm = LLM()
        return self._llm

    def _load_lessons_block(self, task: str, lessons_context: str = "") -> str:
        txt = (lessons_context or "").strip()
        if not txt:
            try:
                from .lessons import CodingLessonsStore
                store = self.lessons_store or CodingLessonsStore(report_manager=self.report_manager)
                txt = store.format_for_prompt(task, limit=3, max_chars=420)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                txt = ""
        return f"\n{txt}\n" if txt else ""

    def decompose(self, task: str, *, lessons_context: str = "") -> TodoList:
        task = (task or "").strip()
        if not task:
            raise ValueError("Task cannot be empty.")
        if len(task) > MAX_TASK_CHARS:
            task = task[:MAX_TASK_CHARS] + " ...(truncated)"

        prompt = _PROMPT_TEMPLATE.format(
            task=task,
            max_items=MAX_ITEMS,
            max_desc=MAX_DESCRIPTION_CHARS,
            lessons_block=self._load_lessons_block(task, lessons_context),
        )

        # Fast single-pass planning by default (~12s saved vs double-sampling);
        # only run second self-consistency pass for long/complex multi-file prompts or if run A fails.
        plan_a = self._run_once(prompt, temperature=0.2)
        needs_second_pass = (
            plan_a is None
            or len(task) > 320
            or bool(re.search(r"\b(?:complex|architecture|multi-file|refactor\s+all)\b", task, re.IGNORECASE))
        )
        plan_b = self._run_once(prompt, temperature=0.7) if needs_second_pass else None

        # Pick: intersection if both valid AND passes guardrails, else whichever is valid, else fallback.
        if plan_a and plan_b:
            combined = self._intersect(plan_a, plan_b)
            if combined and not self._validate_items(combined, task):
                logger.info(
                    "Self-consistency: %d+%d → %d items",
                    len(plan_a), len(plan_b), len(combined),
                )
                items = combined
            else:
                logger.info(
                    "Self-consistency: keeping run A (%d items)",
                    len(plan_a),
                )
                items = plan_a
        elif plan_a:
            items = plan_a
        elif plan_b:
            items = plan_b
        else:
            logger.warning(
                "Both decomposer runs failed; falling back to single-item plan."
            )
            fb = self._fallback(task)
            fb_items = self._ensure_mentioned_files(task, fb.items)
            return TodoList(source_prompt=task, items=fb_items)

        if not items:
            return self._fallback(task)

        items = self._ensure_mentioned_files(task, items)
        return TodoList(source_prompt=task, items=items)

    @staticmethod
    def _extract_excluded_files(task: str) -> set[str]:
        """Return filenames preceded by ignore/exclude/skip/do-not-touch directives in *task*."""
        excluded: set[str] = set()
        for m in re.finditer(
            r"\b(?:ignore|exclude|skip|except|unrelated(?:\s+files?)?(?:\s+like)?|"
            r"without\s+(?:touching|modifying|editing|running)|"
            r"(?:do\s+not|don't)\s+(?:touch|modify|edit|update|run|include))\b.+?(?=[;\n]|\.(?:\s|$)|\)|$)",
            task or "",
            re.IGNORECASE,
        ):
            seg = m.group(0)
            for fm in re.finditer(
                r"\b([A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|sh|html|css))\b",
                seg,
            ):
                fn = fm.group(1).strip()
                excluded.add(fn.lower())
                excluded.add(Path(fn).name.lower())
        return excluded

    @classmethod
    def _filter_excluded_items(cls, task: str, items: list[TodoItem]) -> list[TodoItem]:
        """Drop plan items whose only purpose is touching explicitly ignored/excluded files."""
        excluded = cls._extract_excluded_files(task)
        if not excluded:
            return items
        kept: list[TodoItem] = []
        for it in items:
            it_files = [str(f).lower() for f in (getattr(it, "files", None) or [])]
            desc_files = [
                fm.group(1).lower()
                for fm in re.finditer(
                    r"\b([A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|sh|html|css))\b",
                    it.description or "",
                )
            ]
            all_refs = it_files + desc_files
            if all_refs and all(r in excluded or Path(r).name in excluded for r in all_refs):
                continue
            kept.append(it)
        if not kept:
            return items
        id_map: dict[int, int] = {}
        reindexed: list[TodoItem] = []
        for idx, it in enumerate(kept, start=1):
            id_map[it.id] = idx
        for idx, it in enumerate(kept, start=1):
            deps = [id_map[d] for d in (getattr(it, "depends_on", None) or []) if d in id_map]
            reindexed.append(
                TodoItem(
                    id=idx,
                    description=it.description,
                    kind=it.kind,
                    depends_on=deps,
                    files=[f for f in (getattr(it, "files", None) or []) if f.lower() not in excluded and Path(f).name.lower() not in excluded],
                    contract=getattr(it, "contract", ""),
                )
            )
        return reindexed

    @classmethod
    def _ensure_mentioned_files(cls, task: str, items: list[TodoItem]) -> list[TodoItem]:
        """Ensure explicitly mentioned multi-file targets (e.g. formatter.py + stats_cli.py) are covered."""
        items = cls._filter_excluded_items(task, items)
        excluded = cls._extract_excluded_files(task)
        mentioned: list[str] = []
        seen: set[str] = set()
        for m in re.finditer(
            r"\b([A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|sh|html|css))\b",
            task or "",
        ):
            fn = m.group(1).strip()
            low = fn.lower()
            if low in excluded or Path(fn).name.lower() in excluded:
                continue
            if low not in seen:
                seen.add(low)
                mentioned.append(fn)
        if not mentioned:
            return items

        covered_text = "\n".join(
            f"{it.description} {' '.join(it.files or [])}".lower()
            for it in items
        )
        missing = [fn for fn in mentioned if fn.lower() not in covered_text and Path(fn).name.lower() not in covered_text]
        out = list(items)
        # Ensure explicit "Create/Write <mod>.py ... and tests" prompts have a CODE item creating <mod>.py BEFORE TEST items.
        if any(it.kind == TodoKind.TEST for it in out) and re.search(r"\b(?:create|write|implement|build|add)\b", task or "", re.IGNORECASE):
            src_mentioned = [
                fn for fn in mentioned
                if fn.lower().endswith(".py") and not (Path(fn).name.lower().startswith("test_") or fn.lower().endswith("_test.py"))
            ]
            for src_fn in src_mentioned:
                has_code_for_src = any(
                    it.kind in (TodoKind.CODE, TodoKind.COMPLEX, TodoKind.FIX)
                    and (
                        src_fn.lower() in f"{it.description} {' '.join(it.files or [])}".lower()
                        or Path(src_fn).name.lower() in f"{it.description} {' '.join(it.files or [])}".lower()
                    )
                    for it in out
                )
                if not has_code_for_src and len(out) < MAX_ITEMS:
                    prep_item = TodoItem(
                        id=1,
                        description=f"Create {src_fn} implementing requested CLI/module functionality",
                        kind=TodoKind.CODE,
                        depends_on=[],
                        files=[src_fn],
                    )
                    shifted: list[TodoItem] = [prep_item]
                    for it in out:
                        new_deps = [d + 1 for d in (getattr(it, "depends_on", None) or [])]
                        if it.kind == TodoKind.TEST and 1 not in new_deps:
                            new_deps.append(1)
                        shifted.append(
                            TodoItem(
                                id=it.id + 1,
                                description=it.description,
                                kind=it.kind,
                                depends_on=new_deps,
                                files=list(getattr(it, "files", None) or []),
                                contract=getattr(it, "contract", ""),
                            )
                        )
                    out = shifted
                    if src_fn in missing:
                        missing.remove(src_fn)

        if len(mentioned) >= 2:
            for fn in missing:
                if len(out) >= MAX_ITEMS:
                    break
                prev_id = out[-1].id if out else None
                out.append(
                    TodoItem(
                        id=len(out) + 1,
                        description=f"Update and integrate {fn} as requested in task",
                        kind=TodoKind.CODE,
                        depends_on=[prev_id] if prev_id else [],
                        files=[fn],
                    )
                )
        return out

    # ------------------------------------------------------------------

    def _run_once(
        self,
        prompt: str,
        temperature: float,
    ) -> list[TodoItem] | None:
        """One decomposer attempt. Returns validated items or None."""
        try:
            raw = self._get_llm().generate(
                prompt,
                max_tokens=self.max_tokens,
                temperature=temperature,
            )
        except Exception as exc:
            logger.debug("LLM call failed: %s", exc)
            return None

        parsed = self._parse_json(raw)
        if parsed is None:
            logger.debug("JSON parse failed for raw=%r", raw[:200])
            return None

        items = self._build_items(parsed)
        if not items:
            return None

        errors = self._validate_items(items, prompt)
        if errors:
            logger.info("Plan rejected by guardrails: %s", errors[:3])
            return None

        return items

    @staticmethod
    def _parse_json(text: str) -> list | None:
        if not text:
            return None

        text = text.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```\s*$", "", text)

        # Find first balanced JSON object
        start = text.find("{")
        if start == -1:
            return None

        depth = 0
        end = -1
        for i in range(start, len(text)):
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break

        if end == -1:
            return None

        try:
            obj = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None

        if not isinstance(obj, dict):
            return None
        items = obj.get("items")
        if not isinstance(items, list):
            return None
        return items

    @staticmethod
    def _build_items(parsed: list) -> list[TodoItem]:
        items: list[TodoItem] = []
        for idx, entry in enumerate(parsed):
            if not isinstance(entry, dict):
                continue
            desc = str(entry.get("description", "")).strip()
            kind_str = str(entry.get("kind", "code")).strip().lower()
            if not desc:
                continue
            try:
                kind = TodoKind(kind_str)
            except ValueError:
                kind = TodoKind.CODE
            cur_id = len(items) + 1
            raw_deps = entry.get("depends_on") if isinstance(entry.get("depends_on"), list) else []
            deps = []
            for d in raw_deps:
                try:
                    di = int(d)
                except (TypeError, ValueError):
                    continue
                if 1 <= di < cur_id and di not in deps:
                    deps.append(di)
            raw_files = entry.get("files") if isinstance(entry.get("files"), list) else []
            files = [str(f).strip() for f in raw_files if str(f).strip()][:8]
            contract = str(entry.get("contract") or "").strip()[:300]
            items.append(TodoItem(
                id=cur_id,
                description=desc[:MAX_DESCRIPTION_CHARS],
                kind=kind,
                depends_on=deps,
                files=files,
                contract=contract,
            ))
            if len(items) >= MAX_ITEMS:
                break
        return items

    @staticmethod
    def _validate_items(items: list[TodoItem], prompt: str) -> list[str]:
        errors: list[str] = []

        if not items:
            return ["empty plan"]

        if len(items) > MAX_ITEMS:
            errors.append(f"too many items ({len(items)} > {MAX_ITEMS})")

        has_code_or_fix = False
        has_test = False

        for item in items:
            desc = item.description.strip()

            if not desc:
                errors.append(f"task {item.id}: empty description")
                continue

            if len(desc) > MAX_DESCRIPTION_CHARS + 20:
                errors.append(
                    f"task {item.id}: description too long ({len(desc)} chars)"
                )

            if item.kind.value not in _VALID_KINDS:
                errors.append(f"task {item.id}: invalid kind {item.kind.value!r}")

            # Destructive check: delete/remove/wipe/drop only allowed on ask_user
            lower = desc.lower()
            if any(w in lower for w in _DESTRUCTIVE_WORDS):
                if item.kind not in (TodoKind.ASK_USER,):
                    errors.append(
                        f"task {item.id}: destructive verb in {item.kind.value!r} "
                        f"(move to ask_user)"
                    )

            if item.kind in (TodoKind.CODE, TodoKind.FIX):
                has_code_or_fix = True
            elif item.kind == TodoKind.TEST:
                has_test = True

        # Sanity: don't allow a test-only plan with no code to test
        if has_test and not has_code_or_fix:
            # Only an error if the prompt suggests creating new app code (not explicitly asking for tests)
            lower_prompt = prompt.lower()
            asks_for_tests = bool(
                any(t in lower_prompt for t in ("unit test", "pytest", "unittest", "test case", "tests for", "test for"))
            )
            if not asks_for_tests and any(w in lower_prompt for w in ("add ", "create ", "build ", "write ")):
                errors.append("test-only plan with no code item")

        return errors

    @staticmethod
    def _intersect(
        plan_a: list[TodoItem],
        plan_b: list[TodoItem],
    ) -> list[TodoItem]:
        """Tasks that appear in both plans, preserving run-A order."""

        def _norm(text: str) -> str:
            return " ".join(text.lower().split())

        b_set = {_norm(i.description) for i in plan_b}

        intersection = []
        for item in plan_a:
            if _norm(item.description) in b_set:
                intersection.append(item)

        # Require at least half overlap to consider it a real consensus
        if len(intersection) < max(1, min(len(plan_a), len(plan_b)) // 2):
            return []

        # Renumber
        for idx, item in enumerate(intersection, start=1):
            item.id = idx
        return intersection

    @staticmethod
    def _fallback(task: str) -> TodoList:
        lowered = task.lower().strip()
        looks_question = (
            lowered.endswith("?")
            or lowered.startswith((
                "what", "who", "when", "where", "why", "how",
                "is ", "are ", "can ", "does ", "do ",
            ))
        )
        kind = TodoKind.INFO if looks_question else TodoKind.CODE
        return TodoList(
            source_prompt=task,
            items=[TodoItem(
                id=1,
                description=task[:MAX_DESCRIPTION_CHARS],
                kind=kind,
            )],
        )
