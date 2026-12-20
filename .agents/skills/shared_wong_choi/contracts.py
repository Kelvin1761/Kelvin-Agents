"""Engine-neutral contracts for the Wong Choi automation control plane."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from pathlib import PurePosixPath
from typing import Any, Mapping, Protocol, runtime_checkable
from urllib.parse import quote


class Domain(str, Enum):
    AU = "au"
    HKJC = "hkjc"
    TENNIS = "tennis"
    NBA = "nba"


class Operation(str, Enum):
    DISCOVER = "discover"
    PREDICT = "predict"
    VALIDATE = "validate"
    PUBLISH = "publish"
    SETTLE = "settle"
    HEALTH = "health"
    NOTIFY = "notify"
    CALENDAR_STATE = "calendar_state"
    RECOVER = "recover"


class CapabilityReadiness(str, Enum):
    IMPLEMENTED = "implemented"
    PARTIAL = "partial"
    DEFERRED_LIVE_GATE = "deferred_live_gate"


class RunState(str, Enum):
    DORMANT = "dormant"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    BLOCKED = "blocked"


TERMINAL_STATES = frozenset(
    {
        RunState.DORMANT,
        RunState.SUCCEEDED,
        RunState.PARTIAL,
        RunState.FAILED,
        RunState.BLOCKED,
    }
)

_ALLOWED_TRANSITIONS = {
    RunState.READY: frozenset(
        {RunState.RUNNING, RunState.DORMANT, RunState.BLOCKED}
    ),
    RunState.RUNNING: frozenset(
        {
            RunState.DORMANT,
            RunState.SUCCEEDED,
            RunState.PARTIAL,
            RunState.FAILED,
            RunState.BLOCKED,
        }
    ),
}

_STATUS_ALIASES = {
    "already_archived": RunState.SUCCEEDED,
    "archive_skipped": RunState.PARTIAL,
    "archived": RunState.SUCCEEDED,
    "blocked": RunState.BLOCKED,
    "complete": RunState.SUCCEEDED,
    "degraded": RunState.PARTIAL,
    "dormant": RunState.DORMANT,
    "error": RunState.FAILED,
    "failed": RunState.FAILED,
    "interrupted": RunState.FAILED,
    "missing_prediction": RunState.FAILED,
    "no_prediction": RunState.DORMANT,
    "not_due": RunState.DORMANT,
    "ok": RunState.SUCCEEDED,
    "partial": RunState.PARTIAL,
    "ready": RunState.READY,
    "running": RunState.RUNNING,
    "shadow_complete": RunState.SUCCEEDED,
    "skipped_locked": RunState.BLOCKED,
    "warmup_retry_cutoff": RunState.BLOCKED,
    "succeeded": RunState.SUCCEEDED,
    "success": RunState.SUCCEEDED,
    "temporary_failure": RunState.PARTIAL,
    "unchanged": RunState.SUCCEEDED,
    "updated": RunState.SUCCEEDED,
    "warmup_complete": RunState.SUCCEEDED,
}


def can_transition(current: RunState, target: RunState) -> bool:
    """Return whether one run attempt may move between two canonical states."""
    return target in _ALLOWED_TRANSITIONS.get(current, frozenset())


def normalize_run_state(status: str) -> RunState:
    """Map an adapter's explicit status to the canonical lifecycle vocabulary.

    Unknown values fail closed.  Adapters must make a deliberate mapping rather
    than letting a new domain status silently look successful.
    """
    key = status.strip().lower().replace("-", "_").replace(" ", "_")
    try:
        return _STATUS_ALIASES[key]
    except KeyError as exc:
        raise ValueError(f"unknown Wong Choi run status: {status!r}") from exc


# 一個 run 俾 adapter 殺死之前可以跑幾耐。2026-08-26 之前呢個數字係
# `command_adapter` 入面一個寫死嘅 7200，四條 domain 共用 —— 而 AU 晚更本身就係
# 設計成通宵跑（22:00 開工，等冷卻窗，直到早更 10:00）。實測 08-20 至 08-25 五個
# 晚更用 4,990–18,061 秒完成全部場次；control plane 接手之後連續三晚喺 7200 秒
# 正中被斬，八個場次淨係做到三個，而 run log 永遠停喺 `status: running`。
# 所以 timeout 一定要跟 domain／mode 走，唔可以一個數字打天下。
DEFAULT_RUN_TIMEOUT_SECONDS = 7200


def _component(value: str, *, field_name: str) -> str:
    clean = value.strip().lower()
    if not clean:
        raise ValueError(f"{field_name} must not be empty")
    return quote(clean, safe="._-")


@dataclass(frozen=True)
class EventIdentity:
    domain: Domain
    event_date: date
    source: str
    source_event_id: str

    @property
    def canonical_id(self) -> str:
        return ":".join(
            (
                "wc",
                self.domain.value,
                "event",
                self.event_date.isoformat(),
                _component(self.source, field_name="source"),
                _component(self.source_event_id, field_name="source_event_id"),
            )
        )


@dataclass(frozen=True)
class RunIdentity:
    domain: Domain
    mode: str
    target_date: date
    scheduled_slot: str
    attempt: int = 1

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise ValueError("attempt must be at least 1")
        _component(self.mode, field_name="mode")
        _component(self.scheduled_slot, field_name="scheduled_slot")

    @property
    def idempotency_key(self) -> str:
        return ":".join(
            (
                "wc",
                self.domain.value,
                "run",
                self.target_date.isoformat(),
                _component(self.mode, field_name="mode"),
                _component(self.scheduled_slot, field_name="scheduled_slot"),
            )
        )

    @property
    def run_id(self) -> str:
        return f"{self.idempotency_key}:attempt-{self.attempt}"


@dataclass(frozen=True)
class OperationBinding:
    operation: Operation
    entrypoint: str
    modes: tuple[str, ...]
    readiness: CapabilityReadiness = CapabilityReadiness.IMPLEMENTED
    note: str = ""

    def __post_init__(self) -> None:
        path = PurePosixPath(self.entrypoint)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("adapter entrypoint must be a repo-relative path")
        if not self.modes:
            raise ValueError("operation binding must declare at least one mode")


@dataclass(frozen=True)
class AdapterSpec:
    domain: Domain
    display_name: str
    owner: str
    orchestrator: str
    bindings: tuple[OperationBinding, ...]
    # `(mode, seconds)` 對。用 tuple 唔用 dict 係因為 AdapterSpec 係 frozen
    # dataclass，dict field 會令佢唔再 hashable。
    run_timeouts: tuple[tuple[str, int], ...] = ()
    default_run_timeout_seconds: int = DEFAULT_RUN_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if not self.display_name.strip() or not self.owner.strip():
            raise ValueError("adapter display_name and owner are required")
        path = PurePosixPath(self.orchestrator)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("adapter orchestrator must be a repo-relative path")
        operations = [binding.operation for binding in self.bindings]
        if len(operations) != len(set(operations)):
            raise ValueError(f"duplicate operation binding for {self.domain.value}")
        if self.default_run_timeout_seconds <= 0:
            raise ValueError("default_run_timeout_seconds must be positive")
        modes = [mode for mode, _ in self.run_timeouts]
        if len(modes) != len(set(modes)):
            raise ValueError(f"duplicate run timeout mode for {self.domain.value}")
        declared = {mode for binding in self.bindings for mode in binding.modes}
        for mode, seconds in self.run_timeouts:
            if seconds <= 0:
                raise ValueError(
                    f"{self.domain.value} run timeout for {mode!r} must be positive"
                )
            # 打錯 mode 名嘅 timeout 係最惡嘅一種：佢睇落已經修好咗，但實際上
            # 個 run 仍然行緊 default。所以喺呢度即刻嗌，唔好等出事。
            if mode not in declared:
                raise ValueError(
                    f"{self.domain.value} declares a run timeout for unknown mode {mode!r}"
                )

    def run_timeout_seconds(self, mode: str) -> int:
        """呢個 mode 嘅 subprocess timeout（秒）。"""
        for declared, seconds in self.run_timeouts:
            if declared == mode:
                return seconds
        return self.default_run_timeout_seconds

    @property
    def capabilities(self) -> frozenset[Operation]:
        return frozenset(binding.operation for binding in self.bindings)

    def binding(self, operation: Operation) -> OperationBinding:
        for binding in self.bindings:
            if binding.operation == operation:
                return binding
        raise KeyError(f"{self.domain.value} does not declare {operation.value}")


@dataclass(frozen=True)
class RunRequest:
    identity: RunIdentity
    operation: Operation
    dry_run: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OperationResult:
    state: RunState
    status: str
    artifacts: tuple[str, ...] = ()
    detail: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class DomainAdapter(Protocol):
    """Boundary implemented by each domain without exposing scoring internals."""

    @property
    def spec(self) -> AdapterSpec:
        ...

    def execute(self, request: RunRequest) -> OperationResult:
        ...
