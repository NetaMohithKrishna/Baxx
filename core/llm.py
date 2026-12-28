from core.output import emit
import logging

logger = logging.getLogger(__name__)
import json
import os
import signal
import threading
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


from core.llm_chat import LLMError, _LLMChatMixin  # noqa: F401


from core.llm_format import _format_chatml_if_raw


class LLM(_LLMChatMixin):

    def __init__(self, chain: str | None = None):
        self.endpoint = LLM_COMPLETION_ENDPOINT
        self.chain = chain
        self._resolver = None

    def _get_resolver(self):
        if self._resolver is None:
            from core.providers import (
                ProviderRegistry, ChainManager, ChainResolver,
                QuotaTracker, HealthChecker,
            )
            self._resolver = ChainResolver(
                registry=ProviderRegistry(),
                chains=ChainManager(),
                quota=QuotaTracker(),
                health=HealthChecker(),
            )
        return self._resolver

    @staticmethod
    def _build_completion_payload(
        prompt: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        stream: bool = False,
        grammar: str | None = None,
    ) -> dict:
        payload = {
            "prompt": _format_chatml_if_raw(prompt),
            "n_predict": max_tokens or MAX_TOKENS,
            "temperature": temperature if temperature is not None else TEMPERATURE,
            "top_p": TOP_P,
            "top_k": TOP_K,
            "repeat_penalty": 1.15,
            "cache_prompt": True,
            "n_ctx": CONTEXT_SIZE,
            "stream": stream,
            "stop": [
                "<|im_end|>",
                "<|endoftext|>",
                "<|im_start|>",
            ],
        }
        if grammar:
            payload["grammar"] = grammar
        return payload

    def generate(
        self,
        prompt: str,
        telemetry_request=None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        chain: str | None = None,
    ) -> str:

        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        active_chain = chain or self.chain
        if active_chain:
            return self._generate_chain(
                prompt=prompt,
                chain_name=active_chain,
                telemetry_request=telemetry_request,
                max_tokens=max_tokens,
                temperature=temperature,
            )

        if telemetry_request is None:
            telemetry_request = telemetry.get_current() or telemetry.start_request()

        telemetry_request.llm_calls += 1
        telemetry_request.record_ai_usage("local", "local-llama.cpp", "baxx-local-qwen2.5-7b")

        payload = self._build_completion_payload(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=False,
        )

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

        use_alarm = (
            hasattr(signal, "SIGALRM")
            and threading.current_thread() is threading.main_thread()
        )
        _old_handler = None
        if use_alarm:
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
                if use_alarm:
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

    def generate_stream(
        self,
        prompt: str,
        telemetry_request=None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        chain: str | None = None,
    ):
        """Yield incremental text chunks from the local llama-server SSE stream."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        active_chain = chain or self.chain
        if active_chain:
            yield self._generate_chain(
                prompt=prompt,
                chain_name=active_chain,
                telemetry_request=telemetry_request,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            return

        if telemetry_request is None:
            telemetry_request = telemetry.get_current() or telemetry.start_request()

        telemetry_request.llm_calls += 1
        telemetry_request.record_ai_usage("local", "local-llama.cpp", "baxx-local-qwen2.5-7b")

        payload = self._build_completion_payload(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
        )
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
            method="POST",
        )
        req_start = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as response:
                if response.status != 200:
                    raise LLMError(f"LLM server returned HTTP {response.status}")
                for raw_line in response:
                    if (time.perf_counter() - req_start) > (LLM_TIMEOUT + 10):
                        raise LLMError(f"The local AI server exceeded the {LLM_TIMEOUT}s stream deadline.")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk_obj = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    piece = chunk_obj.get("content")
                    if piece:
                        yield str(piece)
                    timings = chunk_obj.get("timings")
                    if isinstance(timings, dict):
                        telemetry_request.prompt_tokens += int(
                            chunk_obj.get("tokens_evaluated")
                            or timings.get("prompt_n", 0)
                            or 0
                        )
                        telemetry_request.generated_tokens += int(
                            chunk_obj.get("tokens_predicted")
                            or timings.get("predicted_n", 0)
                            or 0
                        )
                        telemetry_request.prompt_time_ms += float(timings.get("prompt_ms", 0.0) or 0.0)
                        telemetry_request.generation_time_ms += float(timings.get("predicted_ms", 0.0) or 0.0)
                    if chunk_obj.get("stop"):
                        break
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                telemetry_request.error = "LLM server timeout"
                raise LLMError("The local AI server timed out.") from exc
            telemetry_request.error = "LLM server connection failed"
            raise LLMError("Could not connect to the local AI server.") from exc
        except TimeoutError as exc:
            telemetry_request.error = "LLM server timeout"
            raise LLMError("The local AI server timed out.") from exc
        except OSError as exc:
            telemetry_request.error = "LLM HTTP request failed"
            raise LLMError(f"LLM request failed: {exc}") from exc


def test_llm():

    request = telemetry.start_request()
    request.route = "direct_llm_test"

    llm = LLM()

    emit(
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

        emit("\nLLM RESPONSE:")
        emit(response)

        emit(
            f"\nWall time: {elapsed:.3f} seconds"
        )

    except LLMError as exc:

        emit(
            f"\nLLM ERROR: {exc}"
        )

    finally:

        telemetry.finish_request()
        request.print_summary()


if __name__ == "__main__":
    test_llm()
