from __future__ import annotations

import json
import pytest
import sys
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parents[2]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi import control_plane as M  # noqa: E402
from shared_wong_choi.contracts import (  # noqa: E402
    Domain,
    Operation,
    OperationResult,
    RunIdentity,
    RunRequest,
    RunState,
)
from shared_wong_choi.control import RetryPolicy, RunManifest, manifest_path, run_lock_path, single_run_lock  # noqa: E402


SYDNEY = ZoneInfo("Australia/Sydney")


def test_warmup_slot_targets_tomorrow_and_builds_role_command(
    tmp_path: Path, capsys
) -> None:
    code = M.main(
        [
            "--domain",
            "nba",
            "--mode",
            "pregame",
            "--freshness-role",
            "warmup",
            "--state-root",
            str(tmp_path),
            "--dry-run",
        ],
        now=datetime(2026, 10, 20, 19, 4, tzinfo=SYDNEY),
        repo_root=REPO_ROOT,
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["target_date"] == "2026-10-21"
    assert payload["scheduled_slot"] == "19:00"
    assert payload["severity"] == "info"
    assert payload["notification_dedup_key"].startswith("wc-op:")
    assert payload["detail"]["command"][-2:] == ["--freshness-role", "warmup"]
    assert not (tmp_path / "runs").exists()


def test_fixed_domain_slot_is_stable_when_launchd_wakes_late() -> None:
    now = datetime(2026, 8, 26, 22, 47, tzinfo=SYDNEY)
    assert M.infer_slot(Domain.NBA, "health", now=now) == "10:30"
    assert M.infer_slot(Domain.HKJC, "postrace", now=now) == "08:30"
    assert M.infer_slot(Domain.AU, "evening-analyse", now=now) == "19:00"
    assert M.infer_slot(Domain.AU, "evening", now=now) == "22:30"
    assert M.infer_slot(Domain.TENNIS, "daily", now=now) == "18:00"


def test_unknown_domain_mode_fails_closed() -> None:
    try:
        M.primary_operation(Domain.NBA, "mystery")
    except ValueError as exc:
        assert "no control-plane operation" in str(exc)
    else:
        raise AssertionError("unknown mode unexpectedly accepted")


def test_temporary_failure_retries_with_new_immutable_attempt() -> None:
    calls: list[int] = []

    class Adapter:
        def execute(self, request: RunRequest) -> OperationResult:
            calls.append(request.identity.attempt)
            if request.identity.attempt == 1:
                return OperationResult(
                    RunState.PARTIAL,
                    "temporary_failure",
                    detail={"exit_code": 75},
                )
            return OperationResult(RunState.SUCCEEDED, "complete", detail={"exit_code": 0})

    request = RunRequest(
        RunIdentity(Domain.NBA, "pregame", date(2026, 10, 21), "00:30"),
        Operation.PREDICT,
    )
    result = M.execute_with_retry(Adapter(), request, RetryPolicy(max_attempts=3))
    assert result.state is RunState.SUCCEEDED
    assert calls == [1, 2]


def test_scheduler_specific_options_are_forwarded_after_control_options(
    tmp_path: Path, capsys
) -> None:
    code = M.main(
        [
            "--domain",
            "au",
            "--mode",
            "morning",
            "--state-root",
            str(tmp_path),
            "--dry-run",
            "--rounds",
            "3",
            "--round-gap",
            "420",
        ],
        now=datetime(2026, 8, 26, 10, 1, tzinfo=SYDNEY),
        repo_root=REPO_ROOT,
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["detail"]["command"][-4:] == [
        "--rounds",
        "3",
        "--round-gap",
        "420",
    ]


def _write_manifest(state_root: Path, identity: RunIdentity, state: RunState,
                    *, exit_code: int | None = None) -> Path:
    from shared_wong_choi.control import RunManifest, manifest_path

    path = manifest_path(state_root / "runs", identity)
    manifest = RunManifest.create(path, identity)
    manifest.transition(RunState.RUNNING)
    if exit_code is not None:
        # `_next_request` 嘅 PARTIAL 分支要讀到 exit code 先肯前進 —— 唔記錄
        # 就係測緊另一件事。
        manifest.record_operation(
            operation=Operation.PREDICT,
            status="temporary_failure",
            detail={"exit_code": exit_code},
        )
    if state is not RunState.RUNNING:
        manifest.transition(state)
    return path


@pytest.mark.parametrize("case,expected", [
    ("locked", "executed"), ("success", "already_succeeded"),
    ("second", "attempt_2_exists"), ("missing", "attempt_1_not_skipped_locked"),
    ("other_success", "already_succeeded"), ("failed", "attempt_1_not_skipped_locked"),
])
def test_scheduled_warmup_lock_retry(tmp_path, capsys, monkeypatch, case, expected):
    from shared_wong_choi.control import RunManifest, manifest_path

    first = RunIdentity(Domain.NBA, "pregame", date(2026, 12, 21), "19:00", 1)
    if case != "missing":
        if case in ("success", "failed"):
            _write_manifest(tmp_path, first, RunState.SUCCEEDED if case == "success" else RunState.FAILED)
        else:
            manifest = RunManifest.create(manifest_path(tmp_path / "runs", first), first)
            manifest.transition(RunState.RUNNING)
            manifest.record_operation(Operation.PREDICT, "skipped_locked", detail={"exit_code": 0})
            manifest.transition(RunState.BLOCKED)
    if case in ("second", "other_success"):
        _write_manifest(tmp_path, replace(first, attempt=2 if case == "second" else 3), RunState.SUCCEEDED)

    calls = []
    class Adapter:
        def execute(self, request):
            calls.append(request.identity)
            return OperationResult(RunState.SUCCEEDED, "executed", detail={"exit_code": 0})

    monkeypatch.setattr(M, "create_adapter", lambda *args: Adapter())
    code = M.main(["--domain", "nba", "--mode", "pregame", "--freshness-role", "warmup",
                   "--attempt", "2", "--max-attempts", "2", "--warmup-lock-retry",
                   "--state-root", str(tmp_path)],
                  now=datetime(2026, 12, 20, 20, 10, tzinfo=SYDNEY), repo_root=REPO_ROOT)
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload.get("reason", payload["status"]) == expected
    assert calls == ([replace(first, attempt=2)] if case == "locked" else [])


def test_a_failed_manifest_blocks_the_next_run_unless_forced(tmp_path: Path) -> None:
    """復原 job 存在嘅唯一目的就係重試一個失敗咗嘅 run。

    2026-09-09：09:00 網球咭 `failed`，10:30 同 12:30 兩個復原時段全部攞返同一個
    identity → `duplicate_skipped`，一步都冇行過，兩個 attempt 燒晒，當日冇咭。
    自動重試只認 `PARTIAL` 係刻意嘅（唔好無限重試一個真 bug），所以修法係俾
    明確嘅復原調用一個 `--force` 出口，唔係放寬自動政策。
    """
    identity = RunIdentity(Domain.TENNIS, "card", date(2026, 9, 9), "09:00")
    _write_manifest(tmp_path, identity, RunState.FAILED)
    request = RunRequest(identity, Operation.PREDICT)
    retry = RetryPolicy(max_attempts=3)

    # 預設：政策不變 —— 唔跳，之後就會撞返 duplicate_skipped。
    assert M._next_request(request, tmp_path, retry).identity.attempt == 1
    # 明確復原：開一個新 attempt，有自己嘅 manifest，真係行得到。
    assert M._next_request(request, tmp_path, retry, force=True).identity.attempt == 2


def test_force_walks_past_every_terminal_attempt_and_is_bounded(tmp_path: Path) -> None:
    identity = RunIdentity(Domain.TENNIS, "card", date(2026, 9, 9), "09:00")
    for attempt, state in ((1, RunState.FAILED), (2, RunState.SUCCEEDED),
                           (3, RunState.PARTIAL)):
        _write_manifest(tmp_path, replace(identity, attempt=attempt), state)
    request = RunRequest(identity, Operation.PREDICT)
    forced = M._next_request(request, tmp_path, RetryPolicy(max_attempts=3), force=True)
    assert forced.identity.attempt == 4
    assert M.FORCE_ATTEMPT_CEILING >= 2  # 有上限，唔會無限行落去


def test_force_does_not_disturb_the_partial_retry_path(tmp_path: Path) -> None:
    """暫時性失敗照舊自己前進 —— `--force` 唔可以改到呢條路。"""
    identity = RunIdentity(Domain.NBA, "pregame", date(2026, 10, 21), "00:30")
    _write_manifest(tmp_path, identity, RunState.PARTIAL, exit_code=75)
    request = RunRequest(identity, Operation.PREDICT)
    retry = RetryPolicy(max_attempts=3)
    assert M._next_request(request, tmp_path, retry).identity.attempt == 2
    assert M._next_request(request, tmp_path, retry, force=True).identity.attempt == 2



def test_later_nba_warmup_resumes_after_exhausted_temporary_batch(tmp_path: Path) -> None:
    identity = RunIdentity(Domain.NBA, "pregame", date(2026, 10, 11), "21:00")
    paths = [_write_manifest(tmp_path, replace(identity, attempt=a), RunState.PARTIAL, exit_code=75) for a in range(1, 4)]
    before = [p.read_bytes() for p in paths]
    request = RunRequest(identity, Operation.PREDICT)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == 4
    assert [p.read_bytes() for p in paths] == before


@pytest.mark.parametrize("state,code", [(RunState.SUCCEEDED, 0), (RunState.FAILED, 1), (RunState.RUNNING, None)])
def test_nba_warmup_preserves_success_failure_and_active_identity(tmp_path: Path, state, code) -> None:
    identity = RunIdentity(Domain.NBA, "pregame", date(2026, 10, 11), "21:00")
    _write_manifest(tmp_path, identity, state, exit_code=code)
    assert M._next_request(RunRequest(identity, Operation.PREDICT), tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == 1


def test_nba_warmup_recovery_is_bounded_and_other_slots_keep_policy(tmp_path: Path) -> None:
    for slot in ["21:00", "00:30"]:
        identity = RunIdentity(Domain.NBA, "pregame", date(2026, 10, 11), slot)
        count = M.FORCE_ATTEMPT_CEILING if slot == "21:00" else 3
        for attempt in range(1, count + 1):
            _write_manifest(tmp_path, replace(identity, attempt=attempt), RunState.PARTIAL, exit_code=75)
        selected=M._next_request(RunRequest(identity, Operation.PREDICT), tmp_path, RetryPolicy(max_attempts=3))
        assert selected.identity.attempt == count


def test_production_slot_targets_tomorrow_and_builds_role_command(tmp_path, capsys) -> None:
    # 2026-10-20: production moved from 00:30 (today's date) to 21:00 (evening
    # before), so the dashboard is ready by 22:00.  If it kept inferring
    # "today" it would analyse a slate that has already tipped off.
    code = M.main(
        [
            "--domain", "nba", "--mode", "pregame",
            "--freshness-role", "production",
            "--state-root", str(tmp_path), "--dry-run",
        ],
        now=datetime(2026, 10, 20, 21, 4, tzinfo=SYDNEY),
        repo_root=REPO_ROOT,
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["target_date"] == "2026-10-21"
    assert payload["scheduled_slot"] == "21:00"
    assert payload["detail"]["command"][-2:] == ["--freshness-role", "production"]


def test_final_refresh_slot_still_targets_its_own_day(tmp_path, capsys) -> None:
    code = M.main(
        [
            "--domain", "nba", "--mode", "pregame",
            "--freshness-role", "final_refresh",
            "--state-root", str(tmp_path), "--dry-run",
        ],
        now=datetime(2026, 10, 21, 6, 34, tzinfo=SYDNEY),
        repo_root=REPO_ROOT,
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["target_date"] == "2026-10-21"
    assert payload["scheduled_slot"] == "06:30"


def test_legacy_midnight_production_run_still_targets_today(tmp_path, capsys) -> None:
    # During a launchd changeover the old 00:30 production job can still fire
    # against the new code.  Its role maps to slot 21:00 (next-day slot), but the
    # clock says it is already the slate's own day.
    code = M.main(
        [
            "--domain", "nba", "--mode", "pregame",
            "--freshness-role", "production",
            "--state-root", str(tmp_path), "--dry-run",
        ],
        now=datetime(2026, 10, 21, 0, 30, tzinfo=SYDNEY),
        repo_root=REPO_ROOT,
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["target_date"] == "2026-10-21"


def test_late_final_refreshes_get_their_own_slot_and_role(tmp_path, capsys) -> None:
    seen = []
    for hour, minute, slot in ((10, 7, "10:00"), (13, 2, "13:00"), (5, 50, "06:30"), (8, 30, "08:30")):
        code = M.main(
            [
                "--domain", "nba", "--mode", "pregame",
                "--freshness-role", "final_refresh",
                "--state-root", str(tmp_path / slot), "--dry-run",
            ],
            now=datetime(2026, 10, 21, hour, minute, tzinfo=SYDNEY),
            repo_root=REPO_ROOT,
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == 0 and payload["scheduled_slot"] == slot
        assert payload["target_date"] == "2026-10-21"
        assert payload["detail"]["command"][-2:] == ["--freshness-role", "final_refresh"]
        seen.append(payload["scheduled_slot"])
    assert len(set(seen)) == 4   # never collapsed into one duplicate-skipped slot


@pytest.mark.parametrize("state,expected", [(RunState.FAILED, 2), (RunState.SUCCEEDED, 1), (RunState.RUNNING, 1)])
def test_hkjc_recovery_only_moves_past_failed(tmp_path, state, expected):
    identity = RunIdentity(Domain.HKJC, 'recovery', date(2026, 9, 9), '09:00')
    _write_manifest(tmp_path, identity, state)
    request = RunRequest(identity, Operation.PREDICT)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == expected


def test_hkjc_recovery_third_identity_keeps_immediate_retry(tmp_path):
    identity = RunIdentity(Domain.HKJC, 'recovery', date(2026, 9, 9), '09:00')
    for attempt in (1, 2):
        _write_manifest(tmp_path, replace(identity, attempt=attempt), RunState.FAILED)
    request = M._next_request(RunRequest(identity, Operation.RECOVER), tmp_path, RetryPolicy(max_attempts=3))
    calls = []
    class Adapter:
        def execute(self, request):
            calls.append(request.identity.attempt)
            return OperationResult(RunState.PARTIAL if len(calls) == 1 else RunState.SUCCEEDED,
                                   'test', detail={'exit_code': 75 if len(calls) == 1 else 0})
    assert M.execute_with_retry(Adapter(), request, RetryPolicy(max_attempts=3)).state is RunState.SUCCEEDED
    assert calls == [3, 4]


def test_warmup_retry_target_after_midnight():
    assert M.infer_target_date(Domain.NBA, 'pregame', '19:00', now=datetime(2026, 12, 21, 0, 5, tzinfo=SYDNEY)) == date(2026, 12, 21)


def test_warmup_retry_after_cutoff_noop(tmp_path, capsys, monkeypatch):
    from shared_wong_choi.control import RunManifest, manifest_path
    first = RunIdentity(Domain.NBA, 'pregame', date(2026, 12, 21), '19:00', 1)
    manifest = RunManifest.create(manifest_path(tmp_path / 'runs', first), first)
    manifest.transition(RunState.RUNNING)
    manifest.record_operation(Operation.PREDICT, 'skipped_locked')
    manifest.transition(RunState.BLOCKED)
    monkeypatch.setattr(M, 'create_adapter', lambda *args: pytest.fail('must not start'))
    code = M.main(['--domain', 'nba', '--mode', 'pregame', '--freshness-role', 'warmup', '--attempt', '2', '--max-attempts', '2', '--warmup-lock-retry', '--state-root', str(tmp_path)], now=datetime(2026, 12, 21, 0, 1, tzinfo=SYDNEY), repo_root=REPO_ROOT)
    output = json.loads(capsys.readouterr().out)
    assert code == 75 and output['reason'] == '過咗截止' and output['severity'] == 'critical'
    assert output['target_date'] == '2026-12-21'


def _interrupted(root: Path, identity: RunIdentity) -> None:
    manifest = RunManifest.create(manifest_path(root / "runs", identity), identity)
    manifest.transition(RunState.RUNNING)
    manifest.record_operation(Operation.RECOVER, "adapter_exception:SchedulerTerminated")
    manifest.transition(RunState.FAILED, error="SchedulerTerminated: scheduler received SIGTERM")


def test_an_interrupted_run_is_resumed_by_the_same_slot_and_is_bounded(tmp_path):
    """2026-12-24 重開機：HKJC startup 俾 SIGTERM 斬停，開機後即刻 duplicate_skipped。"""
    identity = RunIdentity(Domain.HKJC, "startup", date(2026, 12, 24), "startup")
    request, retry = RunRequest(identity, Operation.RECOVER), RetryPolicy(max_attempts=3)
    _interrupted(tmp_path, identity)
    assert M._next_request(request, tmp_path, retry).identity.attempt == 2
    for attempt in range(2, M.FORCE_ATTEMPT_CEILING + 1):
        _interrupted(tmp_path, replace(identity, attempt=attempt))
    assert M._next_request(request, tmp_path, retry).identity.attempt == M.FORCE_ATTEMPT_CEILING


@pytest.mark.parametrize("state", [RunState.READY, RunState.RUNNING])
def test_a_run_left_active_by_a_restart_is_closed_and_resumed(tmp_path, monkeypatch, state):
    identity = RunIdentity(Domain.AU, "evening", date(2026, 12, 14), "22:00")
    path = manifest_path(tmp_path / "runs", identity)
    manifest = RunManifest.create(path, identity, at=datetime(2026, 12, 14, 22, tzinfo=SYDNEY))
    if state is RunState.RUNNING:
        manifest.transition(state)
    request, retry = RunRequest(identity, Operation.PREDICT), RetryPolicy(max_attempts=3)

    def attempt(boot):
        monkeypatch.setattr(M, "_boot_time", lambda: boot)
        return M._next_request(request, tmp_path, retry).identity.attempt

    # 冇重開過機而父程序仲生存 → 唔准當死
    assert attempt(datetime(2026, 12, 14, 8, tzinfo=SYDNEY)) == 1
    assert attempt(None) == 1
    restarted = datetime(2026, 12, 15, 1, tzinfo=SYDNEY)
    with single_run_lock(run_lock_path(tmp_path, identity)):
        assert attempt(restarted) == 1
    assert RunManifest.load(path).state is state
    assert attempt(restarted) == 2
    closed = RunManifest.load(path)
    assert closed.state is RunState.FAILED and closed.payload["errors"][0].startswith("SchedulerTerminated")


@pytest.mark.parametrize("status,code,expected", [
    ("interrupted", 143, 2), ("unstructured_output", -15, 2), ("failed", 1, 1)])
def test_a_scheduler_that_was_itself_terminated_is_resumed(tmp_path, status, code, expected):
    identity = RunIdentity(Domain.AU, "morning", date(2026, 12, 20), "10:00")
    manifest = RunManifest.create(manifest_path(tmp_path / "runs", identity), identity)
    manifest.transition(RunState.RUNNING)
    manifest.record_operation(Operation.PREDICT, status, detail={"exit_code": code})
    manifest.transition(RunState.FAILED)
    request = RunRequest(identity, Operation.PREDICT)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == expected


def test_a_finished_startup_is_not_repeated_after_a_restart(tmp_path, monkeypatch):
    identity = RunIdentity(Domain.HKJC, "startup", date(2026, 12, 24), "startup")
    _write_manifest(tmp_path, identity, RunState.SUCCEEDED)
    monkeypatch.setattr(M, "_boot_time", lambda: datetime(2099, 1, 1, tzinfo=SYDNEY))
    request = RunRequest(identity, Operation.RECOVER)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == 1


def test_an_interruption_after_exhausted_retries_is_still_resumed(tmp_path):
    identity = RunIdentity(Domain.HKJC, "recovery", date(2026, 9, 9), "09:00")
    _interrupted(tmp_path, identity)
    for attempt in (2, 3):
        _write_manifest(tmp_path, replace(identity, attempt=attempt), RunState.PARTIAL, exit_code=75)
    _interrupted(tmp_path, replace(identity, attempt=4))
    request = RunRequest(identity, Operation.RECOVER)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == 5


@pytest.mark.parametrize("first,code", [(RunState.SUCCEEDED, 0), (RunState.BLOCKED, 0), (RunState.PARTIAL, 0), (RunState.FAILED, 1)])
@pytest.mark.parametrize("second", ["interrupted", "temporary"])
def test_a_later_attempt_does_not_unlock_a_success_lock_skip_or_real_failure(tmp_path, first, code, second):
    """成功後人手 --force 中斷，或者 NBA 撞鎖補跑（attempt 2）失敗，普通調用都唔可以開第 3 次。"""
    identity = RunIdentity(Domain.NBA, "pregame", date(2026, 10, 11), "21:00")
    _write_manifest(tmp_path, identity, first, exit_code=code)
    if second == "interrupted":
        _interrupted(tmp_path, replace(identity, attempt=2))
    else:
        _write_manifest(tmp_path, replace(identity, attempt=2), RunState.PARTIAL, exit_code=75)
    request = RunRequest(identity, Operation.PREDICT)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == 1


def test_the_last_allowed_attempt_is_still_closed_after_a_restart(tmp_path, monkeypatch):
    identity = RunIdentity(Domain.AU, "evening", date(2026, 12, 14), "22:00", attempt=M.FORCE_ATTEMPT_CEILING)
    path = manifest_path(tmp_path / "runs", identity)
    RunManifest.create(path, identity, at=datetime(2026, 12, 14, 22, tzinfo=SYDNEY)).transition(RunState.RUNNING)
    monkeypatch.setattr(M, "_boot_time", lambda: datetime(2026, 12, 15, tzinfo=SYDNEY))
    request = RunRequest(identity, Operation.PREDICT)
    assert M._next_request(request, tmp_path, RetryPolicy(max_attempts=3)).identity.attempt == M.FORCE_ATTEMPT_CEILING
    assert RunManifest.load(path).state is RunState.FAILED


def test_the_ceiling_holds_for_every_path(tmp_path):
    identity = RunIdentity(Domain.AU, "morning", date(2026, 9, 9), "10:00")
    for attempt in range(1, M.FORCE_ATTEMPT_CEILING + 1):
        _write_manifest(tmp_path, replace(identity, attempt=attempt), RunState.PARTIAL, exit_code=75)
    request = RunRequest(identity, Operation.PREDICT)
    for force in (False, True):
        chosen = M._next_request(request, tmp_path, RetryPolicy(max_attempts=99), force=force)
        assert chosen.identity.attempt == M.FORCE_ATTEMPT_CEILING
    with pytest.raises(SystemExit):
        M.main(["--domain", "au", "--mode", "morning", "--attempt", "21", "--state-root", str(tmp_path), "--dry-run"],
               now=datetime(2026, 9, 9, 10, tzinfo=SYDNEY), repo_root=REPO_ROOT)


def test_immediate_retry_never_passes_the_ceiling():
    identity = RunIdentity(Domain.HKJC, "recovery", date(2026, 9, 9), "09:00", attempt=M.FORCE_ATTEMPT_CEILING)
    seen = []

    class Adapter:
        def execute(self, request):
            seen.append(request.identity.attempt)
            return OperationResult(RunState.PARTIAL, "test", detail={"exit_code": 75})

    M.execute_with_retry(Adapter(), RunRequest(identity, Operation.RECOVER), RetryPolicy(max_attempts=3))
    assert seen == [M.FORCE_ATTEMPT_CEILING]


def test_boot_time_is_readable_on_this_mac():
    if sys.platform != "darwin":
        pytest.skip("macOS only")
    boot = M._boot_time()
    assert boot is not None and boot < datetime.now(SYDNEY)


def _dead_pid() -> int:
    import subprocess
    child = subprocess.Popen(["true"])
    child.wait()
    return child.pid


@pytest.mark.parametrize("state,owner,child,expected", [
    (RunState.READY, "dead", None, 2),
    (RunState.READY, "reused", None, 2),
    (RunState.READY, "unknown", None, 1),
    (RunState.RUNNING, "dead", "dead", 2),
    (RunState.RUNNING, "dead", "alive", 1),
    (RunState.RUNNING, "dead", None, 1),
])
def test_same_boot_leftover_is_only_resumed_when_proven_dead(tmp_path, monkeypatch, capsys, state, owner, child, expected):
    """寫完 READY 就俾人殺：以前同時段重跑零工作兼退出碼 0。證實唔到死咗就唔開新 attempt，但唔准報成功。"""
    import os
    import subprocess
    from shared_wong_choi.au_adapter import AUAdapter
    monkeypatch.setattr(M, "_boot_time", lambda: None)
    identity = RunIdentity(Domain.AU, "evening", date(2026, 12, 14), "22:30")
    path = manifest_path(tmp_path / "runs", identity)
    manifest = RunManifest.create(path, identity)
    if owner == "dead":
        manifest.payload["pid"] = _dead_pid()
    else:                       # PID 仲有人用
        manifest.payload["process_start_token"] = "linux:1" if owner == "reused" else None
    if state is RunState.RUNNING:
        manifest.transition(state)
    sleeper = subprocess.Popen(["sleep", "60"], start_new_session=True) if child == "alive" else None
    if child:
        manifest.payload["child_pgid"] = sleeper.pid if sleeper else _dead_pid()
    path.write_text(json.dumps(manifest.payload))
    ran = []

    def runner(command):
        ran.append(command)
        return subprocess.CompletedProcess(command, 0, stdout='{"status": "ok"}', stderr="")
    monkeypatch.setattr(M, "create_adapter", lambda d, root, state_root: AUAdapter(root, state_root, runner=runner))
    try:
        code = M.main(["--domain", "au", "--mode", "evening", "--date", "2026-12-14", "--state-root", str(tmp_path)],
                      now=datetime(2026, 12, 14, 23, tzinfo=SYDNEY), repo_root=REPO_ROOT)
    finally:
        if sleeper:
            os.kill(sleeper.pid, 9)
            sleeper.wait()
    payload = json.loads(capsys.readouterr().out)
    if expected == 2:
        assert (code, len(ran)) == (0, 1) and payload["artifacts"][0].endswith("attempt-2.json")
        assert RunManifest.load(path).state is RunState.FAILED
    else:
        assert (code, ran, payload["status"]) == (75, [], "duplicate_active")
        assert RunManifest.load(path).state is state


def test_running_manifest_records_its_real_child_group(tmp_path):
    from shared_wong_choi.process_runner import run_bounded
    identity = RunIdentity(Domain.AU, "evening", date(2026, 12, 14), "22:30")
    manifest = RunManifest.create(manifest_path(tmp_path, identity), identity)
    manifest.transition(RunState.RUNNING)
    done = run_bounded([sys.executable, "-c", "import os; print(os.getpgrp())"], cwd=tmp_path, timeout=20,
                       on_start=manifest.record_child)
    assert RunManifest.load(manifest.path).payload["child_pgid"] == int(done.stdout)


@pytest.mark.parametrize("code,kept", [(0, False), (75, False), (-15, True), (143, True)])
def test_waiting_record_survives_only_a_killed_run(tmp_path, monkeypatch, code, kept):
    import subprocess
    from shared_wong_choi.au_adapter import AUAdapter
    record = tmp_path / "waiting-evening-x.json"
    record.write_text("{}")
    monkeypatch.setenv("WC_WAITING_RECORD", str(record))
    runner = lambda command: subprocess.CompletedProcess(command, code, stdout="", stderr="")  # noqa: E731
    monkeypatch.setattr(M, "create_adapter", lambda d, root, state_root: AUAdapter(root, state_root, runner=runner))
    M.main(["--domain", "au", "--mode", "evening", "--date", "2026-12-14", "--max-attempts", "1", "--state-root", str(tmp_path)],
           now=datetime(2026, 12, 14, 23, tzinfo=SYDNEY), repo_root=REPO_ROOT)
    assert record.exists() is kept
