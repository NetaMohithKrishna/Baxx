from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .aider_backend import AiderBackend
from .base import AgentResult
from .miniswe_backend import MiniSWEBackend
from .test_runner import TestResult, TestRunner


@dataclass(slots=True)
class AgentLoopConfig:
    max_iterations: int = 4

    total_timeout: int = 900

    aider_timeout: int = 240
    review_timeout: int = 240
    test_timeout: int = 60

    stop_on_test_timeout: bool = True


@dataclass(slots=True)
class AgentLoopResult:
    ok: bool
    iterations: int
    elapsed_seconds: float
    final_test: TestResult | None = None
    history: list[dict] = field(
        default_factory=list
    )
    error: str | None = None


class CodingFeedbackLoop:
    """
    Baxx coding loop:

        Aider
          ↓
        Test
          ↓
        pass? ── yes ──> DONE
          │
          no
          ↓
      mini-SWE review
          ↓
        Aider repair
          ↓
        Test
          ↓
        repeat

    There is a hard global timeout and a maximum
    number of repair iterations.
    """

    def __init__(
        self,
        workspace: str | Path,
        config: AgentLoopConfig | None = None,
    ) -> None:
        self.workspace = str(
            Path(workspace).resolve()
        )

        self.config = (
            config
            or AgentLoopConfig()
        )

        self.aider = AiderBackend()
        self.reviewer = MiniSWEBackend()
        self.tester = TestRunner(
            default_timeout=(
                self.config.test_timeout
            )
        )

    def _remaining(
        self,
        deadline: float,
    ) -> int:
        return max(
            1,
            int(
                deadline
                - time.monotonic()
            ),
        )

    def _run_test(
        self,
        test_command: str,
        deadline: float,
    ) -> TestResult:
        return self.tester.run(
            command=test_command,
            cwd=self.workspace,
            timeout=min(
                self.config.test_timeout,
                self._remaining(deadline),
            ),
        )

    def _repair_prompt(
        self,
        original_task: str,
        review: str,
        test: TestResult,
    ) -> str:
        return f"""
You are repairing an implementation inside Baxx.

Original task:
{original_task}

The previous implementation was tested and FAILED.

TEST COMMAND:
{test.command}

TEST OUTPUT:
{test.output[-12000:]}

A separate mini-SWE reviewer inspected the failure and produced:

--- REVIEW ---
{review[-12000:]}
--- END REVIEW ---

Fix the implementation in the current workspace.

Rules:
1. Make the smallest correct change.
2. Do not remove working functionality.
3. Do not modify unrelated files.
4. Run or reason about the provided test after making changes.
5. Continue until the implementation should pass the test.
6. Do not merely explain the fix; APPLY the fix.

This is a repair iteration.
""".strip()

    def run(
        self,
        task: str,
        test_command: str,
    ) -> AgentLoopResult:
        started = time.monotonic()

        deadline = (
            started
            + self.config.total_timeout
        )

        history: list[dict] = []
        last_test: TestResult | None = None

        if not self.aider.available():
            return AgentLoopResult(
                ok=False,
                iterations=0,
                elapsed_seconds=0.0,
                error="Aider is unavailable.",
            )

        if not self.reviewer.available():
            return AgentLoopResult(
                ok=False,
                iterations=0,
                elapsed_seconds=0.0,
                error="mini-SWE-agent is unavailable.",
            )

        # --------------------------------------------------
        # Initial implementation
        # --------------------------------------------------

        initial = self.aider.run(
            task=task,
            cwd=self.workspace,
            timeout=min(
                self.config.aider_timeout,
                self._remaining(deadline),
            ),
        )

        history.append(
            {
                "stage": "aider_initial",
                "result": initial.to_dict(),
            }
        )

        if not initial.ok:
            return AgentLoopResult(
                ok=False,
                iterations=0,
                elapsed_seconds=(
                    time.monotonic()
                    - started
                ),
                history=history,
                error=initial.error
                or "Initial Aider run failed.",
            )

        # --------------------------------------------------
        # Repair loop
        # --------------------------------------------------

        for iteration in range(
            1,
            self.config.max_iterations + 1,
        ):
            if time.monotonic() >= deadline:
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration - 1,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    history=history,
                    error=(
                        "Global coding-agent timeout "
                        "was exceeded."
                    ),
                )

            test = self._run_test(
                test_command,
                deadline,
            )
            last_test = test

            history.append(
                {
                    "stage": f"test_{iteration}",
                    "result": {
                        "passed": test.passed,
                        "command": test.command,
                        "output": test.output,
                        "returncode": test.returncode,
                        "timed_out": test.timed_out,
                    },
                }
            )

            # ----------------------------------------------
            # SUCCESS
            # ----------------------------------------------

            if test.passed:
                return AgentLoopResult(
                    ok=True,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                )

            # ----------------------------------------------
            # TEST TIMEOUT
            # ----------------------------------------------

            if (
                test.timed_out
                and self.config.stop_on_test_timeout
            ):
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                    error=(
                        "Test command exceeded its "
                        "timeout; repair loop stopped."
                    ),
                )

            # ----------------------------------------------
            # REVIEW
            # ----------------------------------------------

            if self.reviewer.available():
                review = self.reviewer.review(
                    task=task,
                    cwd=self.workspace,
                    test_output=(
                        test.output[-12000:]
                    ),
                    timeout=min(
                        self.config.review_timeout,
                        self._remaining(deadline),
                    ),
                )
            else:
                review = AgentResult(
                    ok=True,
                    agent="diagnostic_fallback",
                    task=task,
                    output=(
                        "Mini-SWE reviewer not installed; providing direct test failure diagnostics:\n"
                        f"{test.output[-8000:]}"
                    ),
                )

            history.append(
                {
                    "stage": f"review_{iteration}",
                    "result": review.to_dict(),
                }
            )

            if not review.ok:
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                    error=(
                        review.error
                        or "mini-SWE review failed."
                    ),
                )

            # ----------------------------------------------
            # AIDER REPAIR
            # ----------------------------------------------

            repair_task = self._repair_prompt(
                original_task=task,
                review=review.output,
                test=test,
            )

            repair = self.aider.run(
                task=repair_task,
                cwd=self.workspace,
                timeout=min(
                    self.config.aider_timeout,
                    self._remaining(deadline),
                ),
            )

            history.append(
                {
                    "stage": f"aider_repair_{iteration}",
                    "result": repair.to_dict(),
                }
            )

            if not repair.ok:
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                    error=(
                        repair.error
                        or "Aider repair failed."
                    ),
                )

        # --------------------------------------------------
        # FINAL REPAIR VERIFICATION
        # --------------------------------------------------

        # The loop tests before each repair. Verify the last
        # successful repair before reporting that iterations
        # were exhausted.
        if (
            history
            and history[-1].get("stage", "").startswith(
                "aider_repair_"
            )
        ):
            if time.monotonic() >= deadline:
                return AgentLoopResult(
                    ok=False,
                    iterations=self.config.max_iterations,
                    elapsed_seconds=(
                        time.monotonic() - started
                    ),
                    final_test=last_test,
                    history=history,
                    error=(
                        "Global coding-agent timeout "
                        "was exceeded before final verification."
                    ),
                )

            verification = self._run_test(
                test_command,
                deadline,
            )
            last_test = verification

            history.append(
                {
                    "stage": "test_final_verification",
                    "result": {
                        "passed": verification.passed,
                        "command": verification.command,
                        "output": verification.output,
                        "returncode": verification.returncode,
                        "timed_out": verification.timed_out,
                    },
                }
            )

            if verification.passed:
                return AgentLoopResult(
                    ok=True,
                    iterations=self.config.max_iterations,
                    elapsed_seconds=(
                        time.monotonic() - started
                    ),
                    final_test=verification,
                    history=history,
                )

            if (
                verification.timed_out
                and self.config.stop_on_test_timeout
            ):
                return AgentLoopResult(
                    ok=False,
                    iterations=self.config.max_iterations,
                    elapsed_seconds=(
                        time.monotonic() - started
                    ),
                    final_test=verification,
                    history=history,
                    error=(
                        "Final verification test exceeded "
                        "its timeout; repair loop stopped."
                    ),
                )

        # --------------------------------------------------
        # MAX ITERATIONS
        # --------------------------------------------------

        return AgentLoopResult(
            ok=False,
            iterations=self.config.max_iterations,
            elapsed_seconds=(
                time.monotonic()
                - started
            ),
            final_test=last_test,
            history=history,
            error=(
                "Maximum coding repair iterations "
                "were reached without a passing test."
            ),
        )
