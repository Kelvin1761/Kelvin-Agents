"""CLI entrypoint for manifest-backed Wong Choi scheduler dispatch.

The control plane owns run identity, idempotency and retry.  Domain adapters
continue to execute the existing schedulers; no prediction logic lives here.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo


if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from shared_wong_choi import network_readiness
    from shared_wong_choi.adapters import create_adapter
    from shared_wong_choi.contracts import (
        TERMINAL_STATES,
        Domain,
        Operation,
        OperationResult,
        RunIdentity,
        RunRequest,
        RunState,
    )
    from shared_wong_choi.control import (
        AU_MIDDAY, AU_MIDDAY_END, FORCE_ATTEMPT_CEILING, RetryPolicy, RunManifest,
        last_exit_code, manifest_path, resumable_midday, run_lock_path, single_run_lock,
    )
    from shared_wong_choi.operational import operational_event
    from shared_wong_choi.schedule_policy import due_runs
else:
    from . import network_readiness
    from .adapters import create_adapter
    from .contracts import (
        TERMINAL_STATES,
        Domain,
        Operation,
        OperationResult,
        RunIdentity,
        RunRequest,
        RunState,
    )
    from .control import (
        AU_MIDDAY, AU_MIDDAY_END, FORCE_ATTEMPT_CEILING, RetryPolicy, RunManifest,
        last_exit_code, manifest_path, resumable_midday, run_lock_path, single_run_lock,
    )
    from .operational import operational_event
    from .schedule_policy import due_runs


SYDNEY = ZoneInfo("Australia/Sydney")
DEFAULT_STATE_ROOT = Path.home() / "WongChoiData" / "WongChoiControl"

PRIMARY_OPERATIONS: dict[tuple[Domain, str], Operation] = {
    (Domain.AU, "evening-analyse"): Operation.PREDICT,
    (Domain.AU, "evening"): Operation.PREDICT,
    (Domain.AU, "morning"): Operation.PREDICT,
    (Domain.AU, "healthcheck"): Operation.HEALTH,
    (Domain.HKJC, "watch"): Operation.DISCOVER,
    (Domain.HKJC, "prerace"): Operation.PREDICT,
    # `lineup` 係賽日出賽名單掃描器 —— 同 `watch` 一樣係平價偵測器，
    # 大部分時間乜都唔做；一旦見到退出／換馬先 in-process call `run_prerace`
    # 重跑。同 `recovery`（RECOVER 之後 call prerace）同一形狀。
    (Domain.HKJC, "lineup"): Operation.DISCOVER,
    (Domain.HKJC, "postrace"): Operation.SETTLE,
    (Domain.HKJC, "recovery"): Operation.RECOVER,
    (Domain.HKJC, "startup"): Operation.RECOVER,
    (Domain.TENNIS, "card"): Operation.PREDICT,
    (Domain.TENNIS, "daily"): Operation.SETTLE,
    (Domain.TENNIS, "recovery"): Operation.RECOVER,
    (Domain.NBA, "pregame"): Operation.PREDICT,
    (Domain.NBA, "postgame"): Operation.SETTLE,
    (Domain.NBA, "health"): Operation.HEALTH,
    (Domain.NBA, "startup"): Operation.RECOVER,
}

NBA_ROLE_SLOTS = {
    "warmup": "19:00",
    "production": "21:00",
    "final_refresh": "06:30",
}

#: Every final-refresh firing needs its own slot: with one shared "06:30" slot the
#: later same-day refreshes would be skipped as duplicates of the first.
NBA_FINAL_REFRESH_SLOTS = ("06:30", "08:30", "10:00", "11:30", "13:00")

#: NBA pregame slots that analyse the NEXT Sydney day's slate.  Warmup and
#: production both run the evening before (2026-10-20: production moved from
#: 00:30 to 21:00 so the dashboard is ready by 22:00); the 06:30 final refresh
#: runs on the slate's own day.  The 21:45 slot is production's catch-up
#: spelling (schedule_policy), it targets the same slate.
NBA_NEXT_DAY_SLOTS = frozenset({"19:00", "21:00", "21:45"})

#: Slots whose later invocation must re-read newly opened player markets after
#: an earlier bounded batch exhausted its retries (warmup, and production now
#: that it is the one that publishes).
NBA_REREAD_MARKET_SLOTS = frozenset({"19:00", "21:00", "21:45"})

FIXED_MODE_SLOTS: dict[tuple[Domain, str], str] = {
    (Domain.NBA, "health"): "10:30",
    (Domain.HKJC, "postrace"): "08:30",
    (Domain.AU, "evening-analyse"): "19:00",
    (Domain.AU, "evening"): "22:30",
    (Domain.AU, "morning"): "10:00",
    (Domain.TENNIS, "card"): "09:00",
    (Domain.TENNIS, "daily"): "18:00",
}


def primary_operation(domain: Domain, mode: str) -> Operation:
    try:
        return PRIMARY_OPERATIONS[(domain, mode)]
    except KeyError as exc:
        raise ValueError(
            f"no control-plane operation for {domain.value}/{mode}"
        ) from exc


def infer_slot(
    domain: Domain,
    mode: str,
    *,
    now: datetime,
    explicit: str | None = None,
    freshness_role: str | None = None,
) -> str:
    if explicit:
        return explicit
    if mode == "startup":
        return "startup"
    if domain is Domain.NBA and mode == "pregame" and freshness_role == "final_refresh":
        # The latest final-refresh slot at or before now (a delayed launchd firing keeps
        # its own slot); before 06:30 it is the 06:30 slot as before.
        clock = now.astimezone(SYDNEY).strftime("%H:%M")
        due = [slot for slot in NBA_FINAL_REFRESH_SLOTS if slot <= clock]
        return due[-1] if due else NBA_FINAL_REFRESH_SLOTS[0]
    if domain is Domain.NBA and mode == "pregame" and freshness_role:
        try:
            return NBA_ROLE_SLOTS[freshness_role]
        except KeyError as exc:
            raise ValueError(f"unknown NBA freshness role: {freshness_role}") from exc
    return FIXED_MODE_SLOTS.get((domain, mode), now.astimezone(SYDNEY).strftime("%H:%M"))


def infer_target_date(
    domain: Domain,
    mode: str,
    slot: str,
    *,
    now: datetime,
    explicit: date | None = None,
) -> date:
    if explicit is not None:
        return explicit
    local_now = now.astimezone(SYDNEY)
    local_day = local_now.date()
    if domain is Domain.NBA and mode == "pregame":
        # Same rule as nba_daily_schedule.pregame_target: an evening run warms
        # tomorrow's slate, a midnight/morning run covers today's.  Derived
        # from the clock, not only the slot label, so a legacy 00:30 launchd
        # job still running against new code during a plist changeover keeps
        # targeting today instead of silently analysing the day after.
        if slot in NBA_NEXT_DAY_SLOTS and local_now.hour >= 12:
            return local_day + timedelta(days=1)
        return local_day
    return local_day


def _boot_time() -> datetime | None:
    """今次開機時間（macOS）；讀唔到就當唔知，維持舊行為。"""
    try:
        text = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"],
                              capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"\bsec = (\d+)", text)
    return datetime.fromtimestamp(int(match.group(1)), SYDNEY) if match else None


def _was_interrupted(manifest: RunManifest) -> bool:
    """重開機／登出／換版本中途斬停（唔係 code 自己衰）。

    adapter 自己收到 SIGTERM 會寫 `adapter_exception:SchedulerTerminated`；AU 排程自己收到就報
    `interrupted`、退出碼 143；子程序直接俾訊號殺死，subprocess 會報 -15。
    """
    if manifest.state is not RunState.FAILED:
        return False
    last = (manifest.payload.get("operations") or [{}])[-1]
    return (last.get("status") in ("adapter_exception:SchedulerTerminated", "interrupted")
            or last_exit_code(manifest.payload) in (143, -15))


def _close_orphan(path: Path, state_root: Path, request: RunRequest) -> RunManifest:
    """斷電／SIGKILL 令 manifest 停喺 ready／running，永遠冇人收：收返做「中斷」。

    兩個條件都要成立：今次開機之前開始（父程序死咗，子程序都可以仲跑緊；重開過機先肯定冇晒），
    同埋攞到嗰個 run 嘅鎖。
    """
    manifest = RunManifest.load(path)
    try:
        started = datetime.fromisoformat(manifest.payload["started_at"].replace("Z", "+00:00"))
        boot = _boot_time()
        if boot is None or started >= boot:
            return manifest
    except (KeyError, TypeError, ValueError, AttributeError):
        return manifest
    with single_run_lock(run_lock_path(state_root, request.identity)) as acquired:
        manifest = RunManifest.load(path)
        if acquired and manifest.state not in TERMINAL_STATES:
            message = "machine restarted while the run was active"
            if manifest.state is RunState.READY:
                manifest.transition(RunState.RUNNING)
            manifest.record_operation(request.operation, "adapter_exception:SchedulerTerminated",
                                      detail={"error": message})
            manifest.transition(RunState.FAILED, error=f"SchedulerTerminated: {message}")
        return manifest


def _next_request(
    request: RunRequest,
    state_root: Path,
    retry: RetryPolicy,
    *,
    force: bool = False,
) -> RunRequest:
    """Resume at the first unused retry attempt when earlier attempts were temporary.

    `force=True` 額外容許跳過一個**已經終局**嘅 manifest（`failed` 包括在內），
    行到第一個未用過嘅 attempt。

    ⚠️ 點解要有呢個：自動重試**只認 `PARTIAL`**（暫時性失敗），呢個係刻意嘅 ——
    唔好無限重試一個真 bug。但復原 job（例如 `tennis_card_recovery.py`）存在嘅
    唯一目的就係重試一個**失敗咗**嘅 run，而佢原本會攞返同一個 identity，
    `command_adapter` 見到 manifest 已經存在就即刻回 `duplicate_skipped`，一步
    都唔行。2026-09-09 實測：09:00 網球咭 `failed`，10:30 同 12:30 兩個復原時段
    都係 `duplicate_skipped`，兩個 attempt 燒晒喺空跑度，當日冇咭。

    NBA warmup 另容許暫時失敗後嘅後續調用讀取新市場；其他排程政策保持不變。明確人手／復原調用
    有辦法開一個新 attempt。`--max-attempts` 同 `FORCE_ATTEMPT_CEILING` 照封頂。

    俾人中途斬停嘅 run（SIGTERM，或者斷電死剩 `running`）唔係真 bug，同一時段再叫就開新
    attempt。成功過嘅照樣唔會重跑（HKJC 重跑會重發「分析完成」）。2026-12-24：重開機後 HKJC startup 即刻 `duplicate_skipped`，沙田分析要人手補跑。
    """
    candidate = request
    while True:
        path = manifest_path(state_root / "runs", candidate.identity)
        if not path.exists():
            return candidate
        existing = RunManifest.load(path)
        if existing.state not in TERMINAL_STATES:
            existing = _close_orphan(path, state_root, candidate)
        if candidate.identity.attempt >= FORCE_ATTEMPT_CEILING:
            return candidate
        exit_code = last_exit_code(existing.payload)
        following = replace(candidate, identity=replace(candidate.identity, attempt=candidate.identity.attempt + 1))
        interrupted = _was_interrupted(existing)
        temporary = (existing.state is RunState.PARTIAL and exit_code is not None
                     and retry.should_retry(exit_code=exit_code, attempt=1))
        # 暫時失敗／被中斷之後已經有下一次，就睇下一次：否則「逾時、逾時、中斷」會停喺中間，
        # 睇唔到最尾嗰個中斷。成功、撞鎖（skipped_locked）同真失敗唔准越過。
        if (interrupted or temporary) and manifest_path(state_root / "runs", following.identity).exists():
            candidate = following
            continue
        if ((candidate.identity.domain.value, candidate.identity.mode, candidate.identity.scheduled_slot) == AU_MIDDAY
                and request.metadata.get("date_inferred") and retry.max_attempts > 1
                and resumable_midday(existing.payload)
                and existing.payload.get("target_date") == candidate.identity.target_date.isoformat()
                and existing.payload.get("attempt") == candidate.identity.attempt):
            candidate = following
            continue
        if interrupted:
            return following
        if (
            existing.state is RunState.PARTIAL
            and exit_code is not None
            and retry.should_retry(
                exit_code=exit_code,
                attempt=candidate.identity.attempt,
            )
        ):
            candidate = replace(
                candidate,
                identity=replace(
                    candidate.identity,
                    attempt=candidate.identity.attempt + 1,
                ),
            )
            continue
        # A later NBA warmup must read newly opened markets after an earlier
        # bounded batch exhausted its retries. Preserve old manifests, success
        # idempotency, permanent failures and every other domain's policy.
        if (
            candidate.identity.domain is Domain.NBA
            and candidate.identity.mode == "pregame"
            and candidate.identity.scheduled_slot in NBA_REREAD_MARKET_SLOTS
            and existing.state is RunState.PARTIAL
            and exit_code is not None
            and retry.should_retry(exit_code=exit_code, attempt=1)
            and candidate.identity.attempt < FORCE_ATTEMPT_CEILING
        ):
            candidate = replace(
                candidate,
                identity=replace(candidate.identity, attempt=candidate.identity.attempt + 1),
            )
            continue
        if (
            (force or (candidate.identity.domain is Domain.HKJC
                       and candidate.identity.mode == "recovery"
                       and existing.state is RunState.FAILED))
            and existing.state in TERMINAL_STATES
            and candidate.identity.attempt < FORCE_ATTEMPT_CEILING
        ):
            candidate = replace(
                candidate,
                identity=replace(
                    candidate.identity,
                    attempt=candidate.identity.attempt + 1,
                ),
            )
            continue
        return candidate


def _network_retry_deadline(identity: RunIdentity, now: datetime) -> datetime | None:
    # One minute of readiness polling at most. For calendar slots never let that
    # extra wait carry a dispatch into another slot. Unscheduled/manual requests
    # have no calendar deadline.
    slot = identity.scheduled_slot
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", slot):
        return None
    start = datetime.combine(identity.target_date, time.fromisoformat(slot), SYDNEY)
    if (identity.domain.value, identity.mode, slot) == AU_MIDDAY:
        return datetime.combine(identity.target_date, AU_MIDDAY_END, SYDNEY)
    if identity.domain is Domain.HKJC and identity.mode == "lineup":
        return start.replace(minute=start.minute // 30 * 30) + timedelta(minutes=30)
    if identity.domain is Domain.NBA and identity.mode == "pregame" and slot in NBA_FINAL_REFRESH_SLOTS:
        following = next((value for value in NBA_FINAL_REFRESH_SLOTS if value > slot), NBA_ROLE_SLOTS["warmup"])
        return datetime.combine(identity.target_date, time.fromisoformat(following), SYDNEY)
    # With a wait budget of at most 60 seconds, only the next calendar minute
    # can introduce a competing slot. Per-event cutoffs stay with the domain.
    next_minute = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if any(run.mode == identity.mode for run in due_runs(next_minute, identity.domain)):
        return next_minute
    return None


def execute_with_retry(adapter, request: RunRequest, retry: RetryPolicy) -> OperationResult:
    current = request
    while True:
        result = adapter.execute(current)
        exit_code = result.detail.get("exit_code")
        if not (
            result.state is RunState.PARTIAL
            and current.identity.attempt < FORCE_ATTEMPT_CEILING
            and isinstance(exit_code, int)
            and retry.should_retry(
                exit_code=exit_code,
                attempt=(current.identity.attempt - request.identity.attempt + 1
                         if request.identity.domain is Domain.HKJC and request.identity.mode == "recovery"
                         else current.identity.attempt),
            )
        ):
            return result
        hosts = network_readiness.ONLINE_HOSTS
        wait_for_network = result.detail.get("network_failure") in ("outage", "connection")
        payload = result.detail.get("source_payload") or {}
        if (not wait_for_network and not result.detail.get("stderr_tail") and isinstance(payload, dict)
                and not any(payload.get(key) for key in ("error", "errors", "reason", "steps"))):
            # A silent exit has no cause to attribute. Defer retry only while both independent probes fail.
            wait_for_network = network_readiness.unresolved_hosts(hosts) == list(hosts)
        if wait_for_network:
            now = datetime.now(SYDNEY)
            deadline = _network_retry_deadline(current.identity, now)
            budget = network_readiness.RETRY_WAIT_SECONDS
            if deadline is not None:
                budget = min(budget, (deadline - now).total_seconds())
            if budget <= 0:
                return result
            ready, _, _ = network_readiness.wait_until_resolvable(
                hosts, delays=(min(15, budget),), max_wait=budget)
            if not ready or (deadline and datetime.now(SYDNEY) >= deadline):
                return result
        current = replace(
            current,
            identity=replace(
                current.identity,
                attempt=current.identity.attempt + 1,
            ),
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True, choices=[item.value for item in Domain])
    parser.add_argument("--mode", required=True)
    parser.add_argument("--operation", choices=[item.value for item in Operation])
    parser.add_argument("--date", "--today", dest="target_date", type=date.fromisoformat)
    parser.add_argument("--scheduled-slot", "--slot", dest="scheduled_slot")
    parser.add_argument(
        "--freshness-role",
        choices=tuple(NBA_ROLE_SLOTS),
        help="NBA pregame role; also fixes the canonical scheduled slot.",
    )
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--warmup-lock-retry", action="store_true",
                        help="Only retry a skipped-locked NBA warmup attempt 1.")
    parser.add_argument("--meeting-url")
    parser.add_argument(
        "--force", action="store_true",
        help="明確人手／復原調用：容許跳過一個已經終局（包括 failed）嘅 "
             "manifest，開一個新 attempt。唔會改變排程嘅自動重試政策。")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--state-root",
        type=Path,
        default=Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", DEFAULT_STATE_ROOT)),
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    now: datetime | None = None,
    repo_root: Path | None = None,
) -> int:
    parser = build_parser()
    args, scheduler_args = parser.parse_known_args(argv)
    clock = now or datetime.now(SYDNEY)
    if clock.tzinfo is None or clock.utcoffset() is None:
        parser.error("control-plane clock must be timezone-aware")

    domain = Domain(args.domain)
    mode = args.mode.strip().lower()
    try:
        operation = Operation(args.operation) if args.operation else primary_operation(domain, mode)
        slot = infer_slot(
            domain,
            mode,
            now=clock,
            explicit=args.scheduled_slot,
            freshness_role=args.freshness_role,
        )
        target = infer_target_date(
            domain,
            mode,
            slot,
            now=clock,
            explicit=args.target_date,
        )
    except ValueError as exc:
        parser.error(str(exc))

    if not 1 <= args.attempt <= FORCE_ATTEMPT_CEILING:
        parser.error(f"--attempt must be between 1 and {FORCE_ATTEMPT_CEILING}")
    identity = RunIdentity(domain, mode, target, slot, args.attempt)
    if args.warmup_lock_retry:
        if (domain, mode, slot, args.attempt, args.max_attempts, args.freshness_role) != (
            Domain.NBA, "pregame", "19:00", 2, 2, "warmup"
        ) or args.force:
            parser.error("--warmup-lock-retry requires NBA warmup attempt 2, max attempts 2")
        slot_dir = manifest_path(args.state_root.expanduser().resolve() / "runs", identity).parent
        reason = "attempt_1_not_skipped_locked"
        try:
            manifests = list(slot_dir.glob("attempt-*.json"))
            if (slot_dir / "attempt-2.json").exists():
                reason = "attempt_2_exists"
            else:
                records = [RunManifest.load(path) for path in manifests]
                if any(record.state is RunState.SUCCEEDED for record in records):
                    reason = "already_succeeded"
                else:
                    first_path = slot_dir / "attempt-1.json"
                    first = next((record for path, record in zip(manifests, records) if path == first_path), None)
                    if first and first.state is RunState.BLOCKED and any(
                        op.get("status") == "skipped_locked"
                        for op in first.payload.get("operations", [])
                        if isinstance(op, dict)
                    ):
                        reason = ""
        except (OSError, ValueError, KeyError, TypeError):
            reason = "invalid_manifest"
        if not reason and clock.astimezone(SYDNEY) > datetime.combine(target - timedelta(days=1), time(20, 40), tzinfo=SYDNEY):
            print(json.dumps({"status": "warmup_retry_noop", "reason": "過咗截止",
                              "severity": "critical", "target_date": target.isoformat(), "scheduled_slot": slot}, ensure_ascii=False))
            return 75
        if reason:
            print(json.dumps({"status": "warmup_retry_noop", "reason": reason,
                              "target_date": target.isoformat(), "scheduled_slot": slot}))
            return 0
    metadata = {
        "date_inferred": args.target_date is None,
        "freshness_role": args.freshness_role,
        "meeting_url": args.meeting_url,
        "force": args.force,
        "scheduler_args": tuple(scheduler_args) + (("--warmup-retry-deadline",) if args.warmup_lock_retry else ()),
    }
    if ((domain.value, mode, slot) == AU_MIDDAY and not (args.dry_run or args.force)
            and args.target_date is None and clock.astimezone(SYDNEY).time() >= AU_MIDDAY_END):
        print(json.dumps({"status": "midday_window_closed", "target_date": target.isoformat(), "scheduled_slot": slot}))
        return 75
    request = RunRequest(identity, operation, dry_run=args.dry_run, metadata=metadata)
    state_root = args.state_root.expanduser().resolve()
    retry = RetryPolicy(max_attempts=args.max_attempts)
    if not args.dry_run and not args.warmup_lock_retry:
        request = _next_request(
            request, state_root, retry,
            force=args.force,
        )

    root = repo_root or Path(__file__).resolve().parents[3]
    adapter = create_adapter(domain, root, state_root)
    result = execute_with_retry(adapter, request, retry)
    event = operational_event(request, result)
    output = {
        "schema_version": "wong-choi-control-result/v1",
        "domain": domain.value,
        "mode": mode,
        "operation": operation.value,
        "target_date": target.isoformat(),
        "scheduled_slot": slot,
        "state": result.state.value,
        "status": result.status,
        "severity": event.severity.value,
        "message": event.message,
        "notification_dedup_key": event.dedup_key,
        "artifacts": list(result.artifacts),
        "detail": dict(result.detail),
    }
    print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    if result.state is RunState.FAILED:
        return 1
    if result.state in (RunState.PARTIAL, RunState.BLOCKED):
        return 75
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
