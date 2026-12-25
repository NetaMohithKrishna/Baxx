"""Persistent RPM/RPD quota tracking per provider."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


from core.paths import QUOTA_FILE

DEFAULT_PATH = QUOTA_FILE


@dataclass
class ProviderQuota:
    name: str
    rpm_calls: list[float] = field(default_factory=list)
    rpd_count: int = 0
    rpd_window_start: float = 0.0
    last_call_ts: float = 0.0

    def _day_key(self, ts: float) -> float:
        return ts - (ts % 86400)

    def _reset_if_new_day(self, now: float) -> None:
        day_key = self._day_key(now)
        if day_key > self.rpd_window_start:
            self.rpd_window_start = day_key
            self.rpd_count = 0

    def _prune_minute_window(self, now: float) -> None:
        cutoff = now - 60.0
        self.rpm_calls = [t for t in self.rpm_calls if t > cutoff]

    def can_call(self, rpm: int, rpd: int, now: float | None = None) -> tuple[bool, str]:
        now = now if now is not None else time.time()
        self._reset_if_new_day(now)
        self._prune_minute_window(now)

        if rpd > 0 and self.rpd_count >= rpd:
            return False, f"rpd_exhausted ({self.rpd_count}/{rpd})"
        if rpm > 0 and len(self.rpm_calls) >= rpm:
            return False, f"rpm_exhausted ({len(self.rpm_calls)}/{rpm})"
        return True, "ok"

    def record(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        self._reset_if_new_day(now)
        self._prune_minute_window(now)
        self.rpm_calls.append(now)
        self.rpd_count += 1
        self.last_call_ts = now

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "rpm_calls": self.rpm_calls,
            "rpd_count": self.rpd_count,
            "rpd_window_start": self.rpd_window_start,
            "last_call_ts": self.last_call_ts,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ProviderQuota":
        return cls(
            name=str(data["name"]),
            rpm_calls=list(data.get("rpm_calls", [])),
            rpd_count=int(data.get("rpd_count", 0)),
            rpd_window_start=float(data.get("rpd_window_start", 0.0)),
            last_call_ts=float(data.get("last_call_ts", 0.0)),
        )


class QuotaTracker:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self._quotas: dict[str, ProviderQuota] = {}
        self._load()

    def _load(self) -> None:
        self._quotas.clear()
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for name, entry in (data.get("quotas") or {}).items():
            entry.setdefault("name", name)
            try:
                self._quotas[name] = ProviderQuota.from_dict(entry)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                continue

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "quotas": {
                name: q.to_dict() for name, q in self._quotas.items()
            },
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def _get(self, name: str) -> ProviderQuota:
        if name not in self._quotas:
            self._quotas[name] = ProviderQuota(name=name)
        return self._quotas[name]

    def can_call(self, name: str, rpm: int, rpd: int) -> tuple[bool, str]:
        return self._get(name).can_call(rpm, rpd)

    def record(self, name: str) -> None:
        self._get(name).record()
        self._save()

    def status(self, name: str) -> dict:
        q = self._get(name)
        now = time.time()
        q._reset_if_new_day(now)
        q._prune_minute_window(now)
        return {
            "name": name,
            "rpm_calls": len(q.rpm_calls),
            "rpd_count": q.rpd_count,
            "last_call_ts": q.last_call_ts,
        }

    def reset(self, name: str) -> None:
        self._quotas[name] = ProviderQuota(name=name)
        self._save()
