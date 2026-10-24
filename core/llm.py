import json
import signal
import time
import urllib.error
import urllib.request

from core.config import (
    LLM_COMPLETION_ENDPOINT,
    CONTEXT_SIZE,
    MAX_TOKENS,
    TEMPERATURE,
    TOP_P,
    TOP_K,
    LLM_TIMEOUT,
)
from core.telemetry import telemetry


class LLMError(Exception):
    """Raised when the local LLM server cannot process a request."""


class LLM:

    def __init__(self):
        self.endpoint = LLM_COMPLETION_ENDPOINT

    def generate(
        self,
        prompt: str,
        telemetry_request=None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:

        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        if telemetry_request is None:
            telemetry_request = telemetry.start_request()

        telemetry_request.llm_calls += 1

        generation_limit = max_tokens or MAX_TOKENS

        payload = {
            "prompt": prompt,
            "n_predict": generation_limit,
            "temperature": (
                temperature if temperature is not None
                else TEMPERATURE
            ),
            "top_p": TOP_P,
            "top_k": TOP_K,
            "cache_prompt": True,
            "n_ctx": CONTEXT_SIZE,
            "stream": False,
            "stop": [
                "User:",
                "user:",
                "Assistant:",
                "assistant:",
                "Baxx:",
                "###",
            ],
        }

        data = json.dumps(payload).encode("utf-8")

        request = urllib.request.Request(
            self.endpoint,
            data=data,
            headers={
                "Content-Type": "application/json",
            },
            method="POST",
        )

        request_start = time.perf_counter()

        class _LLMDeadline(BaseException):
            pass

        def _deadline_handler(signum, frame):
            raise _LLMDeadline()

        _old_handler = signal.signal(signal.SIGALRM, _deadline_handler)
        signal.alarm(int(LLM_TIMEOUT) + 5)

        try:
            try:
                with urllib.request.urlopen(
                    request,
                    timeout=LLM_TIMEOUT,
                ) as response:

                    response_body = response.read().decode("utf-8")
                    status_code = response.status
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, _old_handler)
        except _LLMDeadline:
            telemetry_request.error = "LLM hard deadline exceeded"
            raise LLMError(
                f"The local AI server exceeded the {LLM_TIMEOUT}s hard deadline."
            )

        except urllib.error.URLError as exc:

            if isinstance(exc.reason, TimeoutError):
                telemetry_request.error = (
                    "LLM server timeout"
                )
                raise LLMError(
                    "The local AI server timed out."
                ) from exc

            telemetry_request.error = (
                "LLM server connection failed"
            )

            raise LLMError(
                "Could not connect to the local AI server."
            ) from exc

        except TimeoutError as exc:

            telemetry_request.error = (
                "LLM server timeout"
            )

            raise LLMError(
                "The local AI server timed out."
            ) from exc

        except OSError as exc:

            telemetry_request.error = (
                "LLM HTTP request failed"
            )

            raise LLMError(
                f"LLM request failed: {exc}"
            ) from exc

        request_time = (
            time.perf_counter()
            - request_start
        )

        if status_code != 200:

            telemetry_request.error = (
                f"LLM server returned HTTP {status_code}"
            )

            raise LLMError(
                f"LLM server returned HTTP {status_code}: "
                f"{response_body[:300]}"
            )

        try:
            result = json.loads(
                response_body
            )

        except json.JSONDecodeError as exc:

            telemetry_request.error = (
                "Invalid LLM JSON response"
            )

            raise LLMError(
                "The LLM server returned invalid JSON."
            ) from exc

        content = result.get(
            "content",
            "",
        )

        if not isinstance(content, str):
            content = str(content)

        timings = result.get(
            "timings",
            {},
        )

        prompt_tokens = (
            timings.get("prompt_n")
            or result.get(
                "tokens_evaluated",
                0,
            )
            or 0
        )

        generated_tokens = (
            timings.get("predicted_n")
            or result.get(
                "tokens_predicted",
                0,
            )
            or 0
        )

        prompt_time = timings.get(
            "prompt_ms",
            0.0,
        )

        generation_time = timings.get(
            "predicted_ms",
            0.0,
        )

        telemetry_request.prompt_tokens += int(
            prompt_tokens
        )

        telemetry_request.generated_tokens += int(
            generated_tokens
        )

        telemetry_request.prompt_time_ms += float(
            prompt_time
        )

        telemetry_request.generation_time_ms += float(
            generation_time
        )

        if (
            prompt_time == 0
            and generation_time == 0
        ):
            telemetry_request.generation_time_ms += (
                request_time * 1000
            )

        return content.strip()


def test_llm():

    request = telemetry.start_request()
    request.route = "direct_llm_test"

    llm = LLM()

    print(
        "Connecting to local LLM server..."
    )

    start = time.perf_counter()

    try:

        response = llm.generate(
            "What is the capital of France?",
            telemetry_request=request,
            max_tokens=32,
        )

        elapsed = (
            time.perf_counter()
            - start
        )

        print("\nLLM RESPONSE:")
        print(response)

        print(
            f"\nWall time: {elapsed:.3f} seconds"
        )

    except LLMError as exc:

        print(
            f"\nLLM ERROR: {exc}"
        )

    finally:

        telemetry.finish_request()
        request.print_summary()


if __name__ == "__main__":
    test_llm()
