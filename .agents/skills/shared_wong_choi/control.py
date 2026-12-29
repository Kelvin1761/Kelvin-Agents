"""Durable run-control primitives shared by Wong Choi domain adapters."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping
from uuid import uuid4

from .contracts import Operation, RunIdentity, RunState, TERMINAL_STATES, can_transition


SCHEMA_VERSION = "wong-choi-run-manifest/v1"


AU_MIDDAY = ("au", "morning", "12:00")
AU_MIDDAY_END = time(14)  # next AU afternoon refresh
FORCE_ATTEMPT_CEILING = 20


def last_exit_code(payload: Mapping) -> int | None:
    operations = payload.get("operations")
    if not isinstance(operations, list) or not operations or not isinstance(operations[-1], dict):
        return None
    detail = operations[-1].get("detail")
    code = detail.get("exit_code") if isinstance(detail, dict) else None
    return code if type(code) is int else None


def resumable_midday(payload: Mapping) -> bool:
    if tuple(payload.get(k) for k in ("domain", "mode", "scheduled_slot")) != AU_MIDDAY:
        return False
    code = last_exit_code(payload)
    if payload.get("state") == "partial":
        return code in RetryPolicy().retryable_exit_codes
    if payload.get("state") != "failed" or code != 1:
        return False
    # Older AU mains wrote uncaught TemporaryFailure as failed/1. Require the typed
    # exception in the scheduler's own error list, not a warning or a previous retry.
    source = payload["operations"][-1]["detail"].get("source_payload")
    errors = source.get("errors") if isinstance(source, dict) and source.get("status") == "failed" else None
    return isinstance(errors, list) and bool(errors) and all(
        isinstance(e, dict) and e.get("step") == "morning"
        and str(e.get("message", "")).startswith("TemporaryFailure:") for e in errors)


class ManifestExistsError(RuntimeError):
    """Raised when code tries to overwrite a run attempt's durable record."""


def _timestamp(value: datetime | None = None) -> str:
    stamp = value or datetime.now(timezone.utc)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("run manifest timestamps must be timezone-aware")
    return stamp.isoformat()


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def manifest_path(root: Path, identity: RunIdentity) -> Path:
    """Return a stable, attempt-specific manifest path without touching disk."""
    slot = identity.idempotency_key.rsplit(":", 1)[-1]
    return (
        root
        / identity.domain.value
        / identity.target_date.isoformat()
        / identity.mode.strip().lower()
        / slot
        / f"attempt-{identity.attempt}.json"
    )


@dataclass
class RunManifest:
    """Atomic run record that becomes immutable once the attempt is terminal."""

    path: Path
    payload: dict[str, Any]

    @classmethod
    def create(
        cls,
        path: Path,
        identity: RunIdentity,
        *,
        at: datetime | None = None,
    ) -> "RunManifest":
        if path.exists():
            raise ManifestExistsError(f"run manifest already exists: {path}")
        from .research_liveness import probe_process_start_token

        started_at = _timestamp(at)
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "run_id": identity.run_id,
            "idempotency_key": identity.idempotency_key,
            "domain": identity.domain.value,
            "mode": identity.mode,
            "target_date": identity.target_date.isoformat(),
            "scheduled_slot": identity.scheduled_slot,
            "attempt": identity.attempt,
            "pid": os.getpid(),
            "process_start_token": probe_process_start_token(os.getpid()),
            "state": RunState.READY.value,
            "started_at": started_at,
            "completed_at": None,
            "operations": [],
            "warnings": [],
            "errors": [],
        }
        _atomic_json(path, payload)
        return cls(path=path, payload=payload)

    @classmethod
    def load(cls, path: Path) -> "RunManifest":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported run manifest schema: {payload.get('schema_version')!r}")
        RunState(payload["state"])
        return cls(path=path, payload=payload)

    @property
    def state(self) -> RunState:
        return RunState(self.payload["state"])

    def transition(
        self,
        target: RunState,
        *,
        at: datetime | None = None,
        warning: str | None = None,
        error: str | None = None,
    ) -> None:
        current = self.state
        if not can_transition(current, target):
            raise ValueError(f"invalid run transition: {current.value} -> {target.value}")
        self.payload["state"] = target.value
        if warning:
            self.payload["warnings"].append(warning)
        if error:
            self.payload["errors"].append(error)
        if target in TERMINAL_STATES:
            self.payload["completed_at"] = _timestamp(at)
        _atomic_json(self.path, self.payload)

    def record_operation(
        self,
        operation: Operation,
        status: str,
        *,
        at: datetime | None = None,
        artifacts: tuple[str, ...] = (),
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        if self.state is not RunState.RUNNING:
            raise ValueError("operations may only be recorded while a run is running")
        self.payload["operations"].append(
            {
                "operation": operation.value,
                "status": status,
                "at": _timestamp(at),
                "artifacts": list(artifacts),
                "detail": dict(detail or {}),
            }
        )
        _atomic_json(self.path, self.payload)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    retryable_exit_codes: tuple[int, ...] = (75, 124)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")

    def should_retry(self, *, exit_code: int, attempt: int) -> bool:
        if attempt < 1:
            raise ValueError("attempt must be at least 1")
        return attempt < self.max_attempts and exit_code in self.retryable_exit_codes


def run_lock_path(state_root: Path, identity: RunIdentity) -> Path:
    """One lock per run identity; its owner holds it for the whole run."""
    digest = hashlib.sha256(identity.idempotency_key.encode("utf-8")).hexdigest()
    return state_root / "locks" / f"{digest}.lock"


@contextmanager
def single_run_lock(path: Path) -> Iterator[bool]:
    """Acquire one non-blocking process lock and report whether it succeeded."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        acquired = False
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except BlockingIOError:
            pass
        try:
            yield acquired
        finally:
            if acquired:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
