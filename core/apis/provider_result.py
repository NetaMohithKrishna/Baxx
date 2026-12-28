"""Explicit 3-state contract for external API, geocoding, and search providers.

Distinguishes three fundamentally different outcomes so callers never confuse
a network/schema/rate-limit failure with a genuinely empty result:
  - FOUND: provider returned verified payload items
  - EMPTY_CONFIRMED: provider answered cleanly (ok=True) with an explicit empty result set
  - UNAVAILABLE: network error, timeout, ToolGate deny, rate limit, or unexpected schema
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class ProviderStatus(str, Enum):
    FOUND = "found"
    EMPTY_CONFIRMED = "empty_confirmed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class ProviderResult:
    status: ProviderStatus
    provider: str
    data: Any = None
    reason: str = ""
    http_status: int | None = None

    @property
    def is_found(self) -> bool:
        return self.status is ProviderStatus.FOUND

    @property
    def is_empty_confirmed(self) -> bool:
        return self.status is ProviderStatus.EMPTY_CONFIRMED

    @property
    def is_unavailable(self) -> bool:
        return self.status is ProviderStatus.UNAVAILABLE


def classify_json_response(
    provider: str,
    resp: Any,
    *,
    results_key: str = "results",
) -> ProviderResult:
    """Classify a `_call_json()` response dict into the 3-state ProviderResult contract."""
    if not isinstance(resp, dict):
        return ProviderResult(
            status=ProviderStatus.UNAVAILABLE,
            provider=provider,
            reason="invalid_response_type",
        )
    http_status = resp.get("status") if isinstance(resp.get("status"), int) else None
    if resp.get("ok") is False:
        return ProviderResult(
            status=ProviderStatus.UNAVAILABLE,
            provider=provider,
            reason=str(resp.get("error") or resp.get("code") or "request_failed"),
            http_status=http_status,
        )
    data = resp.get("data")
    if not isinstance(data, dict):
        return ProviderResult(
            status=ProviderStatus.UNAVAILABLE,
            provider=provider,
            reason="missing_data_object",
            http_status=http_status,
        )
    if resp.get("ok") is not None and resp.get("ok") is not True:
        return ProviderResult(
            status=ProviderStatus.UNAVAILABLE,
            provider=provider,
            reason="invalid_ok_flag",
            http_status=http_status,
        )
    if results_key not in data:
        # Open-Meteo omits 'results' key on genuine 0-hit geocoding responses
        # only when it also didn't return an 'error' field.
        if data.get("error"):
            return ProviderResult(
                status=ProviderStatus.UNAVAILABLE,
                provider=provider,
                reason=str(data.get("reason") or "provider_error"),
                http_status=http_status,
            )
        if "generationtime_ms" in data:
            return ProviderResult(
                status=ProviderStatus.EMPTY_CONFIRMED,
                provider=provider,
                data=[],
                http_status=http_status,
            )
        return ProviderResult(
            status=ProviderStatus.UNAVAILABLE,
            provider=provider,
            reason=f"missing_key:{results_key}",
            http_status=http_status,
        )
    items = data.get(results_key)
    if not isinstance(items, list):
        return ProviderResult(
            status=ProviderStatus.UNAVAILABLE,
            provider=provider,
            reason=f"invalid_key_type:{results_key}",
            http_status=http_status,
        )
    if not items:
        return ProviderResult(
            status=ProviderStatus.EMPTY_CONFIRMED,
            provider=provider,
            data=[],
            http_status=http_status,
        )
    return ProviderResult(
        status=ProviderStatus.FOUND,
        provider=provider,
        data=items,
        http_status=http_status,
    )
