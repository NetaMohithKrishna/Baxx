"""Provider connectivity health check with 5-minute cache."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from urllib.request import Request, urlopen

from .models import ProviderSpec

logger = logging.getLogger(__name__)


CACHE_TTL = 300.0
PROBE_TIMEOUT = 10.0


@dataclass
class HealthReport:
    name: str
    ok: bool
    latency_ms: float
    error: str | None = None
    checked_at: float = 0.0


class HealthChecker:
    def __init__(self, cache_ttl: float = CACHE_TTL):
        self.cache_ttl = cache_ttl
        self._cache: dict[str, HealthReport] = {}

    def _cached(self, name: str) -> HealthReport | None:
        r = self._cache.get(name)
        if r is None:
            return None
        if time.time() - r.checked_at > self.cache_ttl:
            return None
        return r

    def check(self, spec: ProviderSpec) -> HealthReport:
        cached = self._cached(spec.name)
        if cached is not None:
            return cached

        if spec.api_key_env:
            key = os.environ.get(spec.api_key_env)
            if not key:
                report = HealthReport(
                    name=spec.name,
                    ok=False,
                    latency_ms=0.0,
                    error=f"env var {spec.api_key_env} not set",
                    checked_at=time.time(),
                )
                self._cache[spec.name] = report
                return report

        url = spec.base_url.rstrip("/") + "/models"
        headers = {
            "Accept": "application/json",
            # Some cloud APIs (Groq, Cloudflare-fronted) block the
            # default Python-urllib User-Agent with HTTP 403.
            "User-Agent": "Baxx-Health/1.0 (https://github.com/NetaMohithKrishna/Baxx)",
        }
        if spec.api_key_env:
            headers["Authorization"] = f"Bearer {os.environ[spec.api_key_env]}"

        req = Request(url, headers=headers, method="GET")
        start = time.perf_counter()
        try:
            with urlopen(req, timeout=PROBE_TIMEOUT) as resp:
                # just check HTTP status — don't parse JSON body.
                # Providers return wildly different payload sizes;
                # reading a fixed byte count produces truncated JSON
                # on providers with verbose /v1/models listings.
                if resp.status >= 400:
                    raise RuntimeError(f"HTTP {resp.status}")
                # Drain small amount to keep connection clean
                resp.read(64)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            report = HealthReport(
                name=spec.name,
                ok=True,
                latency_ms=elapsed_ms,
                error=None,
                checked_at=time.time(),
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            report = HealthReport(
                name=spec.name,
                ok=False,
                latency_ms=elapsed_ms,
                error=f"{type(exc).__name__}: {str(exc)[:100]}",
                checked_at=time.time(),
            )

        # Do not cache offline failures for local provider for 5 minutes,
        # so on-demand local runtime startup can be recognized immediately.
        if spec.name != "local" or report.ok:
            self._cache[spec.name] = report
        return report

    def invalidate(self, name: str | None = None) -> None:
        if name is None:
            self._cache.clear()
        else:
            self._cache.pop(name, None)
