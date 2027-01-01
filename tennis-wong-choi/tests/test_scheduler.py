"""The scheduled runs: outcomes the control plane reads, and what reaches Telegram."""
from __future__ import annotations

import json
from datetime import date, datetime

import pytest

from scripts import tennis_daily_schedule as scheduler


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(scheduler, "disk_headroom", lambda: {"ok": True, "detail": "ok"})
    sent = []
    monkeypatch.setattr(scheduler, "notify", lambda text, audience="primary": sent.append((audience, text)))
    from tennis_wc import run
    monkeypatch.setattr(run, "publish_day", lambda d, payload: {"cloudflare_deploy": {"status": "stub"}})
    return sent


def _payload(severity="ok", priced=10):
    return {"matches_analysed": 10, "valid_feature_snapshots": 10, "props_priced": 50,
            "report_path": "r.txt", "source_errors": [], "source_warnings": [],
            "odds_coverage": {"fixtures": 12, "priced_matches": priced},
            "readiness": {"horizon": "same_day", "severity": severity, "observed": ["x"],
                          "reasons": [] if severity == "ok" else ["x"]},
            "cloudflare_deploy": {"status": "deployed"}}


def _stub_analysis(monkeypatch, payload):
    from tennis_wc import run

    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(run, "price_day", lambda d, today: payload)


def test_card_success_prints_control_json_and_tops_up(monkeypatch, capsys):
    _stub_analysis(monkeypatch, _payload())
    published = []
    monkeypatch.setattr(scheduler, "publish", lambda d, label, main, payload=None: published.append((d, label, main)) or [])
    code = scheduler.main(["--refresh-today", "--today", "2026-11-07", "--control-json"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code == 0 and {k: out[k] for k in ("status", "mode", "target_date", "exit_code")} == {"status": "succeeded", "mode": "card", "target_date": "2026-11-07", "exit_code": 0}
    assert out["source_analyses"][0]["error_count"] == 0
    assert published == [("2026-11-07", "09:00", False)]


def test_card_tops_up_even_when_the_board_is_broken(monkeypatch, capsys, isolated):
    _stub_analysis(monkeypatch, _payload(severity="error", priced=0))
    published = []
    monkeypatch.setattr(scheduler, "publish", lambda d, label, main, payload=None: published.append(label) or [])
    code = scheduler.main(["--refresh-today", "--today", "2026-11-07", "--control-json"])
    assert code == 70 and published == ["09:00"]
    assert isolated and "出唔到咭" in isolated[0][1]


def test_retry_severity_is_a_partial_75(monkeypatch, capsys):
    _stub_analysis(monkeypatch, _payload(severity="retry", priced=3))
    monkeypatch.setattr(scheduler, "publish", lambda *a, **k: [])
    assert scheduler.main(["--refresh-today", "--today", "2026-11-07"]) == 75


def test_health_json_line_keeps_the_recovery_contract(monkeypatch):
    _stub_analysis(monkeypatch, _payload())
    monkeypatch.setattr(scheduler, "publish", lambda *a, **k: [])
    scheduler.main(["--refresh-today", "--today", "2026-11-07", "--source", "launchd"])
    from scripts.verify_scheduled_runs import read_runs

    runs = read_runs(scheduler.LOG_DIR / "tennis_daily_schedule.log")
    assert runs[-1]["mode"] == "card" and runs[-1]["source"] == "launchd"
    assert runs[-1]["health"]["priced"] == 10 and runs[-1]["health"]["severity"] == "ok"


def test_ranking_cache_health_warns_with_age_without_failing_card(monkeypatch):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 12, 0, tzinfo=tz)

    monkeypatch.setattr(scheduler, "datetime", FrozenDatetime)
    payload = _payload()
    payload["source_warnings"] = [{"source": "rankings_atp", "warning": "rankings_cache_fallback",
                                   "cached_latest_ranking_date": "2026-12-15"}]
    _stub_analysis(monkeypatch, payload)
    monkeypatch.setattr(scheduler, "publish", lambda *a, **k: [])
    assert scheduler.main(["--refresh-today", "--today", "2026-12-26", "--source", "launchd"]) == 0
    from scripts.verify_scheduled_runs import read_runs
    from scripts.tennis_card_recovery import successful_card_for_day

    log = scheduler.LOG_DIR / "tennis_daily_schedule.log"
    health = read_runs(log)[-1]["health"]
    assert health["severity"] == "warning"
    assert health["ranking_fallbacks"] == [{"source": "rankings_atp", "ranking_date": "2026-12-15", "age_days": 11}]
    assert successful_card_for_day(log, "2026-12-26") is not None



def test_night_unopened_market_ranking_fallback_warns(monkeypatch):
    payload = _payload(severity="expected_empty", priced=0)
    payload["readiness"]["horizon"] = "tomorrow"
    payload["source_warnings"] = [{"source": "rankings_atp", "warning": "rankings_cache_fallback",
                                   "cached_latest_ranking_date": "2026-12-15"}]
    _stub_analysis(monkeypatch, payload)
    monkeypatch.setattr(scheduler, "publish", lambda *a, **k: [])
    assert scheduler.main(["--night", "21:00", "--today", "2026-12-26", "--source", "launchd"]) == 0
    from scripts.verify_scheduled_runs import read_runs

    health = read_runs(scheduler.LOG_DIR / "tennis_daily_schedule.log")[-1]["health"]
    assert health["date"] == "2026-12-27"
    assert health["priced"] == 0 and health["severity"] == "warning"
    assert health["ranking_fallbacks"][0]["age_days"] == 11
    assert payload["readiness"]["severity"] == "expected_empty"

def test_a_locked_scheduler_is_blocked_not_failed(monkeypatch, capsys):
    import fcntl

    scheduler.LOG_DIR.mkdir(parents=True)
    with (scheduler.LOG_DIR / scheduler.LOCK_NAME).open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        code = scheduler.main(["--today", "2026-11-07", "--control-json"])
    assert code == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["status"] == "blocked"


def test_low_disk_refuses_to_start(monkeypatch):
    monkeypatch.setattr(scheduler, "disk_headroom", lambda: {"ok": False, "detail": "1GB"})
    assert scheduler.main(["--today", "2026-11-07"]) == 75


def test_night_23_prices_tomorrow_and_sends_the_main_card(monkeypatch):
    seen = {}
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: seen.setdefault("analysed", (d, today)))
    monkeypatch.setattr(scheduler, "publish", lambda d, label, main, payload=None, send=True:
                        seen.setdefault("published", (d, label, main, send)) or [])
    assert scheduler.main(["--night", "23:00", "--today", "2026-11-06"]) == 0
    assert seen == {"analysed": ("2026-11-07", "2026-11-06"), "published": ("2026-11-07", "23:00", True, True)}


def test_night_21_records_picks_silently(monkeypatch, isolated):
    calls = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: {})
    monkeypatch.setattr(scheduler, "publish", lambda d, label, main, payload=None, send=True:
                        calls.append((label, main, send)) or [])
    assert scheduler.main(["--night", "21:00", "--today", "2026-11-06"]) == 0
    assert calls == [("21:00", False, False)] and isolated == []


def test_night_failure_still_records_picks_and_alerts_primary(monkeypatch, isolated):
    def broken(d, today):
        raise RuntimeError("sportsbet down")

    calls = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", broken)
    monkeypatch.setattr(scheduler, "publish", lambda d, label, main, payload=None, send=True: calls.append(main) or [])
    assert scheduler.main(["--night", "23:00", "--today", "2026-11-06"]) == 1
    assert calls == [True], "the main card still lists the picks frozen at 21:00"
    assert isolated[0][0] == "primary" and "抓盤失敗" in isolated[0][1]


def test_night_21_failure_is_silent(monkeypatch, isolated):
    calls = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(scheduler, "publish", lambda d, label, main, payload=None, send=True:
                        calls.append((label, main, send)) or [])
    scheduler.main(["--night", "21:00", "--today", "2026-11-06"])
    assert calls == [("21:00", False, False)] and isolated == []


def test_daily_reviews_yesterday_then_warms_tomorrow(monkeypatch):
    from tennis_wc import run
    from tennis_wc.publish import telegram

    order = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "_lowtier_corpus", lambda d: order.append(("corpus", d)))
    monkeypatch.setattr(run, "review_day", lambda d: order.append(("review", d)) or
                        {"settlement": {"graded": 1, "voided": 0}, "pending_for_date": 0, "results": {}})
    monkeypatch.setattr(telegram, "forward_milestone", lambda log_dir: None)
    monkeypatch.setattr(scheduler, "_dashboard_settlements", lambda d: None)
    monkeypatch.setattr(scheduler, "_archive", lambda d: order.append(("archive", d)))
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: order.append(("analyse", d)))
    assert scheduler.main(["--today", "2026-11-05"]) == 0  # a Thursday: no weekly
    assert order == [("corpus", "2026-11-04"), ("review", "2026-11-04"),
                     ("archive", "2026-11-04"), ("analyse", "2026-11-06")]


def test_the_dashboard_is_deployed_after_the_picks_are_recorded(monkeypatch):
    from tennis_wc import run

    order = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: order.append("analyse") or {"readiness": {}})
    from tennis_wc.publish import telegram
    monkeypatch.setattr(telegram, "notify", lambda text, audience="primary": order.append("telegram") or True)
    monkeypatch.setenv("TENNIS_NOTIFY_BETS", "1")

    def fake_publish_featured(d, label, *, main, before_send=None, send=True):
        order.append("picks")
        before_send()
        telegram.notify("card", audience="content")
        return []

    monkeypatch.setattr(telegram, "publish_featured", fake_publish_featured)
    monkeypatch.setattr(run, "publish_day", lambda d, payload: order.append("deploy") or {})
    scheduler.main(["--night", "23:00", "--today", "2026-11-06"])
    scheduler.main(["--refresh-today", "--today", "2026-11-07"])
    assert order == ["analyse", "picks", "deploy", "telegram", "analyse", "picks", "deploy", "telegram"]


def test_a_failed_analysis_records_picks_but_does_not_deploy(monkeypatch):
    from tennis_wc import run
    from tennis_wc.publish import telegram

    order = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: (_ for _ in ()).throw(RuntimeError("down")))

    def fake_publish_featured(d, label, *, main, before_send=None, send=True):
        order.append("picks")
        before_send()
        return []

    monkeypatch.setattr(telegram, "publish_featured", fake_publish_featured)
    monkeypatch.setattr(run, "publish_day", lambda d, payload: order.append("deploy") or {})
    scheduler.main(["--night", "23:00", "--today", "2026-11-06"])
    assert order == ["picks"]


def test_control_json_reports_partial_source_imports(monkeypatch, capsys):
    payload = _payload()
    payload.update(source_imports={"rankings_atp": {"imported_rows": 90, "held_rows": 6},
                                   "history_lowtier": {"matches": 10, "held_identity_conflicts": 344}},
                   source_errors=[{"source": "rankings_atp", "error": "identity holds"}],
                   source_warnings=[{"source": "history_lowtier", "warning": "identity_conflicts_summary"}])
    _stub_analysis(monkeypatch, payload)
    monkeypatch.setattr(scheduler, "publish", lambda *a, **k: [])
    assert scheduler.main(["--refresh-today", "--today", "2026-11-07", "--control-json"]) == 0
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    analysis = result["source_analyses"][0]
    assert result["status"] == "succeeded"
    assert analysis["imports"]["rankings_atp"]["held_rows"] == 6
    assert analysis["imports"]["history_lowtier"]["held_identity_conflicts"] == 344
    assert analysis["error_count"] == analysis["warning_count"] == 1


def test_card_swallowed_publish_failure_alerts_primary(monkeypatch, capsys, isolated):
    from tennis_wc.publish import telegram
    _stub_analysis(monkeypatch, _payload())
    secret = "123456789:" + "A" * 35

    def broken(*a, **k):
        raise RuntimeError(f"db locked /bot{secret}/sendMessage")
    monkeypatch.setattr(telegram, "publish_featured", broken)
    code = scheduler.main(["--refresh-today", "--today", "2026-11-07", "--control-json"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    # 狀態照舊：報 partial 會令補班誤報「自動復原未成功」
    assert code == 0 and out["exit_code"] == 0
    assert out["status"] == "succeeded"
    alerts = [text for audience, text in isolated if audience == "primary" and "09:00" in text]
    assert len(alerts) == 1 and "db locked" in alerts[0] and secret not in alerts[0]


def test_card_dashboard_failure_sends_no_second_alert(monkeypatch, capsys, isolated):
    from tennis_wc import run
    from tennis_wc.publish import telegram
    _stub_analysis(monkeypatch, _payload())
    monkeypatch.setattr(run, "publish_day", lambda d, payload: {"cloudflare_deploy": {"status": "failed"}})
    monkeypatch.setattr(telegram, "publish_featured", lambda *a, before_send, **k: before_send() or [])
    assert scheduler.main(["--refresh-today", "--today", "2026-11-07", "--control-json"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["status"] == "succeeded"
    primary = [text for audience, text in isolated if audience == "primary"]
    assert len(primary) == 1 and "dashboard 發佈失敗" in primary[0]      # dashboard 自己已經報咗，唔再重發


def test_dashboard_settlement_nonzero_exit_is_a_warning_not_a_failure(monkeypatch, tmp_path):
    import subprocess
    script = tmp_path / "settle.py"
    script.write_text("", encoding="utf-8")
    monkeypatch.setattr(scheduler, "DASHBOARD_SETTLEMENT", script)
    monkeypatch.setattr(scheduler.subprocess, "run",
                        lambda cmd, **k: subprocess.CompletedProcess(cmd, 3, stdout="ledger locked\n"))
    scheduler.LOG_DIR.mkdir(parents=True, exist_ok=True)
    assert scheduler._dashboard_settlements("2026-11-06") is None        # 唔 raise：18:00 照行落去
    text = (scheduler.LOG_DIR / "tennis_daily_schedule.log").read_text(encoding="utf-8")
    assert "WARNING: dashboard auto-settlement exited 3: ledger locked" in text


def test_telegram_disabled_before_credentials_read(monkeypatch):
    from tennis_wc.publish import telegram
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', 'true')
    monkeypatch.setattr(telegram, '_env', lambda *a: (_ for _ in ()).throw(AssertionError('credentials read')))
    assert telegram.notify('message') is False


# ---- 夜班狀態檔：共用 log 分唔到邊個 run，診斷要靠佢 ----

def _night_status():
    return json.loads((scheduler.LOG_DIR / scheduler.NIGHT_STATUS_NAME).read_text(encoding="utf-8"))


def _stub_night(monkeypatch, analyse=lambda d, today: {}, publish=lambda *a, **k: []):
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", analyse)
    monkeypatch.setattr(scheduler, "publish", publish)


def test_night_status_running_then_succeeded(monkeypatch):
    seen = []
    _stub_night(monkeypatch, lambda d, today: seen.append(_night_status()))
    assert scheduler.main(["--night", "23:00", "--today", "2026-11-06", "--source", "launchd"]) == 0
    assert seen[0]["state"] == "running" and seen[0]["completed_at"] is None and seen[0]["started_at"]
    done = _night_status()
    assert (done["state"], done["exit_code"], done["errors"], done["label"], done["target_date"], done["source"]) == (
        "succeeded", 0, [], "23:00", "2026-11-07", "launchd")
    assert done["started_at"] <= done["completed_at"]
    assert not [p for p in scheduler.LOG_DIR.iterdir() if p.suffix == ".tmp"]


def test_night_status_keeps_the_masked_error(monkeypatch):
    secret = "123456789:" + "A" * 35
    monkeypatch.setenv("ODDS_API_KEY", "plainsecretvalue")

    def broken(d, today):
        raise RuntimeError(f"GET /bot{secret}/x password=hunter22 plainsecretvalue" + "y" * 900)
    _stub_night(monkeypatch, broken)
    assert scheduler.main(["--night", "21:00", "--today", "2026-11-06"]) == 1
    raw = (scheduler.LOG_DIR / scheduler.NIGHT_STATUS_NAME).read_text(encoding="utf-8")
    assert not any(word in raw for word in (secret, "hunter22", "plainsecretvalue"))
    done = _night_status()
    assert done["state"] == "failed" and done["exit_code"] == 1
    assert done["errors"][0].startswith("RuntimeError: GET") and len(done["errors"][0]) <= 500
    assert "in broken" in done["traceback"]


@pytest.mark.parametrize("exc, state", [(ValueError("boom"), "failed"), (KeyboardInterrupt(), "interrupted")])
def test_night_escaping_exception_is_recorded_and_reraised(monkeypatch, exc, state):
    def publish(*a, **k):
        raise exc
    _stub_night(monkeypatch, publish=publish)
    with pytest.raises(type(exc)):
        scheduler.main(["--night", "21:00", "--today", "2026-11-06"])
    assert _night_status()["state"] == state and _night_status()["completed_at"]


def test_night_swallowed_publish_failure_is_partial_but_exit_code_unchanged(monkeypatch):
    from tennis_wc.publish import telegram
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: {})

    def broken(*a, **k):
        raise RuntimeError("db locked")
    monkeypatch.setattr(telegram, "publish_featured", broken)
    assert scheduler.main(["--night", "21:00", "--today", "2026-11-06"]) == 0
    assert _night_status()["state"] == "partial" and "db locked" in _night_status()["errors"][0]


def test_night_lock_timeout_leaves_the_status_file_alone(monkeypatch, isolated):
    monkeypatch.setattr(scheduler, "_lock", lambda *a: None)
    assert scheduler.main(["--night", "23:00", "--today", "2026-11-06"]) == 75
    assert not (scheduler.LOG_DIR / scheduler.NIGHT_STATUS_NAME).exists()        # 冇揸鎖就唔准寫
    assert "giving up" in (scheduler.LOG_DIR / "tennis_daily_schedule.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("fails", [False, True])
def test_night_status_is_only_written_while_holding_the_lock(monkeypatch, fails):
    """兩個夜班重疊：放咗鎖先寫，就會蓋過下一班啱寫低嘅「行緊」。"""
    import fcntl
    held, real = [], scheduler._write_night_status

    def write(row):
        with (scheduler.LOG_DIR / scheduler.LOCK_NAME).open("a") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        real(row)

    def publish(*a, **k):
        if fails:
            raise ValueError("boom")
        return []
    monkeypatch.setattr(scheduler, "_write_night_status", write)
    _stub_night(monkeypatch, publish=publish)
    try:
        scheduler.main(["--night", "21:00", "--today", "2026-11-06"])
    except ValueError:
        assert fails
    assert held == [True, True] and _night_status()["completed_at"]


def test_night_status_records_a_dashboard_deploy_that_reported_failure(monkeypatch):
    _stub_night(monkeypatch, publish=lambda *a, **k: scheduler.publish_dashboard("2026-11-07", {}) or [])
    from tennis_wc import run
    monkeypatch.setattr(run, "publish_day", lambda d, payload: {"cloudflare_deploy": {"status": "failed"}})
    assert scheduler.main(["--night", "21:00", "--today", "2026-11-06"]) == 0
    assert _night_status()["state"] == "partial" and "Dashboard deploy failed" in _night_status()["errors"][0]


@pytest.mark.parametrize("fails, code", [(False, 0), (True, 1)])
def test_night_status_write_failure_is_logged_and_keeps_the_outcome(monkeypatch, fails, code):
    def analyse(d, today):
        if fails:
            raise RuntimeError("sportsbet down")
        return {}
    _stub_night(monkeypatch, analyse)
    scheduler.LOG_DIR.mkdir(parents=True)
    (scheduler.LOG_DIR / scheduler.NIGHT_STATUS_NAME).mkdir()          # 寫唔到
    assert scheduler.main(["--night", "21:00", "--today", "2026-11-06"]) == code
    text = (scheduler.LOG_DIR / "tennis_daily_schedule.log").read_text(encoding="utf-8")
    assert "NIGHT status file not written" in text and ("sportsbet down" in text) is fails


def test_night_status_write_failure_never_replaces_the_original_exception(monkeypatch):
    def publish(*a, **k):
        def no_disk(message):
            raise OSError("No space left on device")
        monkeypatch.setattr(scheduler, "log", no_disk)
        monkeypatch.setattr(scheduler.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("No space left on device")))
        raise ValueError("original")
    _stub_night(monkeypatch, publish=publish)
    with pytest.raises(ValueError, match="original"):
        scheduler.main(["--night", "21:00", "--today", "2026-11-06"])
