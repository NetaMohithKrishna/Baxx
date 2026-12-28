"""Provider-chain and OpenAI-compatible chat completion mixin for LLM."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from core.config import LLM_TIMEOUT, MAX_TOKENS, TEMPERATURE
from core.telemetry import telemetry

logger = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class _LLMChatMixin:
    def _generate_chain(
        self,
        prompt: str,
        chain_name: str,
        telemetry_request,
        max_tokens: int | None,
        temperature: float | None,
    ) -> str:
        resolver = self._get_resolver()
        resolution = resolver.resolve(chain_name)

        if not resolution:
            raise LLMError(
                f"No usable candidates in chain {chain_name!r}. "
                + "; ".join(
                    f"{r.provider_name}:{r.model_id} ({r.reason})"
                    for r in resolution.rejections[:3]
                )
            )

        last_error = None
        for idx, entry in enumerate(resolution.entries, 1):
            try:
                result = self._chat_completion(
                    base_url=entry.provider.base_url,
                    model_id=entry.model.id,
                    api_key_env=entry.provider.api_key_env,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    telemetry_request=telemetry_request,
                    provider_name=entry.provider.name,
                )
                try:
                    resolver.quota.record(entry.provider.name)
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                    logger.debug("Fallback skipped in core/llm.py: %s", exc)
                return result
            except Exception as exc:
                last_error = exc
                continue

        raise LLMError(
            f"All {len(resolution.entries)} chain candidates for "
            f"{chain_name!r} failed. Last: {type(last_error).__name__}: "
            f"{str(last_error)[:150]}"
        )

    def _chat_completion(
        self,
        base_url: str,
        model_id: str,
        api_key_env: str | None,
        prompt: str,
        max_tokens: int | None,
        temperature: float | None,
        telemetry_request,
        provider_name: str | None = None,
    ) -> str:
        import urllib.request
        import urllib.error

        url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key_env:
            key = os.environ.get(api_key_env)
            if not key:
                raise LLMError(f"env var {api_key_env} not set")
            headers["Authorization"] = f"Bearer {key}"

        payload = {
            "model": model_id,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens or MAX_TOKENS,
            "temperature": (
                temperature if temperature is not None
                else TEMPERATURE
            ),
            "stream": False,
        }

        if telemetry_request is None:
            telemetry_request = telemetry.get_current()

        if telemetry_request is not None:
            telemetry_request.llm_calls += 1
            ai_mode = "cloud" if api_key_env else "local"
            prov = provider_name or ("cloud-api" if api_key_env else "local-llama.cpp")
            telemetry_request.record_ai_usage(ai_mode, prov, model_id)

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers=headers, method="POST",
        )

        import time as _time
        start = _time.perf_counter()
        try:
            with urllib.request.urlopen(
                req, timeout=LLM_TIMEOUT,
            ) as response:
                body = response.read().decode("utf-8")
                status = response.status
        except urllib.error.URLError as exc:
            raise LLMError(
                f"chain call to {model_id} failed: {exc.reason}"
            ) from exc
        except Exception as exc:
            raise LLMError(
                f"chain call to {model_id} failed: {exc}"
            ) from exc

        if status >= 400:
            raise LLMError(
                f"chain call to {model_id} HTTP {status}: "
                f"{body[:200]}"
            )

        try:
            result = json.loads(body)
        except json.JSONDecodeError as exc:
            raise LLMError(
                f"chain call to {model_id} returned invalid JSON"
            ) from exc

        choices = result.get("choices") or []
        if not choices:
            raise LLMError(
                f"chain call to {model_id} returned no choices"
            )

        content = choices[0].get("message", {}).get("content", "")
        if not isinstance(content, str):
            content = str(content)

        usage = result.get("usage") or {}
        elapsed_ms = (_time.perf_counter() - start) * 1000.0
        if telemetry_request is not None:
            telemetry_request.prompt_tokens += int(
                usage.get("prompt_tokens", 0) or 0
            )
            telemetry_request.generated_tokens += int(
                usage.get("completion_tokens", 0) or 0
            )
            if usage.get("prompt_tokens") or usage.get("completion_tokens"):
                telemetry_request.generation_time_ms += elapsed_ms

        return content.strip()

