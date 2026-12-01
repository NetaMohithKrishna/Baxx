from __future__ import annotations

import errno
from copy import deepcopy
import json
import math
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from core.config import BASE_DIR
from .models import IntegrationState, ToolEvidence, ToolRecord


class RegistryLoadError(RuntimeError):
    """Raised when an existing registry cannot be read safely."""


class IntegrationRegistry:
    def __init__(
        self,
        path: str | Path = BASE_DIR / "data" / "integrations" / "registry.json",
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._records: dict[str, ToolRecord] = {}

        with self._file_lock():
            self._load()

    @contextmanager
    def _file_lock(self, timeout: float = 30.0) -> Iterator[None]:
        """Acquire an exclusive cross-process lock on a sidecar file."""
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)

        with self._lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                # Ensure byte zero exists before attempting to lock it.
                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()

                retry_interval = 0.05
                deadline = time.monotonic() + timeout

                while True:
                    lock_file.seek(0)
                    try:
                        msvcrt.locking(
                            lock_file.fileno(),
                            msvcrt.LK_NBLCK,
                            1,
                        )
                        break
                    except OSError as exc:
                        busy_errnos = {
                            errno.EACCES,
                            errno.EAGAIN,
                            errno.EDEADLK,
                        }
                        if (
                            exc.errno not in busy_errnos
                            and getattr(exc, "winerror", None) != 33
                        ):
                            raise

                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(
                                f"Timed out after {timeout:.0f}s waiting "
                                f"for registry lock: {self._lock_path}"
                            ) from exc

                        time.sleep(min(retry_interval, remaining))

                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(
                        lock_file.fileno(),
                        msvcrt.LK_UNLCK,
                        1,
                    )
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _load(self) -> None:
        """Load and validate the registry. Caller must hold _file_lock()."""
        import math

        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self._records = {}
            return
        except OSError as exc:
            raise RegistryLoadError(
                f"Cannot read registry {self.path}: {exc}"
            ) from exc

        try:
            raw = json.loads(raw_text)
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise RegistryLoadError(
                f"Registry JSON is malformed: {self.path}"
            ) from exc

        if not isinstance(raw, dict):
            raise RegistryLoadError(
                f"Registry root must be a JSON object: {self.path}"
            )

        def require_string(value, field: str) -> str:
            if not isinstance(value, str):
                raise ValueError(f"{field} must be a string")
            return value

        def require_count(value, field: str) -> int:
            if type(value) is not int or value < 0:
                raise ValueError(
                    f"{field} must be a non-negative integer"
                )
            return value

        def validate_usage(value, field: str) -> dict[str, int]:
            if not isinstance(value, dict):
                raise ValueError(f"{field} must be an object")

            result = {}
            for key, count in value.items():
                if not isinstance(key, str):
                    raise ValueError(f"{field} keys must be strings")
                result[key] = require_count(count, f"{field}[{key!r}]")
            return result

        records: dict[str, ToolRecord] = {}

        try:
            for name, data in raw.items():
                require_string(name, "record key")

                if not isinstance(data, dict):
                    raise ValueError(
                        f"Record {name!r} must be an object"
                    )

                record_name = require_string(
                    data.get("name", name),
                    f"name for {name!r}",
                )
                if record_name != name:
                    raise ValueError(
                        f"Record name {record_name!r} does not match "
                        f"its key {name!r}"
                    )

                version = require_string(
                    data.get("version", ""),
                    f"version for {name!r}",
                )
                description = require_string(
                    data.get("description", ""),
                    f"description for {name!r}",
                )

                state_value = require_string(
                    data.get("state", IntegrationState.DISCOVERED.value),
                    f"state for {name!r}",
                )
                state = IntegrationState(state_value)

                capabilities = data.get("capabilities", [])
                if (
                    not isinstance(capabilities, list)
                    or not all(isinstance(item, str) for item in capabilities)
                ):
                    raise ValueError(
                        f"Capabilities for {name!r} must be a list of strings"
                    )

                evidence_data = data.get("evidence", {})
                if not isinstance(evidence_data, dict):
                    raise ValueError(
                        f"Evidence for {name!r} must be an object"
                    )

                total_uses = require_count(
                    evidence_data.get("total_uses", 0),
                    f"total_uses for {name!r}",
                )
                successful_uses = require_count(
                    evidence_data.get("successful_uses", 0),
                    f"successful_uses for {name!r}",
                )
                failed_uses = require_count(
                    evidence_data.get("failed_uses", 0),
                    f"failed_uses for {name!r}",
                )

                capability_usage = validate_usage(
                    evidence_data.get("capability_usage", {}),
                    f"capability_usage for {name!r}",
                )
                workflow_usage = validate_usage(
                    evidence_data.get("workflow_usage", {}),
                    f"workflow_usage for {name!r}",
                )

                confidence_value = data.get("confidence", 0.0)
                if (
                    isinstance(confidence_value, bool)
                    or not isinstance(confidence_value, (int, float))
                ):
                    raise ValueError(
                        f"Confidence for {name!r} must be numeric"
                    )

                confidence = float(confidence_value)
                if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                    raise ValueError(
                        f"Confidence for {name!r} must be finite "
                        "and between 0.0 and 1.0"
                    )

                records[name] = ToolRecord(
                    name=record_name,
                    version=version,
                    description=description,
                    state=state,
                    capabilities=list(capabilities),
                    evidence=ToolEvidence(
                        total_uses=total_uses,
                        successful_uses=successful_uses,
                        failed_uses=failed_uses,
                        capability_usage=capability_usage,
                        workflow_usage=workflow_usage,
                    ),
                    confidence=confidence,
                )

        except (TypeError, ValueError, KeyError, OverflowError) as exc:
            raise RegistryLoadError(
                f"Registry contains an invalid record: {self.path}: {exc}"
            ) from exc

        # Update the cache only after the complete file passes validation.
        self._records = records

    def _save(self) -> None:
        """Atomically save the registry. Caller must hold _file_lock()."""
        payload = {
            name: record.to_dict()
            for name, record in self._records.items()
        }
        encoded = json.dumps(payload, indent=2, ensure_ascii=False)

        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=self.path.parent,
        )
        temporary = Path(temporary_name)

        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())

            os.replace(temporary, self.path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def discover(
        self,
        name: str,
        version: str = "",
        description: str = "",
    ) -> ToolRecord:
        with self._file_lock():
            self._load()
            if name not in self._records:
                self._records[name] = ToolRecord(
                    name=name,
                    version=version,
                    description=description,
                )
            self._save()
            return deepcopy(self._records[name])

    def record_usage(
        self,
        name: str,
        capability: str,
        workflow: str,
        success: bool,
    ) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records.get(name)

            if record is None:
                record = ToolRecord(name=name)
                self._records[name] = record

            evidence = record.evidence
            evidence.total_uses += 1

            if success:
                evidence.successful_uses += 1
            else:
                evidence.failed_uses += 1

            evidence.capability_usage[capability] = (
                evidence.capability_usage.get(capability, 0) + 1
            )
            evidence.workflow_usage[workflow] = (
                evidence.workflow_usage.get(workflow, 0) + 1
            )

            if record.state == IntegrationState.DISCOVERED:
                record.state = IntegrationState.EVIDENCE_FOUND

            self._save()
            return deepcopy(record)

    def get(self, name: str) -> ToolRecord | None:
        with self._file_lock():
            self._load()
            record = self._records.get(name)
            return deepcopy(record) if record is not None else None

    def all(self) -> tuple[ToolRecord, ...]:
        with self._file_lock():
            self._load()
            return tuple(deepcopy(record) for record in self._records.values())

    def create_proposal(
        self,
        name: str,
    ) -> dict:
        """Build and persist a proposal from one lock-protected evidence snapshot."""
        with self._file_lock():
            self._load()

            record = self._records.get(name)
            if record is None:
                raise KeyError(f"Unknown tool: {name}")

            allowed_states = {
                IntegrationState.DISCOVERED,
                IntegrationState.EVIDENCE_FOUND,
                IntegrationState.PROPOSED,
                IntegrationState.AWAITING_APPROVAL,
            }
            if record.state not in allowed_states:
                raise ValueError(
                    f"Cannot create a proposal for {name!r} "
                    f"while in state {record.state.value}"
                )

            evidence = record.evidence

            if evidence.total_uses == 0:
                confidence = 0.0
                proposed_capabilities = []
                evidence_data = {
                    "total_uses": 0,
                    "successful_uses": 0,
                    "failed_uses": 0,
                }
                reason = (
                    "No prior usage evidence exists. "
                    "Baxx will not guess how this tool "
                    "should be integrated."
                )
            else:
                usage_score = min(evidence.total_uses / 10.0, 1.0)
                success_rate = (
                    evidence.successful_uses / evidence.total_uses
                )
                capability_score = min(
                    len(evidence.capability_usage) / 3.0,
                    1.0,
                )

                confidence = round(
                    0.45 * usage_score
                    + 0.35 * success_rate
                    + 0.20 * capability_score,
                    2,
                )

                proposed_capabilities = [
                    capability
                    for capability, _count in sorted(
                        evidence.capability_usage.items(),
                        key=lambda item: item[1],
                        reverse=True,
                    )
                ]

                evidence_data = {
                    "total_uses": evidence.total_uses,
                    "successful_uses": evidence.successful_uses,
                    "failed_uses": evidence.failed_uses,
                    "workflows": dict(evidence.workflow_usage),
                    "capability_usage": dict(evidence.capability_usage),
                }
                reason = None

            record.confidence = confidence
            record.state = IntegrationState.AWAITING_APPROVAL
            self._save()

            result = {
                "tool": record.name,
                "state": record.state.value,
                "confidence": confidence,
                "proposed_capabilities": proposed_capabilities,
                "evidence": evidence_data,
                "requires_user_approval": True,
            }

            if reason is not None:
                result["reason"] = reason

            return result

    def approve(
        self,
        name: str,
        capabilities: list[str],
    ) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records.get(name)
            if record is None:
                raise KeyError(f"Unknown tool: {name}")

            if record.state != IntegrationState.AWAITING_APPROVAL:
                raise ValueError(
                    f"Tool {name!r} must have a pending proposal before "
                    f"approval (current state: {record.state.value})"
                )

            if not isinstance(capabilities, list) or not capabilities:
                raise ValueError("At least one capability must be supplied")

            cleaned = []
            for capability in capabilities:
                if not isinstance(capability, str) or not capability.strip():
                    raise ValueError("Capabilities must be non-empty strings")
                cleaned.append(capability.strip())

            record.capabilities = sorted(set(cleaned))
            record.state = IntegrationState.APPROVED
            self._save()
            return deepcopy(record)

    def mark_integrated(self, name: str) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records.get(name)
            if record is None:
                raise KeyError(f"Unknown tool: {name}")

            if record.state != IntegrationState.APPROVED:
                raise ValueError(
                    f"Tool {name!r} must be approved before integration "
                    f"(current state: {record.state.value})"
                )

            record.state = IntegrationState.INTEGRATED
            self._save()
            return deepcopy(record)

    def disable(self, name: str) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records[name]
            record.state = IntegrationState.DISABLED
            self._save()
            return deepcopy(record)

    def remove(self, name: str) -> bool:
        """Completely remove a tool record (used when uninstalling external repo tools)."""
        with self._file_lock():
            self._load()
            if name not in self._records:
                return False
            del self._records[name]
            self._save()
            return True
