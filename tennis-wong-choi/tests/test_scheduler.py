"""The scheduled runs: outcomes the control plane reads, and what reaches Telegram."""
from __future__ import annotations

import json
from datetime import date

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


@pytest.mark.parametrize('new_observations', [False, True])
def test_daily_reviews_yesterday_then_warms_tomorrow(monkeypatch, new_observations):
    from tennis_wc import run
    from tennis_wc.publish import telegram

    order = []
    monkeypatch.setattr(scheduler, "preflight", lambda: None)
    evidence = {"source": "tennisexplorer_history", "date": "2026-11-04", "parsed_rows": 1}
    scheduler._CONTROL_ANALYSES.clear()
    monkeypatch.setattr(scheduler, "_lowtier_corpus", lambda d: order.append(("corpus", d)) or {"source_observations": [evidence]})
    result_evidence = {"source": "composite_results", "state": "empty"}
    monkeypatch.setattr(run, "review_day", lambda d: order.append(("review", d)) or
                        {"settlement": {"graded": 1, "voided": 0}, "pending_for_date": 0,
                         "results": {"source_observations": [result_evidence]} if new_observations else {}})
    monkeypatch.setattr(telegram, "forward_milestone", lambda log_dir: None)
    monkeypatch.setattr(scheduler, "_dashboard_settlements", lambda d: None)
    monkeypatch.setattr(scheduler, "_archive", lambda d: order.append(("archive", d)))
    monkeypatch.setattr(scheduler, "analyse", lambda d, today: order.append(("analyse", d)))
    assert scheduler.main(["--today", "2026-11-05"]) == 0  # a Thursday: no weekly
    assert order == [("corpus", "2026-11-04"), ("review", "2026-11-04"),
                     ("archive", "2026-11-04"), ("analyse", "2026-11-06")]
    assert scheduler._CONTROL_ANALYSES[-1]["source_observations"] == (
        [evidence, result_evidence] if new_observations else [evidence])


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
                                   "history_lowtier": {"matches": 10, "held_identity_conflicts": 344},
                                   "market_coverage": {"code": "unverified", "expected_events": 1,
                                                       "verified_events": 0, "unknown_events": 1}},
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
    assert analysis["imports"]["market_coverage"]["code"] == "unverified"
    assert analysis["error_count"] == analysis["warning_count"] == 1


def test_telegram_disabled_before_credentials_read(monkeypatch):
    from tennis_wc.publish import telegram
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', 'true')
    monkeypatch.setattr(telegram, '_env', lambda *a: (_ for _ in ()).throw(AssertionError('credentials read')))
    assert telegram.notify('message') is False


def test_audit_counts_doubles_and_started_are_not_missing_predictions():
    measures = scheduler._quality_counts({
        "matches_analysed": 38, "predictions": 37,
        "pregame_skipped": [{"reason": "doubles_competition"}] * 4 + [
            {"reason": "match_already_started"}, {"reason": "match_started_during_pricing"}],
        "source_warnings": [{"source": "history_lowtier", "held_identity_conflicts": 361}]
                           + [{"source": "history_lowtier", "warning": "identity_conflict_held"}] * 50
                           + [{"source": "wta_serve_stats", "model_serve_age_days": 216},
                              {"source": "prop_family_absent"}]})
    assert measures == {"doubles": 4, "started": 2, "skipped_error": 0, "predicted": 37,
                        "missing_predictions": 0, "conflicts": 361, "conflict_examples": 50, "serve_age_days": 216,
                        "missing_families": 1}
    counts = scheduler._quality_counts({"matches_analysed": 3, "predictions": 2,
                                        "pregame_skipped": [{"reason": "Exception: fixture-private"}]})
    assert counts["skipped_error"] == counts["missing_predictions"] == 1
    assert "fixture-private" not in str(counts)


def test_lowtier_failure_produces_redacted_unknown_observation(monkeypatch):
    from tennis_wc.sources import ingest_tennisexplorer_history as corpus
    def fail(*args):
        raise RuntimeError('private synthetic error')
    monkeypatch.setattr(corpus, 'ingest_tennisexplorer_history', fail)
    out = scheduler._lowtier_corpus('2026-03-01')
    observation = out['source_observations'][0]
    assert observation['parser_passed'] is None
    assert observation['ingestion_state'] == 'failed_unknown_phase'
    assert observation['warning'] is True
    assert 'private' not in repr(observation)


def test_lowtier_corpus_store_error_keeps_only_a_bounded_failure_receipt(monkeypatch):
    from tennis_wc.sources import ingest_tennisexplorer_history as ingest
    day = '2026-12-18'
    exc = OSError('database failure')
    exc.tennis_source_observation = {
        'source':'tennisexplorer_history', 'date':day, 'observed_at':'2026-12-19T02:00:00+00:00',
        'source_identity':'requested_url_checked', 'parser_passed':True, 'parsed_rows':93,
        'parse_skipped':0, 'parser_state':'nonempty', 'ingestion_state':'failed_during_store',
        'source_error_code':'ingestion_error', 'warning':True, 'omit':'private'}

    def fail(*args):
        raise exc
    monkeypatch.setattr(ingest, 'ingest_tennisexplorer_history', fail)
    result = scheduler._lowtier_corpus(day)
    assert 'private' not in repr(result)
    assert result['source_observations'][0]['ingestion_state']=='failed_during_store'
    assert result['errors'][0]['phase']=='store'
    assert scheduler._lowtier_corpus('2026-12-19')['source_observations'][0]['ingestion_state']=='failed_unknown_phase'


def test_diagnostic_failures_remain_unknown_and_nonblocking(monkeypatch):
    from tennis_wc import monitor
    counts = scheduler._quality_counts({})
    assert 'serve_age_days' not in counts and 'conflicts' not in counts
    assert scheduler._quality_counts({'pregame_skipped': 3}) == {'state':'unknown'}
    def broken(*args):
        raise RuntimeError('synthetic details')
    monkeypatch.setattr(monitor,'diagnostic_warning_counts',broken)
    assert scheduler._quality_counts({}) == {'state':'unknown'}
