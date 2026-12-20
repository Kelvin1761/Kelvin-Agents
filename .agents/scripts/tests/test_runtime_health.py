"""Bounded cohort timing and incident attribution. No production inputs or notifications."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runtime_health as R  # noqa: E402
import data_health_daily as D  # noqa: E402

NOW = datetime(2026, 12, 19, 21, 1, tzinfo=ZoneInfo("Australia/Sydney"))


def manifest(root, start, *, state="succeeded", duration=1200, mode="postgame",
             domain="nba", number=1, slot=None, target=None, locked=False):
    target = target or start.date().isoformat()
    label = slot or (start.strftime("postgame-%Y%m%d-%H-%M") if mode == "postgame" else start.strftime("%H:%M"))
    path = root / "runs" / domain / target / mode / quote(label, safe="") / f"attempt-{number}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"domain": domain, "mode": mode, "scheduled_slot": label, "state": state, "attempt": number,
           "target_date": target, "started_at": start.isoformat(),
           "completed_at": None if state == "running" else (start + timedelta(seconds=duration)).isoformat(),
           "operations": [{"status": "skipped_locked"}] if locked else []}
    path.write_text(json.dumps(row))
    return row


def records(root, at=NOW):
    return {s["source"]: s for s in R.check_slots(root, at.timestamp(), nba_logs=root / "logs", tennis_logs=root / "tennis")
            if s["domain"] == "nba"}


def test_slot_separates_tomorrow_pregame_warmup_and_production(tmp_path):
    warmup = NOW.replace(hour=19, minute=0)
    for i in range(7):
        start = warmup - timedelta(days=i)
        manifest(tmp_path, start, duration=600, mode="pregame", state="blocked",
                 target=(start.date() + timedelta(days=1)).isoformat(), locked=True)
    manifest(tmp_path, warmup + timedelta(hours=2), duration=15, mode="pregame", target="2026-12-20")
    mapping = records(tmp_path)
    lock = mapping["19:00 預熱運行時間"]
    assert lock["status"] == "warn" and lock["runtime"]["locked"] == 7
    assert mapping["21:00 賽前運行時間"]["status"] == "ok"


def test_same_slot_retry_stale_and_newer_poll_do_not_clear_failure(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    manifest(tmp_path, start, state="failed", duration=7200)
    manifest(tmp_path, NOW - timedelta(minutes=16), state="dormant", duration=1)
    slot = "18:30 賽後運行時間"
    assert records(tmp_path)[slot]["status"] == "error"
    manifest(tmp_path, NOW - timedelta(minutes=12), state="succeeded", duration=30, number=2,
             slot="postgame-20261219-18-30")
    assert records(tmp_path)[slot]["status"] == "ok"
    assert records(tmp_path, NOW + timedelta(days=3))[slot]["status"] == "dormant"


def test_runtime_slowdown_near_limit_and_stuck(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    slot = "18:30 賽後運行時間"
    for i in range(10):
        manifest(tmp_path, start - timedelta(days=i), duration=3300 if i < 3 else 900)
    alert = records(tmp_path)[slot]
    assert alert["runtime"]["code"] == "slower" and alert["runtime"]["baseline_seconds"] == 900
    manifest(tmp_path, start, duration=6000)
    assert records(tmp_path)[slot]["runtime"]["code"] == "near_limit"
    manifest(tmp_path, start, state="running")
    assert records(tmp_path)[slot]["runtime"]["code"] == "overdue"
    assert records(tmp_path, start + timedelta(minutes=5))[slot]["status"] == "dormant"


def log(root, start, **kwargs):
    directory = root / "logs"
    directory.mkdir(exist_ok=True)
    steps = [{"step": "settlement_evidence", "status": "duplicate", "at": (start + timedelta(seconds=3)).isoformat()},
             {"step": "settlement_ledger_evaluate", "status": "ok", "elapsed_s": 45.4,
              "at": (start + timedelta(seconds=49)).isoformat(), "detail": "private"},
             {"step": "forward_tracker", "status": "failed", "at": (start + timedelta(seconds=154)).isoformat(),
              "error": "personal data not for the diagnostic"},
             {"step": "cannot-print-this", "status": "unknown", "at": (start + timedelta(seconds=180)).isoformat()}]
    data = {"target_date": start.date().isoformat(), "started_at": start.isoformat(),
            "mode": "postgame", "steps": steps, **kwargs}
    p = directory / f"run-{start:%Y%m%d-%H%M%S}-postgame.json"
    p.write_text(json.dumps(data))
    return p


def test_incident_metadata_single_attempt_only_no_text(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    attempt = manifest(tmp_path, start, state="failed", duration=7200)
    log(tmp_path, start + timedelta(seconds=1))
    log(tmp_path, start - timedelta(minutes=15))
    log(tmp_path, start + timedelta(minutes=15), steps=[])
    log(tmp_path, start + timedelta(minutes=25), target_date="2026-12-18")
    info = R.nba_failure_progress(attempt, tmp_path / "logs")
    assert info["limit_s"] == 7200 and info["unobserved_tail_s"] == 7019
    assert len(info["steps"]) == 3
    assert info["steps"][1]["measured_s"] == 45.4 and info["steps"][-1]["gap_since_previous_s"] == 105
    assert not any(k in json.dumps(info) for k in ("cannot-print", "private", "personal"))
    log(tmp_path, start + timedelta(seconds=2))
    assert R.nba_failure_progress(attempt, tmp_path / "logs") is None
    assert records(tmp_path)["賽後步驟同交付"]["runtime"]["code"] == "ambiguous"


def test_dashboard_pending_and_missed_output_despite_green_attempt(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    manifest(tmp_path, start)
    p = log(tmp_path, start)
    key = "賽後步驟同交付"
    issues = records(tmp_path)[key]
    assert issues["status"] == "error" and issues["runtime"]["issues"] == 3
    day = "2026-12-19"
    out = tmp_path / "reviews" / "nba"
    out.mkdir(parents=True)
    report = {"date": day, "domain": "nba", "version": "post-review-sports-v1",
              "generated_at": start.isoformat(), "summary": {"legs": 5},
              "reconciliation": {"ok": True, "legs_settled": 5, "featured_unsettled": 0}}
    (out / f"{day}.json").write_text(json.dumps(report))
    (out / f"{day}.md").write_text("ok")
    (tmp_path / "roi_board.json").write_text(json.dumps({"domains": {k: {"day": day}
                                                         for k in ("nba", "nba_featured")}}))
    d = json.loads(p.read_text())
    d["steps"][2]["status"] = "ok"
    p.write_text(json.dumps(d))
    pending = tmp_path / "state" / f"dashboard_pending_{day}.json"
    pending.parent.mkdir()
    pending.write_text("{}")
    assert "網頁待更新" in records(tmp_path)[key]["error"]
    pending.unlink()
    assert records(tmp_path)[key]["status"] == "ok"
    d['warnings'] = ['slips shadow: TimeoutExpired private_details']
    p.write_text(json.dumps(d))
    warning = records(tmp_path)[key]
    assert warning["status"] == "warn" and "獨立對帳未完成" in warning['error']
    assert "private_details" not in str(warning)
    d['warnings'] = []
    d['steps'].append({'step': 'slips_shadow', 'status': 'incomplete', 'at': d['steps'][-1]['at']})
    p.write_text(json.dumps(d))
    warning = records(tmp_path)[key]
    assert warning['runtime']['code'] == 'shadow_unverified' and '資料未齊' in warning['error']
    d['steps'][-1]['status'] = 'matched'
    p.write_text(json.dumps(d))
    assert records(tmp_path)[key]['status'] == 'ok'


def test_broken_and_future_attempts_do_not_claim_success(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    manifest(tmp_path, start)
    path = next(tmp_path.rglob("attempt-1.json"))
    path.write_text("partial")
    assert records(tmp_path)["排程紀錄"]["status"] == "error"
    manifest(tmp_path, start, state="failed", duration=7200)
    manifest(tmp_path, start + timedelta(days=1), state="succeeded")
    assert records(tmp_path)["18:30 賽後運行時間"]["status"] == "error"


def test_alert_escalates_once_and_heals_only_on_verification(tmp_path, monkeypatch):
    import types
    sent = []
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    def send(msg, audience):
        sent.append((msg, audience))
        return {"ok": True, "status": "sent", "sent_parts": 1}
    monkeypatch.setitem(sys.modules, "racing_telegram", types.SimpleNamespace(send_message=send))
    monkeypatch.setitem(sys.modules, "research_update_worker", types.SimpleNamespace(launch=lambda *a, **k: None))
    for status in ("warn", "warn", "error", "error", "dormant", "ok", "ok"):
        rep = {"date": "2026-12-19", "summary": {"dead_sources": 0, "field_alerts": 0,
               "stale_jobs": 0, "dormant_domains": []}, "sources": [], "field_alerts": {},
               "coverage_gaps": {}, "stale_jobs": [], "runtime_checks": [
                   R._metric("nba", "18:30 賽後", status, "測試", code="test")]}
        D.write_and_notify(rep, telegram=True)
    assert len(sent) == 3 and all(a == "primary" for _, a in sent)
    assert "已恢復" in sent[-1][0]



def test_build_checks_real_slot_with_epoch_or_aware_clock(tmp_path, monkeypatch):
    start = NOW.replace(hour=18, minute=30)
    manifest(tmp_path, start)
    log(tmp_path, start).write_text("{")
    monkeypatch.setattr(R, "_nba_logs", lambda: tmp_path / "logs")
    monkeypatch.setattr(R.job_freshness, "TLOG", tmp_path / "tennis")
    monkeypatch.setattr(D, "control_root", lambda: tmp_path)
    for func in ("build_sources", "check_sources", "tennis_output_checks", "schedule_freshness", "hk_exotic_field_checks"):
        monkeypatch.setattr(D, func, lambda *a, **k: [])
    for func in ("coverage_gaps", "field_alerts"):
        monkeypatch.setattr(D, func, lambda *a, **k: {})
    monkeypatch.setattr(D, "tennis_round_check", lambda now: {"domain": "tennis", "source": "test", "status": "ok"})
    monkeypatch.setattr(D, "au_sectional_check", lambda now: {"domain": "au", "source": "test", "status": "ok"})
    for at in (NOW, NOW.timestamp()):
        rep = D.build(now=at)
        events = {r["source"]: r for r in rep["runtime_checks"] if r["domain"] == "nba"}
        assert rep["date"] == "2026-12-19"
        assert events["賽後步驟同交付"]["runtime"]["code"] == "unreadable"
        assert events["18:30 賽後運行時間"]["status"] == "ok"
        assert not rep["summary"]["ok"]


def test_yesterday_green_cannot_heal_a_missed_slot(tmp_path):
    start = NOW.replace(hour=18, minute=30) - timedelta(days=1)
    manifest(tmp_path, start)
    before = records(tmp_path, NOW.replace(hour=18))["18:30 賽後運行時間"]
    after = records(tmp_path)["18:30 賽後運行時間"]
    assert before["status"] == "ok" and after["runtime"]["code"] == "missed"


def test_manual_write_and_replay_do_not_launch_or_replace_live_health(tmp_path, monkeypatch):
    import types
    invoked = []
    monkeypatch.setitem(sys.modules, "research_update_worker", types.SimpleNamespace(
        launch=lambda *a, **k: invoked.append(k)))
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    report = {"date": "2026-12-19", "summary": {"ok": True}}
    D.write_and_notify(report, telegram=False)
    path = tmp_path / "data_health/latest.json"
    before = path.read_bytes()
    monkeypatch.setattr(D, "build", lambda day: {"date": day, "summary": {"ok": True}})
    assert D.main(["--write", "--telegram", "--json", "--date", "2001-01-01"]) == 0
    assert path.read_bytes() == before and not invoked
    assert json.loads((path.parent / "replays/2001-01-01.json").read_text())["replay"]


def test_racecard_rollover_uses_hong_kong_date_and_never_claims_recovery():
    source = "runtime:hkjc:港馬組合出賽名單"
    a, b = source + " 2026-12-19_ShaTin", source + " 2026-12-20_HappyValley"
    opened = {k: "2026-12-19" for k in (a, b, source, "runtime:nba:18:30 賽後")}
    cur = {}
    D._retire_old_hk_cards({}, opened, cur)
    D._retire_old_hk_cards({"hk_date": "2026-12-19"}, opened, cur)
    assert not cur
    cur[b] = "bad"
    D._retire_old_hk_cards({"hk_date": "2026-12-20"}, opened, cur)
    assert cur == {a: "gone", b: "bad", source: "gone"}


def test_hk_fields_readonly_and_isolate_corrupt_meeting(tmp_path, monkeypatch):
    import types
    hk, runs = tmp_path / "hk", tmp_path / "runs"
    runs.mkdir()
    cards = ("2026-12-19_HappyValley", "2026-12-20_ShaTin")
    for day in cards:
        path = hk / day / "HKJC_Exotic_Shadow.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"schema_version": 1, "meeting": day,
                                    "prediction": {"races": {"1": {}, "10": {}}}}))
    (hk / cards[0] / path.name).write_text("{")
    before = path.read_bytes()
    veto = {"10": "changed_field"}
    def refresh(doc, rows, now, day, quote_races):
        assert rows == [] and quote_races == set()
        assert day == doc["meeting"].split("_")[0] and now.tzinfo is not None
        doc["touch"] = True
    monkeypatch.setitem(sys.modules, "hkjc_exotic_shadow", types.SimpleNamespace(
        checked_quote_vetoes=lambda *args: veto, refresh_prices=refresh))
    left, right = D.hk_exotic_field_checks(NOW.timestamp(), root=hk, runs=runs)
    assert left["status"] == "error" and left["source"].endswith(cards[0])
    assert right["status"] == "warn" and right["runtime"]["races"] == [10]
    assert "第 10 場馬匹有變" in right["error"]
    veto.clear()
    assert D.hk_exotic_field_checks(NOW.timestamp(), root=hk, runs=runs)[1]["status"] == "ok"
    assert path.read_bytes() == before


def test_hk_future_missing_seal_is_not_a_pass_and_due_day_is_an_error(tmp_path, monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, "hkjc_exotic_shadow", types.SimpleNamespace(
        checked_quote_vetoes=None, refresh_prices=None))
    for day in ("2026-12-19", "2026-12-20"):
        (tmp_path / (day + "_ShaTin")).mkdir()
    values = D.hk_exotic_field_checks(NOW.timestamp(), root=tmp_path, runs=tmp_path)
    assert [r["status"] for r in values] == ["error", "dormant"]
    assert values[1]["runtime"]["code"] == "waiting"


def _night(day='2026-12-18', slot='23:00', *, deployed=True, errors=None, finished=True):
    start = datetime.fromisoformat(day + 'T' + slot + ':04+11:00')
    target = (start.date() + timedelta(days=1)).isoformat()
    lines = [f"Starting NIGHT {slot} for {target}. run_source=launchd mode=night",
             "Analysis complete. matches=8 valid=8 props=0"]
    lines.extend(errors or [])
    if deployed:
        lines.append('Dashboard deploy: {"attempted": true, "status": "deployed"}')
    if finished:
        lines.append(f"NIGHT {slot}: done, +0 精選")
    return "".join(f"[{(start+timedelta(minutes=i*16)).isoformat()}] {line}\n" for i, line in enumerate(lines))


def test_tennis_nights_require_both_passes_despite_daily_log_updates(tmp_path):
    log = tmp_path / "tennis_daily_schedule.log"
    log.write_text(_night() + "[2026-12-19T09:00:00+11:00] Scheduled workflow complete.\n")
    now = NOW.replace(hour=7, minute=45)
    early, late = R.tennis_nights(now.timestamp(), directory=tmp_path)
    assert early["runtime"]["code"] == "night_missed" and late["status"] == "ok"
    assert late["runtime"]["target"] == "2026-12-19"
    log.write_text(_night(slot='21:00') + _night(deployed=False))
    early, late = R.tennis_nights(now.timestamp(), directory=tmp_path)
    assert early["status"] == "ok" and late["runtime"]["code"] == "night_partial"


def test_night_failures_cannot_be_healed_by_done_line_or_leak_rank_data(tmp_path):
    p = tmp_path / "tennis_daily_schedule.log"
    start = _night(errors=['WARNING: 2 source(s) failed: RankingIdentityHoldError: ranking identity holds: imported=100 held=3 player=PRIVATE'])
    lines = start.splitlines(keepends=True)
    p.with_suffix('.log.1').write_text("".join(lines[:2]))
    p.write_text("".join(lines[2:]))
    now = NOW.replace(hour=7)
    late = R.tennis_nights(now.timestamp(), directory=tmp_path)[1]
    assert late["runtime"]["held"] == 3 and late["status"] == "warn"
    assert 'PRIVATE' not in json.dumps(late)
    p.write_text(_night(errors=['精選 23:00 failed: network issue']))
    assert R.tennis_nights(now.timestamp(), directory=tmp_path)[1]["status"] == "error"
    p.write_text("[2026-12-18T23:40:05+11:00] NIGHT 23:00: scheduler busy for 40 min; giving up.\n")
    assert R.tennis_nights(now.timestamp(), directory=tmp_path)[1]["runtime"]["code"] == "night_locked"


def test_night_still_running_and_expired_and_future_done(tmp_path):
    p = tmp_path / "tennis_daily_schedule.log"
    p.write_text(_night(day="2026-12-19", slot="21:00"))
    assert R.tennis_nights(NOW.timestamp(), directory=tmp_path)[0]["status"] == "dormant"
    p.write_text(_night(day="2026-12-19", slot="21:00", finished=False))
    later = NOW + timedelta(hours=3)
    assert R.tennis_nights(later.timestamp(), directory=tmp_path)[0]["runtime"]["code"] == "night_unfinished"
    p.write_text(_night(day="2026-12-19", slot="21:00").replace("for 2026-12-20", "for 2026-12-19"))
    assert R.tennis_nights(later.timestamp(), directory=tmp_path)[0]["status"] == "error"


def _daily_snapshot(path, records, *, at=NOW, scheduled=True):
    directory = path / "data_health"
    directory.mkdir(exist_ok=True)
    data = {"scheduled_check": scheduled, "date": at.date().isoformat(), "generated_at": at.isoformat(),
            "runtime_checks": list(records.values())}
    (directory / "latest.json").write_text(json.dumps(data))


def test_preventive_rechecks_same_slot_and_never_forwards_report_text(tmp_path):
    start = NOW.replace(hour=19, minute=0)
    for i in range(R.job_freshness.LOCK_STARVATION_STREAK):
        t = start - timedelta(days=i)
        manifest(tmp_path, t, duration=600, state="blocked", mode="pregame", locked=True,
                 target=(t.date() + timedelta(days=1)).isoformat())
    current = records(tmp_path)
    current["19:00 預熱運行時間"]["error"] = "PRIVATE"
    _daily_snapshot(tmp_path, current)
    result, = R.preventive_diagnostics(tmp_path, NOW.timestamp())
    assert result["label"] == "nba-wong-choi.warmup"
    assert "PRIVATE" not in json.dumps(result)
    assert result["cause"]["error"] == "19:00-locked"
    assert not R.preventive_diagnostics(tmp_path, (NOW + timedelta(hours=7)).timestamp())
    assert not R.preventive_diagnostics(tmp_path, (NOW - timedelta(seconds=1)).timestamp())
    _daily_snapshot(tmp_path, current, scheduled=False)
    assert not R.preventive_diagnostics(tmp_path, NOW.timestamp())
    _daily_snapshot(tmp_path, current)
    manifest(tmp_path, NOW - timedelta(minutes=30), duration=45, target="2026-12-20",
             mode="pregame", slot="19:00", number=2)
    assert not R.preventive_diagnostics(tmp_path, NOW.timestamp())


def test_preventive_requires_repetition_and_fresh_evidence(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    for i in range(8):
        manifest(tmp_path, start - timedelta(days=i), duration=6500 if i == 0 else 120)
    _daily_snapshot(tmp_path, records(tmp_path))
    assert not R.preventive_diagnostics(tmp_path, NOW.timestamp())
    for i in range(1, 3):
        manifest(tmp_path, start - timedelta(days=i), duration=6300)
    _daily_snapshot(tmp_path, records(tmp_path))
    result, = R.preventive_diagnostics(tmp_path, NOW.timestamp())
    assert result["cause"]["error"] == "18:30-near_limit"
    manifest(tmp_path, start - timedelta(days=1), duration=6300, state="failed")
    assert not R.preventive_diagnostics(tmp_path, NOW.timestamp())
    for i in range(3):
        manifest(tmp_path, start - timedelta(days=i), duration=1600)
    _daily_snapshot(tmp_path, records(tmp_path))
    result, = R.preventive_diagnostics(tmp_path, NOW.timestamp())
    assert result["cause"]["error"] == "18:30-slower"


def test_tennis_rounds_exclude_delisted_and_only_advance_after_card(tmp_path):
    import sqlite3
    db = tmp_path / "fixture.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE matches (match_date TEXT, round TEXT, fixture_status TEXT);
        CREATE TABLE featured_run_log (match_date TEXT, run_label TEXT, ran_at TEXT);
        INSERT INTO matches VALUES ('2026-12-19', 'SF', 'ACTIVE'), ('2026-12-20', '', 'ACTIVE'),
            ('2026-12-20','UNKNOWN','ACTIVE'), ('2026-12-20','SF','NOT_LISTED');
        INSERT INTO featured_run_log VALUES ('2026-12-20','21:00','2026-12-19T10:25:00Z');
    """)
    conn.close()
    first = D.tennis_round_check(NOW.timestamp(), db=db)
    assert first["status"] == "ok" and first["runtime"]["target"] == "2026-12-19"
    second = D.tennis_round_check((NOW + timedelta(hours=1)).timestamp(), db=db)
    assert second["status"] == "warn"
    assert second["runtime"] == {"target": "2026-12-20", "samples": 2, "filled": 0,
                                 "excluded": 1, "code": "round_coverage",
                                 "round_performance_recognised": 0, "present_but_unrecognised": 0}
    assert first["runtime"]["round_performance_recognised"] == 1
    assert D.tennis_round_check(NOW.timestamp(), db=tmp_path / "missing.db")["status"] == "error"


def test_slot_catalog_follows_control_plane_and_installed_midday(monkeypatch):
    monkeypatch.setattr(R.job_freshness, "_midday_slot", lambda: "12:35")
    monkeypatch.setattr(R.job_freshness, "NBA_FINAL_REFRESH_SLOTS", ("06:40", "10:50"))
    slots, jobs = R._slot_catalog()
    assert "12:35" in slots["au"]["morning"] and "12:00" not in slots["au"]["morning"]
    assert jobs["au", "morning", "12:35"] == "midday"
    assert jobs["nba", "pregame", "10:50"] == "final-refresh"
    assert "21:45" not in slots["nba"]["pregame"] and "06:30" not in slots["nba"]["pregame"]
    assert "23:30" in slots["hkjc"]["prerace"] and "00:15" in slots["hkjc"]["watch"]
    assert "recovery" not in slots["tennis"]
    assert all(domain + "-wong-choi." + role in R.job_freshness.REGISTRY
               for (domain, mode, slot), role in jobs.items())
    monkeypatch.setattr(R.job_freshness, "_midday_slot", lambda: None)
    assert len(R._slot_catalog()[0]["au"]["morning"]) == 1


def test_missing_individual_slot_survives_later_sibling_and_dormant_is_evidence(tmp_path):
    t = NOW.replace(hour=10, minute=0)
    manifest(tmp_path, t, mode="pregame", state="dormant", duration=2)
    manifest(tmp_path, t - timedelta(days=4), mode="pregame", slot="08:30")
    manifest(tmp_path, t + timedelta(minutes=90), mode="pregame")
    row = records(tmp_path)["固定時段覆蓋"]
    assert row["status"] == "warn" and "08:30" in row["error"]
    assert "10:00" not in row["error"] and "11:30" not in row["error"]
    for mode, slots in R.SLOTS["nba"].items():
        for slot in slots:
            manifest(tmp_path, t - timedelta(days=1), mode=mode, slot=slot, state="dormant", duration=1)
    assert records(tmp_path)["固定時段覆蓋"]["status"] == "ok"


def test_hk_success_can_still_lose_comparison_and_unrelated_slot_never_heals_it(tmp_path):
    def write(day, slot, result=None, seconds=900):
        start = NOW.replace(hour=8, minute=0) - timedelta(days=day)
        row = manifest(tmp_path, start, duration=1200, domain="hkjc", mode="prerace", slot=slot)
        step = {"name": "scratched_shadow", "seconds": seconds}
        if result:
            step["result"] = result
        row["operations"] = [{"detail": {"source_payload": {"steps": [step], "log": "PRIVATE"}}}]
        file = tmp_path / "runs" / "hkjc" / row["target_date"] / "prerace" / quote(slot, safe="") / "attempt-1.json"
        file.write_text(json.dumps(row))

    def metric():
        groups, bad = R._runs(tmp_path, "hkjc", NOW.timestamp())
        assert bad == 0
        return R._hk_comparison_check(groups, NOW.timestamp())

    write(1, "11:00")
    assert metric()["runtime"]["code"] == "comparison_budget"
    for result in ("mismatch", "timeout", "failed"):
        write(0, "08:00", result, 32)
        row = metric()
        assert row["status"] == "warn" and "PRIVATE" not in json.dumps(row)
        assert row["runtime"]["issues"] == 2 and row["runtime"]["code"] == "comparison_" + result
    write(0, "08:00", "outside_window", 0)
    assert metric()["runtime"]["code"] == "comparison_budget"
    write(0, "08:00", "complete", 82)
    assert metric()["status"] == "ok"
    write(0, "08:00", None, 82)
    assert metric()["status"] == "dormant"


def test_night_checks_predictions_and_separates_expected_exclusions(tmp_path):
    p = tmp_path / "tennis_daily_schedule.log"
    def show(target="2026-12-19", warnings=0, **counts):
        health = dict(date=target, analysed=38, priced=42, severity="ok", source_warnings=warnings,
                      quality=dict(predicted=38, doubles=4, unknown_private_key="PRIVATE", **counts))
        p.write_text(_night(errors=["HEALTH_JSON " + json.dumps(health)]))
        return R.tennis_nights(NOW.replace(hour=7).timestamp(), directory=tmp_path)[1]
    good = show()
    assert good["status"] == "ok" and "4 場雙打排除" in good["error"] and "38 場有預測" in good["error"]
    assert "PRIVATE" not in str(good)
    poor = show(warnings=53, conflicts=361, serve_age_days=216, missing_families=1)
    assert poor["status"] == "warn" and poor["runtime"]["conflicts"] == 361
    assert poor["runtime"]["source_warnings"] == 53 and "216 日" in poor["error"]
    sampled = show(warnings=53, conflicts=361, conflict_examples=50, serve_age_days=216, missing_families=1)
    assert sampled["runtime"]["conflicts"] == 361 and sampled["runtime"]["conflict_examples"] == 50
    assert "53 項來源提示之中有 50 個身份衝突例子" in sampled["error"]
    assert show(warnings=1, conflict_examples=2)["status"] == "error"
    assert show(warnings=53, missing_predictions=1)["runtime"]["code"] == "night_missing"
    assert show(skipped_error=1)["status"] == "error"
    assert show(target="2026-12-17")["status"] == "error"
    assert show(started=-1)["status"] == "error"


def test_conflicts_alone_warn_without_triggering_preventive_repair(tmp_path, monkeypatch):
    log = tmp_path / 'tennis_daily_schedule.log'
    def check(conflicts):
        sample = {'date': '2026-12-19', 'source_errors': 0, 'source_warnings': 0,
                  'quality': {'predicted': 8, 'conflicts': conflicts}}
        log.write_text(_night(errors=['HEALTH_JSON ' + json.dumps(sample)]))
        return R.tennis_nights(NOW.replace(hour=7).timestamp(), directory=tmp_path)[1]
    assert check(0)['status'] == 'ok'
    row = check(6)
    assert row['status'] == 'warn' and row['runtime']['code'] == 'night_source'
    assert row['runtime']['conflicts'] == 6 and '6 項低級別賽事身份衝突' in row['error']
    report = {'date': NOW.date().isoformat(), 'generated_at': NOW.isoformat(),
              'scheduled_check': True, 'runtime_checks': [row]}
    folder = tmp_path / 'data_health'
    folder.mkdir()
    (folder / 'latest.json').write_text(json.dumps(report))
    def unexpected_scan(*args):
        raise AssertionError('conflict warning must not enter preventive repair')
    monkeypatch.setattr(R, '_runs', unexpected_scan)
    assert R.preventive_diagnostics(tmp_path, NOW.timestamp()) == []


def test_night_warning_category_change_retries_and_rearms_without_count_spam(tmp_path, monkeypatch):
    import types
    sent = []
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    def send(msg, audience):
        assert audience == "primary"
        sent.append(msg)
        return {"ok": len(sent) != 2, "status": "sent" if len(sent) != 2 else "failed",
                "sent_parts": int(len(sent) != 2)}
    monkeypatch.setitem(sys.modules, "racing_telegram", types.SimpleNamespace(send_message=send))
    def tick(age, missing):
        metric = R._metric("tennis", "23:00 主精選", "warn", "網球測試",
                           code="night_source", serve_age_days=age, missing_families=missing)
        D.write_and_notify({"date": "2026-12-19",
                            "summary": {"dead_sources": 0, "field_alerts": 0,
                                        "stale_jobs": 0, "dormant_domains": []},
                            "sources": [], "field_alerts": {}, "coverage_gaps": {}, "stale_jobs": [],
                            "runtime_checks": [metric]}, telegram=True)
    tick(215, 0)
    tick(216, 0)
    assert len(sent) == 1
    tick(217, 1)
    tick(218, 1)
    tick(219, 2)
    assert len(sent) == 3
    tick(220, 0)
    tick(221, 1)
    assert len(sent) == 4


def _nba_ready_case(tmp_path, *, attempt_state='succeeded'):
    start = NOW.replace(hour=18, minute=30)
    manifest(tmp_path, start, state=attempt_state, duration=7200 if attempt_state == 'failed' else 1200)
    path = log(tmp_path, start)
    out = tmp_path / 'reviews' / 'nba'
    out.mkdir(parents=True)
    day = start.date().isoformat()
    (out / f'{day}.json').write_text(json.dumps({'date': day, 'domain': 'nba',
        'version':'post-review-sports-v1', 'generated_at': start.isoformat(),
        'summary': {'legs': 5}, 'reconciliation': {'ok': True, 'legs_settled': 5, 'featured_unsettled': 0}}))
    (out / f'{day}.md').write_text('synthetic')
    (tmp_path / 'roi_board.json').write_text(json.dumps({'domains': {
        'nba': {'day': day}, 'nba_featured': {'day': day}}}))
    return start, path


def test_nba_missing_forward_is_not_proven_and_old_slips_not_fabricated(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    data['steps'] = [s for s in data['steps'] if s['step'] != 'forward_tracker']
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] == 'error' and '前向追蹤沒有完成證據' in result['error']
    assert result['runtime']['forward_evidence'] == 'unverified'
    assert result['runtime']['slips_evidence'] == 'missing'
    data['steps'].append({'step': 'forward_tracker', 'status': 'ok', 'at': (start + timedelta(seconds=10)).isoformat()})
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] == 'ok' and result['runtime']['code'] == 'verified_partial'
    assert result['runtime']['forward_evidence'] == 'legacy_unverified' and result['runtime']['slips_evidence'] == 'missing'


def test_nba_slips_independent_matched_needs_counters_and_same_attempt(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    data['steps'][2]['status'] = 'ok'
    data['steps'].append({'step': 'market_ledger', 'status': 'ok', 'action': 'settle',
                          'at': (start + timedelta(seconds=12)).isoformat()})
    sample = {'step': 'slips_shadow', 'status': 'matched', 'at': (start + timedelta(seconds=15)).isoformat(),
              'differences': 0, 'incomplete_reasons': 0}
    data['steps'].append(sample)
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] == 'ok' and result['runtime']['code'] == 'verified_partial'
    assert result['runtime']['slips_evidence'] == 'verified'
    for field, value in (('differences', 1), ('incomplete_reasons', 1)):
        data['steps'][-1] = {**sample, field: value}
        path.write_text(json.dumps(data))
        assert records(tmp_path)['賽後步驟同交付']['status'] == 'warn'
    data['steps'][-1] = {**sample, 'at': (start + timedelta(hours=1)).isoformat()}
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['runtime']['slips_evidence'] != 'verified'


def test_nba_future_forward_proof_and_timeout_remain_visible(tmp_path):
    start, path = _nba_ready_case(tmp_path, attempt_state='failed')
    data = json.loads(path.read_text())
    data['steps'][2].update(status='ok', at=(start + timedelta(hours=3)).isoformat())
    path.write_text(json.dumps(data))
    result = records(tmp_path)
    assert result['賽後步驟同交付']['runtime']['forward_evidence'] == 'unverified'
    assert result['賽後步驟同交付']['status'] == 'error'
    assert result['18:30 賽後運行時間']['status'] == 'error'


def test_nba_contradictory_warning_is_not_overwritten_by_matching_step(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    data['steps'][2]['status'] = 'ok'
    data['steps'].append({'step': 'market_ledger', 'status': 'ok', 'action': 'settle',
                          'at': (start + timedelta(seconds=12)).isoformat()})
    data['steps'].append({'step': 'slips_shadow', 'status': 'matched',
                          'at': (start + timedelta(seconds=15)).isoformat(),
                          'differences': 0, 'incomplete_reasons': 0})
    data['warnings'] = ['slips shadow: synthetic failure']
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] == 'warn' and result['runtime']['slips_evidence'] == 'incomplete'
    assert 'synthetic failure' not in str(result)


def test_nba_forward_step_ok_with_partial_summary_is_not_full_success(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    data['steps'][2].update(status='ok', summary='Synthetic arm ⚠️')
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] == 'error' and result['runtime']['forward_evidence'] == 'partial'
    assert 'Synthetic arm' not in str(result)


def _synthetic_forward_receipt(**overrides):
    return {**{'version': 1, 'active_total': 2, 'active_checked': 2, 'active_deferred': 0,
               'active_failed': 0, 'active_unknown': 0, 'stopped_total': 1, 'stopped_verified': 1,
               'stopped_unverified': 0, 'registered_total': 2, 'registered_errors': 0,
               'registered_mode': 'deferred', 'board_published': True, 'board_error_rows': 0,
               'notifications': 'unverified'}, **overrides}


def test_nba_structured_forward_receipt_distinguishes_checked_from_background(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    data['steps'][2].update(status='ok', tracker_receipt=_synthetic_forward_receipt())
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] == 'ok'
    assert result['runtime']['forward_evidence'] == 'deferred'
    assert result['runtime']['forward_sync'] == 'checked'
    assert result['runtime']['forward_board'] == 'published'
    assert result['runtime']['forward_registered'] == 'deferred'


def test_nba_forward_receipt_failures_and_invalid_are_not_verified(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    for change in ({'active_checked': 1, 'active_failed': 1}, {'board_published': False},
                   {'stopped_verified': 0, 'stopped_unverified': 1}, {'registered_errors': 1}):
        data['steps'][2].update(status='ok', tracker_receipt=_synthetic_forward_receipt(**change))
        path.write_text(json.dumps(data))
        result = records(tmp_path)['賽後步驟同交付']
        assert result['status'] == 'error' and result['runtime']['forward_evidence'] == 'partial'
    for change in ({'active_total': 100}, {'version': 2}, {'version': True}, {'active_failed': True},
                   {'registered_mode': 'complete'}):
        data['steps'][2].update(status='ok', tracker_receipt=_synthetic_forward_receipt(**change))
        path.write_text(json.dumps(data))
        result = records(tmp_path)['賽後步驟同交付']
        assert result['runtime']['forward_evidence'] == 'legacy_unverified'
        assert result['runtime']['forward_board'] == 'unverified'


def test_nba_published_error_rows_and_asynchronous_scan_are_not_full_success(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    data['steps'][2].update(status='ok', tracker_receipt=_synthetic_forward_receipt(board_error_rows=1))
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['runtime']['forward_evidence'] == 'partial'
    assert result['status'] == 'error'
    assert result['runtime']['forward_board'] == 'published_with_errors'
    assert result['runtime']['forward_registered'] == 'deferred'


def _review_inputs(root, start, *, complete=False):
    day = start.date().isoformat()
    folder = root / "reviews" / "nba"
    folder.mkdir(exist_ok=True, parents=True)
    numeric = {"domain": "nba", "version": "post-review-sports-v1", "date": day,
               "generated_at": (start + timedelta(minutes=17)).isoformat(),
               "summary": {"legs": 1}, "reconciliation": {"ok": True, "legs_settled": 1, "featured_unsettled": 0}}
    (folder / f"{day}.json").write_text(json.dumps(numeric))
    if complete:
        ai = {"version": "review-ai-v2", "domain": "nba", "date": day, "status": "ok",
              "generated_at": (start + timedelta(minutes=22)).isoformat(), "narrative": "test-only-text"}
        (folder / f"{day}.ai.json").write_text(json.dumps(ai))
    return folder


def test_review_uses_sydney_day_and_only_closed_attempts(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    manifest(tmp_path, start, state="running")
    folder = _review_inputs(tmp_path, start)
    key = "每日 AI 覆盤"
    assert key not in records(tmp_path)
    manifest(tmp_path, start, state="failed")
    at = NOW + timedelta(hours=4)
    row = records(tmp_path, at)[key]
    assert row["status"] == "warn" and row["runtime"]["code"] == "ai_missing"
    assert not (folder / "2026-12-19.ai.json").exists()
    (folder / ".2026-12-19.ai.lock").touch()
    assert records(tmp_path, at)[key]["status"] == "dormant"
    (folder / ".2026-12-19.ai.lock").unlink()
    _review_inputs(tmp_path, start, complete=True)
    row = records(tmp_path, at)[key]
    assert row["status"] == "ok" and "test-only-text" not in str(row)
    assert key not in records(tmp_path, at + timedelta(days=2))


def test_review_one_good_day_does_not_hide_yesterday(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    for i in (0, 1):
        day_start = start - timedelta(days=i)
        manifest(tmp_path, day_start)
        _review_inputs(tmp_path, day_start, complete=not i)
    row = records(tmp_path)["每日 AI 覆盤"]
    assert row["status"] == "warn" and "2026-12-18" in row["error"]
    assert row["runtime"]["affected_days"] == 1


def test_invalid_numeric_does_not_blame_ai_or_hide_postgame(tmp_path):
    manifest(tmp_path, NOW.replace(hour=18, minute=30))
    mapping = records(tmp_path)
    row = mapping["每日 AI 覆盤"]
    assert row["status"] == "dormant" and row["runtime"]["code"] == "numeric_missing"
    assert mapping["賽後步驟同交付"]["status"] == "error"


def test_production_manifest_coverage_and_redaction(tmp_path, monkeypatch):
    from nba.nba_daily_auto import nba_production_context as C, nba_production_health as H
    day = NOW.date().isoformat()
    def check():
        return R._nba_seal(tmp_path, tmp_path, tmp_path, day, NOW)
    assert check()['runtime']['code'] == 'seal_context_missing'
    monkeypatch.setattr(C, 'collect', lambda *a: {
        'status': 'context_available', 'run_context': [{'secret': 'identifier'}]})
    for payload, state, code in [
            ({'status': 'zero_games'}, 'dormant', 'seal_no_games'),
            ({'status': 'covered', 'sealed_games': 7}, 'ok', 'seal_covered'),
            ({'status': 'unverified', 'reason': 'untrusted_starts',
              'sealed_games': 7, 'missing_starts': 2}, 'warn', 'seal_start_unverified'),
            ({'status': 'partial'}, 'warn', 'seal_partial'),
            ({'status': 'missing'}, 'error', 'seal_missing'),
            ({'status': 'unverified', 'reason': 'secret'}, 'warn', 'seal_unverified')]:
        monkeypatch.setattr(H, 'inspect', lambda *a, **kw: payload)
        result = check()
        assert result['status'] == state and result['runtime']['code'] == code
        assert 'secret' not in str(result) and 'identifier' not in str(result)
    def fail(*args, **kw):
        raise RuntimeError('secret')
    monkeypatch.setattr(H, 'inspect', fail)
    result = check()
    assert result['runtime']['code'] == 'seal_unreadable' and 'secret' not in str(result)


def test_overnight_production_only_after_a_closed_slot(tmp_path, monkeypatch):
    def check():
        return R._nba_seals(tmp_path, tmp_path, groups, NOW.timestamp(), tmp_path)
    monkeypatch.setattr(R, '_nba_seal', lambda root, logs, live, day, at, **kw: day)
    row = {'target': '2026-12-20', 'state': 'succeeded'}
    groups = {('pregame', '19:00'): [row], ('pregame', '06:30'): [row]}
    assert check() == ['2026-12-19']
    groups['pregame', '21:00'] = [dict(row, state='running')]
    assert check() == ['2026-12-19']
    groups['pregame', '21:00'] = [row]
    assert check() == ['2026-12-19', '2026-12-20']


def test_tennis_round_check_separates_source_text_from_performance_feature(tmp_path):
    import sqlite3
    db = tmp_path / "rounds.sqlite"
    conn = sqlite3.connect(db)
    try:
        conn.executescript("""
            CREATE TABLE matches (match_date TEXT, round TEXT, fixture_status TEXT);
            CREATE TABLE featured_run_log (match_date TEXT, run_label TEXT, ran_at TEXT);
            INSERT INTO matches VALUES ('2026-12-19', 'R16', 'NOT_LISTED');
        """)
        conn.executemany("INSERT INTO matches VALUES ('2026-12-19',?,'ACTIVE')",
                         [(v,) for v in ('round of 16', 'sf', 'Q1', 'R1', 'Round 1', 'Group Stage')])
        conn.commit()
    finally:
        conn.close()
    found = D.tennis_round_check(NOW.timestamp(), db=db)
    assert found["status"] == "ok"  # the existing source-presence check
    assert found["runtime"]["samples"] == found["runtime"]["filled"] == 6
    assert found["runtime"]["excluded"] == 1
    assert found["runtime"]["round_performance_recognised"] == 2
    assert found["runtime"]["present_but_unrecognised"] == 4
    assert "輪次表現可辨認 2 場" in found["error"]


def test_featured_receipts_require_valid_timing_counts_and_explicit_success(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    original = json.loads(path.read_text())
    valid = (start + timedelta(seconds=45)).isoformat()
    at = {'at': valid}
    good = dict(at, step='featured_coverage', status='observed', observed=3, reason='picks_seen', coverage='unverified')
    failed = dict(at, step='featured_postgame', status='failed', reason='tracking_read_failed', error='PRIVATE')
    def check(*extra):
        steps = [dict(s, status='ok') if s['step']=='forward_tracker' else s for s in original['steps']]
        path.write_text(json.dumps({**original, 'steps': steps + list(extra)}))
        row = records(tmp_path)['賽後步驟同交付']
        assert 'PRIVATE' not in str(row)
        return row['status'], row['runtime']['featured_evidence']
    assert check() == ('ok', 'legacy_unknown')
    assert check(failed) == ('error', 'read_failed')
    assert check(good) == ('warn', 'observed_partial')
    assert check(dict(good, coverage='verified')) == ('ok', 'observed')
    assert check(dict(good, status='unknown', observed=0, reason='empty_unproven')) == ('warn', 'unknown')
    assert check(dict(good, status='conflict')) == ('error', 'conflict')
    assert check(dict(good, coverage='verified', status='zero_verified', reason='no_games', observed=0)) == ('ok', 'zero_verified')
    assert check(dict(good, coverage='unverified', status='zero_verified', reason='no_games', observed=0)) == ('warn', 'unknown')
    for faulty in (dict(good, observed=True), dict(good, observed=0), dict(good, reason='empty_unproven'),
                   dict(good, at=''), dict(good, at=(start - timedelta(seconds=10)).isoformat())):
        assert check(faulty) == ('warn', 'unknown')
    assert check(good, dict(failed, reason='render_failed')) == ('error', 'render_failed')
    assert check(failed, good) == ('error', 'read_failed')


def test_featured_recheck_does_not_heal_failure_without_timely_proof():
    start = NOW.timestamp()
    at = NOW.isoformat()
    good = dict(at=at, step='featured_coverage', status='observed', observed=1, reason='picks_seen', coverage='unverified')
    rendered = dict(at=at, step='featured_postgame', status='ok', reason='archived_render_check')
    def rerun(prior, *steps):
        return R._featured_attempt(prior, {'steps': steps}, start, start+60)
    assert rerun('read_failed') == 'read_failed'
    assert rerun('read_failed',good,good) == 'read_failed'
    assert rerun('read_failed',dict(good, at='invalid')) == 'read_failed'
    assert rerun('read_failed',good) == 'observed_partial'
    assert rerun('render_failed',good) == 'render_failed'
    assert rerun('render_failed',good,rendered) == 'observed_partial'
    assert rerun('conflict',dict(good, observed=-1)) == 'conflict'


def test_delivery_requires_correct_version_time_and_consistent_reconciliation(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    logdata = json.loads(path.read_text())
    logdata['steps'][2]['status'] = 'ok'
    path.write_text(json.dumps(logdata))
    report = tmp_path / 'reviews' / 'nba' / (start.date().isoformat()+'.json')
    data = json.loads(report.read_text())
    assert records(tmp_path)['賽後步驟同交付']['status'] == 'ok'
    for edits in ({'version': 'unexpected'}, {'generated_at': (NOW+timedelta(seconds=1)).isoformat()},
                  {'generated_at': ''}, {'summary':{'legs':True}}):
        report.write_text(json.dumps({**data, **edits}))
        assert records(tmp_path)['賽後步驟同交付']['status'] == 'error'
    report.write_text(json.dumps(data))
    logdata['steps'][2]['tracker_receipt'] = {'version':1}
    path.write_text(json.dumps(logdata))
    bad = records(tmp_path)['賽後步驟同交付']
    assert bad['status'] == 'error' and '回執格式' in bad['error']
