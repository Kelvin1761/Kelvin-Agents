"""Shared operational vocabulary without owning domain message content."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from enum import Enum

from .contracts import Domain, OperationResult, RunRequest, RunState
from .runtime_launchd import _loaded
from pathlib import Path
from .schedule_policy import CalendarMode, ScheduledRun


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True)
class OperationalEvent:
    run_id: str
    domain: str
    mode: str
    state: RunState
    status: str
    severity: Severity
    dedup_key: str
    release_eligible: bool
    message: str = ""


def severity_for(state: RunState) -> Severity:
    if state in (RunState.FAILED, RunState.BLOCKED):
        return Severity.CRITICAL
    if state is RunState.PARTIAL:
        return Severity.WARNING
    return Severity.INFO


def release_allowed(
    run: ScheduledRun,
    result: OperationResult,
    *,
    calendar_mode: CalendarMode,
    source_fresh: bool,
) -> bool:
    """Fail closed unless policy, calendar, source and execution all agree."""
    return (
        calendar_mode is CalendarMode.PRODUCTION
        and run.publish_allowed
        and source_fresh
        and result.state is RunState.SUCCEEDED
    )


def operational_event(
    request: RunRequest,
    result: OperationResult,
    *,
    release_eligible: bool = False,
) -> OperationalEvent:
    raw = ":".join(
        (
            request.identity.idempotency_key,
            request.operation.value,
            result.state.value,
            result.status,
        )
    )
    dedup = "wc-op:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    identity = request.identity
    warmup = identity.domain is Domain.NBA and identity.mode == "pregame" and identity.scheduled_slot == "19:00"
    label = "com.antigravity.nba-wong-choi.warmup-retry"
    before_cutoff = datetime.now(ZoneInfo("Australia/Sydney")) <= datetime.combine(
        identity.target_date - timedelta(days=1), time(20, 40), tzinfo=ZoneInfo("Australia/Sydney")
    )
    retry_installed = warmup and identity.attempt == 1 and result.status == "skipped_locked" and before_cutoff and (Path.home() / "Library/LaunchAgents" / f"{label}.plist").is_file() and _loaded(label)
    severity = (Severity.WARNING if retry_installed else Severity.CRITICAL if warmup and identity.attempt == 2 and result.state in (RunState.PARTIAL, RunState.FAILED, RunState.BLOCKED) else severity_for(result.state))
    return OperationalEvent(
        run_id=request.identity.run_id,
        domain=request.identity.domain.value,
        mode=request.identity.mode,
        state=result.state,
        status=result.status,
        severity=severity,
        dedup_key=dedup,
        release_eligible=release_eligible,
        message="20:10 會自動補跑" if retry_installed else "",
    )
