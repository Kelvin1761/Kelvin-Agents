from __future__ import annotations

import json


def test_successful_card_ignores_dashboard_failure(tmp_path):
    from scripts import tennis_card_recovery as recovery

    log = tmp_path / "schedule.log"
    log.write_text(
        "[2026-08-13T09:00:01+10:00] Starting SAME-DAY refresh for 2026-08-13 "
        "run_source=launchd mode=card\n"
        '[2026-08-13T09:09:00+10:00] HEALTH_JSON {"date":"2026-08-13",'
        '"severity":"ok","priced":65,"deploy":"failed"}\n',
        encoding="utf-8",
    )
    assert recovery.successful_card_for_day(log, "2026-08-13") is not None


def test_missing_health_is_not_invented_as_success(tmp_path):
    from scripts import tennis_card_recovery as recovery

    log = tmp_path / "schedule.log"
    log.write_text(
        "[2026-08-13T09:00:01+10:00] Starting SAME-DAY refresh for 2026-08-13 "
        "run_source=launchd mode=card\n",
        encoding="utf-8",
    )
    assert recovery.successful_card_for_day(log, "2026-08-13") is None


def test_state_resets_on_a_new_day(tmp_path):
    from scripts import tennis_card_recovery as recovery

    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"day": "2026-08-12", "attempts": 2}))
    assert recovery.load_state(state_path, "2026-08-13") == {
        "day": "2026-08-13",
        "analysis_attempts": 0,
        "dashboard_attempts": 0,
        "low_disk_alerted": False,
    }


def test_low_disk_defers_without_consuming_attempt(tmp_path, monkeypatch):
    from scripts import tennis_card_recovery as recovery

    log = tmp_path / "schedule.log"
    state = tmp_path / "state.json"
    monkeypatch.setattr(recovery, "LOCK_PATH", tmp_path / "lock")
    monkeypatch.setattr(recovery, "runner_active", lambda _: False)
    monkeypatch.setattr(
        recovery,
        "disk_headroom",
        lambda: {"ok": False, "detail": "3GB free, 5GB required"},
    )
    sent = []
    monkeypatch.setattr(recovery, "notify", lambda message: sent.append(message))

    assert recovery.main([
        "--today", "2026-08-13", "--log", str(log), "--state", str(state)
    ]) == 75
    payload = json.loads(state.read_text())
    assert payload["analysis_attempts"] == 0
    assert payload["low_disk_alerted"] is True
    assert len(sent) == 1


def test_completed_card_with_stale_dashboard_recovers_publish_only(
    tmp_path, monkeypatch
):
    from scripts import tennis_card_recovery as recovery

    log = tmp_path / "schedule.log"
    state = tmp_path / "state.json"
    log.write_text(
        "[2026-08-13T09:00:01+10:00] Starting SAME-DAY refresh for 2026-08-13 "
        "run_source=launchd mode=card\n"
        '[2026-08-13T09:25:00+10:00] HEALTH_JSON {"date":"2026-08-13",'
        '"severity":"ok","priced":65,"deploy":"failed"}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(recovery, "runner_active", lambda _: False)
    monkeypatch.setattr(
        recovery, "live_tennis_status",
        lambda day: {"published": False, "run_id": "tennis:unavailable", "status": "unavailable"},
    )
    deployed = []
    monkeypatch.setattr(
        recovery, "recover_dashboard",
        lambda day: (deployed.append(day) or True, "production verified"),
    )
    sent = []
    monkeypatch.setattr(recovery, "notify", lambda message: sent.append(message))
    monkeypatch.setattr(
        recovery, "RUNNER",
        type("MustNotRun", (), {"__str__": lambda self: (_ for _ in ()).throw(
            AssertionError("analysis runner must not execute"))})(),
    )

    assert recovery.main([
        "--today", "2026-08-13", "--log", str(log), "--state", str(state)
    ]) == 0
    assert deployed == ["2026-08-13"]
    assert json.loads(state.read_text())["dashboard_attempts"] == 1
    assert "Dashboard 自動復原完成" in sent[0]


def test_completed_card_already_live_does_nothing(tmp_path, monkeypatch, capsys):
    from scripts import tennis_card_recovery as recovery

    log = tmp_path / "schedule.log"
    log.write_text(
        "[2026-08-13T09:00:01+10:00] Starting SAME-DAY refresh for 2026-08-13 "
        "run_source=launchd mode=card\n"
        '[2026-08-13T09:25:00+10:00] HEALTH_JSON {"date":"2026-08-13",'
        '"severity":"ok","priced":65,"deploy":"deployed"}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        recovery, "live_tennis_status",
        lambda day: {"published": True, "run_id": f"tennis:{day}", "status": "valid"},
    )
    monkeypatch.setattr(
        recovery, "recover_dashboard",
        lambda day: (_ for _ in ()).throw(AssertionError("must not redeploy")),
    )

    assert recovery.main([
        "--today", "2026-08-13", "--log", str(log),
        "--state", str(tmp_path / "state.json"), "--control-json"
    ]) == 0
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert payload["status"] == "dormant"
    assert payload["reason"] == "card_and_dashboard_current"
    # job_freshness 睇 state 檔：健康路徑都要寫，否則報「輸出過期」假警報（2026-11-30）
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["day"] == "2026-08-13" and state["last_outcome"] == "dormant"
    assert state["dashboard_attempts"] == 0


CONTROL_DUPLICATE = json.dumps({
    "artifacts": ["/x/runs/tennis/2026-09-09/card/09%3A00/attempt-1.json"],
    "detail": {"run_id": "wc:tennis:run:2026-09-09:card:09%3A00:attempt-1"},
    "domain": "tennis", "mode": "card", "operation": "predict",
    "scheduled_slot": "09:00", "schema_version": "wong-choi-control-result/v1",
    "severity": "critical", "state": "failed", "status": "duplicate_skipped",
    "target_date": "2026-09-09",
}, sort_keys=True)


def test_control_plane_duplicate_is_recognised():
    from scripts import tennis_card_recovery as recovery

    assert recovery._control_plane_duplicate(
        "RECOVERY STARTED\n" + CONTROL_DUPLICATE + "\ntrailing\n") == "duplicate_skipped"
    # 真係行過嘅 run 唔可以當成冇行過。
    ran = CONTROL_DUPLICATE.replace('"duplicate_skipped"', '"complete"')
    assert recovery._control_plane_duplicate(ran) is None
    assert recovery._control_plane_duplicate("") is None
    assert recovery._control_plane_duplicate("{not json}") is None


def test_a_blocked_recovery_does_not_consume_an_attempt(tmp_path, monkeypatch):
    """2026-09-09：兩個復原時段 `duplicate_skipped`，一步都冇行過，attempt 燒晒。

    冇行過就唔可以計數 —— 唔係嘅話兩個時段會喺完全冇試過嘅情況下耗盡，
    然後報一個「未知錯誤，下一個復原時段會再試」，而其實冇下一次。
    """
    from scripts import tennis_card_recovery as recovery
    import subprocess

    log = tmp_path / "schedule.log"
    state = tmp_path / "state.json"
    monkeypatch.setattr(recovery, "LOCK_PATH", tmp_path / "lock")
    monkeypatch.setattr(recovery, "runner_active", lambda _: False)
    monkeypatch.setattr(recovery, "disk_headroom", lambda: {"ok": True, "detail": ""})
    sent = []
    monkeypatch.setattr(recovery, "notify", lambda message: sent.append(message))

    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        return subprocess.CompletedProcess(cmd, 1, CONTROL_DUPLICATE, "")

    monkeypatch.setattr(recovery.subprocess, "run", fake_run)

    assert recovery.main([
        "--today", "2026-09-09", "--log", str(log), "--state", str(state)
    ]) == 75
    # 復原一定要傳 `--force`，唔係嘅話 control plane 永遠當佢係重複。
    assert "--force" in seen["cmd"]
    assert json.loads(state.read_text())["analysis_attempts"] == 0
    assert sent and "control plane" in sent[0]


def test_manual_recovery_bypasses_exhausted_schedule_budget(tmp_path, monkeypatch):
    """Authenticated Telegram recovery must still work after 10:30/12:30 fail."""
    from scripts import tennis_card_recovery as recovery
    import subprocess

    log = tmp_path / "schedule.log"
    state = tmp_path / "state.json"
    state.write_text(json.dumps({
        "day": "2026-09-09",
        "analysis_attempts": 2,
        "dashboard_attempts": 0,
        "low_disk_alerted": False,
    }))
    monkeypatch.setattr(recovery, "runner_active", lambda _: False)
    monkeypatch.setattr(recovery, "disk_headroom", lambda: {"ok": True, "detail": ""})
    cards = iter([None, {"health": {"priced": 42}}])
    monkeypatch.setattr(recovery, "successful_card_for_day", lambda *_: next(cards))
    monkeypatch.setattr(recovery, "notify", lambda _message: None)
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        return subprocess.CompletedProcess(cmd, 0, "card complete\n", "")

    monkeypatch.setattr(recovery.subprocess, "run", fake_run)

    assert recovery.main([
        "--manual", "--today", "2026-09-09", "--log", str(log),
        "--state", str(state),
    ]) == 0
    saved = json.loads(state.read_text())
    assert saved["analysis_attempts"] == 2
    assert saved["manual_analysis_attempts"] == 1
    assert "--force" in seen["cmd"]


def test_dashboard_timeout_kills_process_group(tmp_path, monkeypatch):
    import subprocess
    from scripts import tennis_card_recovery as recovery

    deploy = tmp_path / 'deploy'
    deploy.touch()
    monkeypatch.setattr(recovery, 'DASHBOARD_DEPLOY', deploy)
    calls = []

    class Process:
        pid = 12345
        def communicate(self, timeout=None):
            calls.append(('communicate', timeout))
            if timeout:
                raise subprocess.TimeoutExpired('deploy', timeout)
            return '', ''

    def start(*args, **kwargs):
        assert kwargs['start_new_session']
        assert int(kwargs['env']['WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT']) < 1800
        return Process()

    monkeypatch.setattr(recovery.subprocess, 'Popen', start)
    monkeypatch.setattr(recovery.os, 'killpg', lambda pid, sig: calls.append(('kill', pid, sig)))
    assert recovery.recover_dashboard('2026-12-18')[0] is False
    assert calls == [('communicate', 1800), ('kill', 12345, recovery.signal.SIGKILL), ('communicate', None)]


def test_live_check_accepts_a_completed_zero_pick_day_and_rejects_yesterday(monkeypatch):
    """2026-12-29：當日 0 注（冇主要賽事）feed 照發今日日期就算發咗；舊日 feed／unavailable 照報未發佈。"""
    from scripts import tennis_card_recovery as recovery

    def feed(tennis):
        return lambda *_: {"meetings": [1], "races": {"a": 1}, "sports_feed": {"sports": {"tennis": tennis}}}

    zero_pick = {"analysis_run_id": "tennis:2026-12-29", "validation_status": "valid", "recommendations": [],
                 "analysis_completed": True, "no_pick_reason": "no_main_events"}
    monkeypatch.setattr(recovery, "_live_payload", feed(zero_pick))
    assert recovery.live_tennis_status("2026-12-29")["published"] is True

    for stale in ({"analysis_run_id": "tennis:2026-12-28", "validation_status": "valid"},
                  {"analysis_run_id": "tennis:2026-12-29", "validation_status": "unavailable"}):
        monkeypatch.setattr(recovery, "_live_payload", feed(stale))
        assert recovery.live_tennis_status("2026-12-29")["published"] is False


def _exhausted_dashboard_case(tmp_path, monkeypatch, live):
    """咭已完成、自動補發額度 2/2 用晒，網站狀態由 ``live`` 決定。"""
    from scripts import tennis_card_recovery as recovery

    log = tmp_path / "schedule.log"
    state = tmp_path / "state.json"
    log.write_text(
        "[2026-12-30T09:00:01+11:00] Starting SAME-DAY refresh for 2026-12-30 "
        "run_source=launchd mode=card\n"
        '[2026-12-30T09:25:00+11:00] HEALTH_JSON {"date":"2026-12-30",'
        '"severity":"ok","priced":40,"deploy":"failed"}\n',
        encoding="utf-8",
    )
    state.write_text(json.dumps({
        "day": "2026-12-30", "analysis_attempts": 0,
        "dashboard_attempts": 2, "low_disk_alerted": False,
    }))
    monkeypatch.setattr(recovery, "LOCK_PATH", tmp_path / "lock")
    monkeypatch.setattr(recovery, "runner_active", lambda _: False)
    monkeypatch.setattr(recovery, "live_tennis_status", lambda day: live)
    monkeypatch.setattr(
        recovery, "recover_dashboard",
        lambda day: (_ for _ in ()).throw(AssertionError("額度用完唔可以再發")),
    )
    sent = []
    monkeypatch.setattr(recovery, "notify", lambda message: sent.append(message))
    return recovery, log, state, sent


def test_exhausted_and_unreachable_site_is_unverified_not_failed(tmp_path, monkeypatch, capsys):
    """I534：額度用完而網站讀唔到。舊版直接 exit 1 / failed（dashboard_recovery_exhausted），
    但冇讀到網站就冇證據話網站錯 —— 要報暫時（75 / partial），保留警告，之後再查。"""
    recovery, log, state, sent = _exhausted_dashboard_case(tmp_path, monkeypatch, None)

    assert recovery.main([
        "--today", "2026-12-30", "--log", str(log), "--state", str(state), "--control-json",
    ]) == 75
    out = capsys.readouterr().out
    payload = json.loads(out.splitlines()[-1])
    assert payload["status"] == "partial" and payload["reason"] == "dashboard_unverified"
    assert "WARNING DASHBOARD UNVERIFIED" in out
    saved = json.loads(state.read_text())
    assert saved["dashboard_attempts"] == 2  # 冇多燒額度
    assert sent and "未核實" in sent[0]
    assert "需要另行覆查" in sent[0]


def test_unreachable_check_does_not_overwrite_concurrent_manual_recovery(tmp_path, monkeypatch):
    """舊版網站讀取後用舊 state 覆寫，會抹走期間開始嘅手動復原。"""
    recovery, log, state, _sent = _exhausted_dashboard_case(tmp_path, monkeypatch, None)

    def unreachable_after_manual_start(day):
        current = json.loads(state.read_text())
        current.update(manual_dashboard_attempts=1, dashboard_last_started_at="2026-12-30T12:30:00")
        state.write_text(json.dumps(current))
        return None

    monkeypatch.setattr(recovery, "live_tennis_status", unreachable_after_manual_start)
    for _ in range(2):
        assert recovery.main(["--today", "2026-12-30", "--log", str(log), "--state", str(state)]) == 75
    saved = json.loads(state.read_text())
    assert saved["manual_dashboard_attempts"] == 1
    assert saved["dashboard_last_started_at"] == "2026-12-30T12:30:00"


def test_exhausted_and_site_really_wrong_still_fails(tmp_path, monkeypatch, capsys):
    """讀到網站、但係舊日 feed：真係錯，照舊 exit 1 / failed（檢查冇放寬）。"""
    live = {"published": False, "run_id": "tennis:2026-12-29", "status": "valid"}
    recovery, log, state, _sent = _exhausted_dashboard_case(tmp_path, monkeypatch, live)

    assert recovery.main([
        "--today", "2026-12-30", "--log", str(log), "--state", str(state), "--control-json",
    ]) == 1
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert payload["status"] == "failed" and payload["reason"] == "dashboard_recovery_exhausted"


def test_exhausted_but_site_correct_reports_success(tmp_path, monkeypatch, capsys):
    """額度用完、網站其實已經係今日 feed：報成功（exit 0），唔報失敗。"""
    live = {"published": True, "run_id": "tennis:2026-12-30", "status": "valid"}
    recovery, log, state, _sent = _exhausted_dashboard_case(tmp_path, monkeypatch, live)

    assert recovery.main([
        "--today", "2026-12-30", "--log", str(log), "--state", str(state), "--control-json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert payload["status"] == "dormant"


def test_dashboard_deploy_starts_a_real_process(tmp_path, monkeypatch):
    """唔 mock Popen：參數錯會令補班一開波就 TypeError（2026-12-29）。"""
    from scripts import tennis_card_recovery as recovery

    deploy = tmp_path / 'deploy.sh'
    deploy.write_text('#!/bin/sh\necho out-text\necho err-text >&2\nexit 3\n')
    deploy.chmod(0o755)
    monkeypatch.setattr(recovery, 'DASHBOARD_DEPLOY', deploy)
    ok, detail = recovery.recover_dashboard('2026-12-29')
    assert not ok
    assert 'exit 3' in detail and 'out-text' in detail and 'err-text' in detail
