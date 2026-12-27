"""NBA／網球欄位健康：攤平、統計、警報（死咗／變常數／成批少咗）、冷卻、排程接駁。"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import field_health_sports as F  # noqa: E402

REPO = HERE.parents[4]


def test_flatten_normalises_single_digit_ids_per_dict_and_is_branch_order_stable():
    d = {"profiles": {"serve_return": {"7": {"hold": 0.6}, "5": {"hold": 0.5}}, "form": {"5": {"w": 1}, "7": {"w": 2}}}}
    out = F.flatten(d, "evidence.")
    # 每個 dict 自己按數值排序編號：5 → <id1>、7 → <id2>
    assert out == {"evidence.profiles.serve_return.<id2>.hold": 0.6, "evidence.profiles.serve_return.<id1>.hold": 0.5,
                   "evidence.profiles.form.<id1>.w": 1, "evidence.profiles.form.<id2>.w": 2}
    d1 = {"profiles": {"serve_return": {"7": {"hold": 0.6}}}}
    assert not any(any(x.isdigit() for x in k.split(".")) for k in F.flatten(d1))


def test_flatten_branch_and_key_order_do_not_change_field_names():
    """Sol：調換兩個 evidence 分支次序，serve_return 同一欄以前會由 <id1> 變 <id2>，令基線拆開。"""
    a = {"profiles": {"serve_return": {"7": {"hold": 0.6}, "5": {"hold": 0.5}}, "form": {"7": {"w": 2}, "5": {"w": 1}}}}
    b = {"profiles": {"form": {"5": {"w": 1}, "7": {"w": 2}}, "serve_return": {"5": {"hold": 0.5}, "7": {"hold": 0.6}}}}
    assert F.flatten(a) == F.flatten(b)
    assert set(F.flatten(a)) == set(F.flatten(b))


def test_flatten_keeps_both_ids_and_skips_lists():
    d = {"a": 1, "profiles": {"serve_return": {"20833": {"hold": 0.6}, "87": {"hold": 0.5}}}, "xs": [1, 2]}
    assert F.flatten(d) == {"a": 1, "profiles.serve_return.<id1>.hold": 0.5, "profiles.serve_return.<id2>.hold": 0.6}


def test_profile_counts():
    rows = [{"x": 1.0, "y": "a", "captured_at": "t"}, {"x": None, "y": "a"}, {"x": 3.0}]
    p = {r["field"]: r for r in F.profile(rows)}
    assert "captured_at" not in p
    assert p["x"]["n"] == 3 and p["x"]["fill_rate"] == round(2 / 3, 4) and p["x"]["distinct"] == 2 and p["x"]["mean"] == 2.0
    assert p["y"]["n"] == 2 and p["y"]["distinct"] == 1 and p["y"]["mean"] is None


def _hist(field, days, **kw):
    d0 = date(2026, 11, 1)
    return [dict({"date": (d0 + timedelta(days=i)).isoformat(), "field": field, "n": 100, "fill_rate": 1.0,
                  "distinct": 20, "mean": 1.0}, **kw) for i in range(days)]


def test_alerts():
    day = "2026-11-15"
    h = _hist("dead_one", 14) + [{"date": day, "field": "dead_one", "n": 100, "fill_rate": 0.1, "distinct": 3, "mean": 1}]
    h += _hist("const_num", 14) + [{"date": day, "field": "const_num", "n": 80, "fill_rate": 1, "distinct": 1, "mean": 65.0}]
    h += _hist("const_cat", 14) + [{"date": day, "field": "const_cat", "n": 80, "fill_rate": 1, "distinct": 1, "mean": None}]
    h += _hist("just_enough", 14) + [{"date": day, "field": "just_enough", "n": 31, "fill_rate": round(30 / 31, 4), "distinct": 1, "mean": 65.0}]   # 啱啱 30 行有值，唔可以因為四捨五入漏報
    h += _hist("mostly_blank", 14, fill_rate=0.1) + [{"date": day, "field": "mostly_blank", "n": 80, "fill_rate": 0.05, "distinct": 1, "mean": 65.0}]   # 得 4 行有值，唔算「變常數」（I173）
    h += _hist("gone", 14)
    h += _hist("always_empty", 14, fill_rate=0.0) + [{"date": day, "field": "always_empty", "n": 100, "fill_rate": 0, "distinct": 0, "mean": None}]
    h += _hist("few_days", 3) + [{"date": day, "field": "few_days", "n": 100, "fill_rate": 0.0, "distinct": 0, "mean": None}]
    h += _hist("game_tag", 14, distinct=10) + [{"date": day, "field": "game_tag", "n": 100, "fill_rate": 1, "distinct": 10, "mean": None}]
    h += _hist("scheduled_games", 14, mean=10) + [{"date": day, "field": "scheduled_games", "mean": 10}]
    got = {(a["field"], a["kind"]) for a in F.alerts("nba", day, h)}
    assert got == {("dead_one", "dead"), ("const_num", "constant"), ("just_enough", "constant"), ("gone", "shrunk")}


def test_cooldown_marks_only_after_send(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    a = [{"field": "x", "kind": "dead", "detail": ""}]
    assert F.due_alerts("nba", "2026-11-10", a) == a
    assert F.due_alerts("nba", "2026-11-11", a) == a          # 未發成功＝未冷卻
    F.mark_sent("nba", "2026-11-10", a)
    assert F.due_alerts("nba", "2026-11-15", a) == []
    assert F.due_alerts("tennis", "2026-11-15", a) == a       # 每個 domain 分開
    assert F.due_alerts("nba", "2026-11-17", a) == a
    assert "死咗" in F.telegram_text("nba", "2026-11-17", a)


def test_disabled_or_dry_run_telegram_does_not_start_cooldown(tmp_path, monkeypatch):
    """Regression（審計 htele #5）：WC_TELEGRAM_DISABLE／dry_run 回 ok=True 但 0 條發出，唔可以 mark_sent。"""
    sys.path.insert(0, str(F.RACING))
    import racing_telegram as T
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    a = [{"field": "x", "kind": "dead", "detail": ""}]
    monkeypatch.setattr(F, "tennis_rows", lambda day: [])
    monkeypatch.setattr(F, "alerts", lambda domain, day, history=None: a)
    for reply in ({"ok": True, "status": "disabled", "sent_parts": 0},
                  {"ok": True, "status": "dry_run", "sent_parts": 1, "parts": ["x"]}):
        monkeypatch.setattr(T, "send_message", lambda msg, **kw: reply)
        out = F.run_day("tennis", "2026-11-10", telegram=True)
        assert out["sent"] == 0
        assert F.due_alerts("tennis", "2026-11-11", a) == a      # 重開 Telegram 仲會發
    monkeypatch.setattr(T, "send_message", lambda msg, **kw: {"ok": True, "status": "sent", "sent_parts": 1,
                                                              "total_parts": 1, "sent_targets": 1})
    assert F.run_day("tennis", "2026-11-10", telegram=True)["sent"] == 1
    assert F.due_alerts("tennis", "2026-11-11", a) == []


def test_write_day_replaces_same_date(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    F.write_day("tennis", "2026-11-25", [{"field": "a", "n": 1, "fill_rate": 1, "distinct": 1, "mean": None, "sd": None}])
    F.write_day("tennis", "2026-11-25", [{"field": "b", "n": 1, "fill_rate": 1, "distinct": 1, "mean": None, "sd": None}])
    assert [r["field"] for r in F.load("tennis")] == ["b"]


def test_scheduler_wiring():
    nba = (REPO / ".agents/skills/nba/nba_daily_auto/nba_daily_schedule.py").read_text(encoding="utf-8")
    assert 'FIELD_HEALTH_SPORTS' in nba and '"--domain", "nba"' in nba
    ten = (REPO / "tennis-wong-choi/scripts/tennis_daily_schedule.py").read_text(encoding="utf-8")
    assert 'FIELD_HEALTH_SPORTS' in ten


def test_empty_day_alerts_when_usually_full():
    day = "2026-11-15"
    h = _hist("x", 14)
    got = F.alerts("nba", day, h)
    assert [a["kind"] for a in got] == ["empty"]
    assert F.alerts("nba", day, _hist("x", 6)) == [] or all(a["kind"] != "empty" for a in F.alerts("nba", day, _hist("x", 6)))


def test_source_lag_stale_alert():
    day = "2026-11-26"
    hist = [{"date": (date(2026, 11, 12) + timedelta(days=i)).isoformat(), "field": "source_lag.tml", "n": 1,
             "fill_rate": 1.0, "distinct": 1, "mean": 2.0} for i in range(14)]
    ok = hist + [{"date": day, "field": "source_lag.tml", "n": 1, "fill_rate": 1, "distinct": 1, "mean": 4.0, "last_date": "x"}]
    assert F.alerts("tennis", day, ok) == []
    bad = hist + [{"date": day, "field": "source_lag.tml", "n": 1, "fill_rate": 1, "distinct": 1, "mean": 31.0, "last_date": "2026-10-26"}]
    (a,) = F.alerts("tennis", day, bad)
    assert a["kind"] == "stale" and "2026-10-26" in a["detail"] and "來源停咗更新" in F.telegram_text("tennis", day, [a])


def test_source_lags_reads_history(tmp_path):
    import sqlite3
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE player_match_history (source_provider TEXT, match_date TEXT)")
    con.executemany("INSERT INTO player_match_history VALUES (?, ?)",
                    [("tml", "2026-10-26"), ("tennisexplorer", "2026-11-25"), ("mock", "2026-11-01"), ("tml", "2026-12-30")])
    con.commit()
    con.close()
    got = {r["field"]: r["mean"] for r in F.source_lags("tennis", "2026-11-26", db)}
    assert got == {"source_lag.tml": 31.0, "source_lag.tennisexplorer": 1.0}     # 未來日子唔計、mock 唔計


def test_known_frozen_source_not_alerted():
    day = "2026-11-26"
    hist = [{"date": (date(2026, 11, 12) + timedelta(days=i)).isoformat(), "field": "source_lag.jeff_sackmann", "n": 1,
             "fill_rate": 1.0, "distinct": 1, "mean": 178.0 + i} for i in range(14)]
    hist.append({"date": day, "field": "source_lag.jeff_sackmann", "n": 1, "fill_rate": 1.0, "distinct": 1, "mean": 192.0, "last_date": "x"})
    assert F.alerts("tennis", day, hist) == []


def test_weekly_table_filters_unmatured_week_before_last_eight(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    start = date(2026, 9, 28)  # 2026-W40 星期一；共寫 10 週到 W49（2026-11-30）
    for i in range(10):
        day = (start + timedelta(weeks=i)).isoformat()
        F.write_day("nba", day, [{"field": "x", "n": 100, "fill_rate": 1.0, "distinct": 10, "mean": 1.0, "sd": 0.5}])
    tbl = F.weekly_table("nba", weeks=8, today="2026-11-30")
    weeks = [r["week"] for r in tbl]
    assert "2026-W49" not in weeks
    assert len(weeks) == 8 and weeks[0] == "2026-W41" and weeks[-1] == "2026-W48"


def test_nba_rows_skips_absent_official_level(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("WONGCHOI_NBA_MARKET_LEDGER_ROOT", str(tmp_path))
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "2026-11-30.jsonl").write_text(json.dumps({
        "row_type": "availability_obs", "team": "BOS", "espn_level": "dtd", "espn_status": "Questionable",
    }) + "\n", encoding="utf-8")
    assert F.nba_rows("2026-11-30") == [
        {"availability.espn_level": "dtd", "availability.espn_status": "Questionable", "availability.team": "BOS"}
    ]


def test_weekly_source_lag_uses_latest_date(monkeypatch):
    rows = [{'date': day, 'field': 'source_lag.tml', 'n': 1, 'fill_rate': 1, 'distinct': 1, 'mean': lag}
            for day, lag in [('2026-11-29', 9), ('2026-11-23', 30)]]
    monkeypatch.setattr(F, 'load', lambda domain: rows)
    assert F.weekly_table('tennis', today='2026-11-30')[0]['mean'] == 9
    rows[0]['mean'] = None
    assert 'mean' not in F.weekly_table('tennis', today='2026-11-30')[0]


def test_nba_shrink_normalizes_games_and_skips_small_slates():
    day = "2026-11-15"
    history = _hist("value", 14, n=100) + _hist("game_tag", 14, distinct=10) + _hist("scheduled_games", 14, mean=10)
    def check(games, n):
        today = [{"date": day, "field": "scheduled_games", "mean": games},
                 {"date": day, "field": "game_tag", "n": n, "fill_rate": 1, "distinct": games, "mean": None},
                 {"date": day, "field": "value", "n": n, "fill_rate": 1, "distinct": 8, "mean": 1}]
        return [a for a in F.alerts("nba", day, history + today) if a["field"] == "value" and a["kind"] == "shrunk"]
    assert not check(2, 1)
    assert not check(3, 30)
    assert check(3, 5)


def test_nba_missing_field_and_games_on_small_slate():
    day = "2026-11-15"
    history = _hist("value", 14, n=10) + _hist("game_tag", 14, distinct=10)
    today = [{"date": day, "field": "scheduled_games", "mean": 2},
             {"date": day, "field": "game_tag", "distinct": 1, "n": 5, "fill_rate": 1}]
    alerts = {(a["field"], a["kind"]) for a in F.alerts("nba", day, history + today)}
    assert ("value", "shrunk") in alerts and ("game_tag", "shrunk") in alerts


def test_nba_entire_ledger_missing_still_reports_fields():
    history = _hist("value", 14) + _hist("game_tag", 14, distinct=10)
    today = [{"date": "2026-11-15", "field": "scheduled_games", "mean": 1}]
    alerts = F.alerts("nba", "2026-11-15", history + today)
    assert [a["field"] for a in alerts].count("game_tag") == 1
    found = {(a["field"], a["kind"]) for a in alerts}
    assert ("value", "shrunk") in found and ("game_tag", "shrunk") in found and ("（全部欄位）", "empty") in found


def test_nba_zero_game_day_silent_and_excluded_from_active_days():
    day = "2026-11-15"
    full_hist = _hist("value", 14) + _hist("game_tag", 14, distinct=10) + _hist("scheduled_games", 14, mean=10)
    assert F.alerts("nba", day, full_hist + [{"date": day, "field": "scheduled_games", "mean": 0}]) == []

    # 過去 14 日只有 6 日有真實數據 + 8 日 0 場休賽日：活躍日得 6 (<10)，今日冇數據唔應觸發 empty
    d0 = date(2026, 11, 1)
    active = _hist("value", 6) + _hist("scheduled_games", 6, mean=8)
    off_days = [{"date": (d0 + timedelta(days=i)).isoformat(), "field": "scheduled_games", "n": 1,
                 "fill_rate": 1.0, "distinct": 1, "mean": 0} for i in range(6, 14)]
    assert all(a["kind"] != "empty" for a in F.alerts("nba", day, active + off_days))
    assert all(a["kind"] != "empty" for a in F.alerts("nba", day, active + off_days + [{"date": day, "field": "scheduled_games", "mean": 5}]))


def test_nba_espn_unreachable_falls_back_to_n_ge_50():
    day = "2026-11-15"
    history = _hist("big_gone", 14, n=100) + _hist("small_gone", 14, n=20) + _hist("present", 14, n=100)
    today = [{"date": day, "field": "present", "n": 100, "fill_rate": 1.0, "distinct": 20, "mean": 1.0}]
    found = {(a["field"], a["kind"]) for a in F.alerts("nba", day, history + today)}
    assert ("big_gone", "shrunk") in found
    assert ("small_gone", "shrunk") not in found


def test_run_day_empty_profile_preserves_existing_day_record(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    day = "2026-11-25"
    F.write_day("tennis", day, [{"field": "keep_me", "n": 10, "fill_rate": 1.0, "distinct": 5, "mean": 1.0, "sd": 0.5}])
    monkeypatch.setattr(F, "tennis_rows", lambda d: [])
    res = F.run_day("tennis", day)
    assert res["fields"] == 0
    assert [r["field"] for r in F.load("tennis") if r["date"] == day] == ["keep_me"]


def test_nba_outage_still_reports_more_than_half_row_loss():
    day = '2026-11-15'
    rows = _hist('example', 14) + [dict(date=day, field='example', n=49, fill_rate=1.0, distinct=20, mean=1)]
    assert any(a['field'] == 'example' and a['kind'] == 'shrunk' for a in F.alerts('nba', day, rows))


def test_nba_empty_or_failed_ledger_preserves_saved_day(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(F.NBA_AUTO.parent))
    import nba_schedule
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(nba_schedule, "load_espn_schedule", lambda day: ([{}], True))
    day = "2026-11-25"
    F.write_day("nba", day, [{"field": "keep_me", "n": 10, "fill_rate": 1.0, "distinct": 5, "mean": 1.0, "sd": 0.5}])
    for read in (lambda d: [], lambda d: (_ for _ in ()).throw(OSError("unavailable"))):
        monkeypatch.setattr(F, "nba_rows", read)
        F.run_day("nba", day)
        assert [r["field"] for r in F.load("nba") if r["date"] == day] == ["keep_me"]


def test_placeholder_tokens_count_as_missing():
    """網球 round 寫 "UNKNOWN" 以前被當有值，填充率假 100%（12-17 欄位健康）。"""
    rows = [{"evidence.fixture.round": "UNKNOWN"}, {"evidence.fixture.round": "R32"},
            {"evidence.fixture.round": ""}, {"evidence.fixture.round": "n/a"}]
    (row,) = [r for r in F.profile(rows) if r["field"] == "evidence.fixture.round"]
    assert row["fill_rate"] == 0.25


def test_nba_three_point_health_preserves_all_market_rates_and_tracks_missing(tmp_path, monkeypatch):
    import json
    day = "2026-12-17"
    monkeypatch.setenv("WONGCHOI_NBA_MARKET_LEDGER_ROOT", str(tmp_path))
    path = tmp_path / "ledger" / (day + ".jsonl")
    path.parent.mkdir()
    def leg(market, line, **kwargs):
        return dict({"market": market, "row_type": "model_obs", "snapshot_role": "production",
                     "snapshot_created_at": "2026-12-16T21:00:00+11:00", "line": line,
                     "p_3pm_bb": None, "p_3pm_bb_reason": None, "p_3pm_bb_formula": None}, **kwargs)
    games = [leg("pts", 20), leg("ast", 8), leg("reb", 7), leg("fg3m", 3),
             leg("fg3m", 3, p_3pm_bb=.65, p_3pm_bb_reason="ok", p_3pm_bb_formula="m2",
                 snapshot_created_at="2026-12-17T07:00:00+11:00"),
             leg("fg3m", 3, p_3pm_bb=.99, snapshot_created_at="2026-12-17T11:00:00+11:00", post_tip=True),
             leg("fg3m", 2, snapshot_role="warmup")]
    path.write_text("".join(json.dumps(row) + "\n" for row in games))
    stats = {x["field"]: x for x in F.profile(F.nba_rows(day))}
    for f in F.THREE_FIELDS:
        assert stats[f]["n"] == 4 and stats[f]["fill_rate"] == .25
        assert stats[F.THREE_SCOPE + f]["n"] == 1
        assert stats[F.THREE_SCOPE + f]["fill_rate"] == 1
    assert stats["fg3m.p_3pm_bb"]["mean"] == .65
    missing = leg("threes_made", 4)
    for key in F.THREE_FIELDS:
        missing.pop(key)
    games.extend([missing, leg("3pm", 5, p_3pm_bb=1.8), leg("PLAYER THREES", 2, p_3pm_bb=True)])
    path.write_text("".join(json.dumps(row) + "\n" for row in games))
    stats = {x["field"]: x for x in F.profile(F.nba_rows(day))}
    assert stats["fg3m.p_3pm_bb"]["n"] == 4
    assert stats["fg3m.p_3pm_bb"]["fill_rate"] == .25
    assert stats["fg3m.p_3pm_bb_reason"]["fill_rate"] == .25


def test_scoped_alert_uses_its_own_history_and_keeps_count_alarm(monkeypatch):
    day = "2026-11-15"
    hist = (_hist("p_3pm_bb", 14, n=400, fill_rate=.25)
            + _hist("fg3m.p_3pm_bb", 14, n=100, fill_rate=1))
    hist += [dict(field="p_3pm_bb", date=day, n=100, fill_rate=0, distinct=0),
             dict(field="fg3m.p_3pm_bb", date=day, n=100, fill_rate=0, distinct=0)]
    # 3PM_BB 已退役（D13）：真清單之下唔報
    assert not [a for a in F.alerts("nba", day, hist) if "p_3pm_bb" in a["field"]]
    monkeypatch.setattr(F, "_known", lambda domain: [])   # 機制本身照測
    found = {(a["field"], a["kind"]) for a in F.alerts("nba", day, hist)}
    assert ("p_3pm_bb", "shrunk") in found
    assert ("fg3m.p_3pm_bb", "dead") in found


def test_retired_3pm_bb_fields_stay_silent_after_writer_stops():
    """D13：停寫之後 raw 欄消失、fg3m 適用分母變 0%，兩樣都唔可以報警；其他欄照報。"""
    day = (date.today() - timedelta(days=1)).isoformat()
    d0 = date.fromisoformat(day) - timedelta(days=14)
    hist = []
    for field, fill in (("p_3pm_bb", .25), ("p_3pm_bb_reason", .25), ("fg3m.p_3pm_bb", 1.0),
                        ("fg3m.p_3pm_bb_formula", 1.0), ("other", 1.0)):
        hist += [{"date": (d0 + timedelta(days=i)).isoformat(), "field": field, "n": 100,
                  "fill_rate": fill, "distinct": 20, "mean": .5} for i in range(14)]
    hist += [{"date": day, "field": f, "n": 100, "fill_rate": 0, "distinct": 0, "mean": None}
             for f in ("fg3m.p_3pm_bb", "fg3m.p_3pm_bb_formula", "other")]
    found = {a["field"] for a in F.alerts("nba", day, hist)}
    assert found == {"other"}


def test_nba_weekly_does_not_mix_old_denominator_or_hide_failure(monkeypatch):
    rows = [{"field": "p_3pm_bb", "date": d, "n": 400, "fill_rate": .25, "distinct": 36}
            for d in ("2026-12-06", "2026-12-08", "2026-12-09")]
    rows.append({"field": "fg3m.p_3pm_bb", "date": "2026-12-09",
                 "n": 100, "fill_rate": 1.0, "distinct": 36})
    monkeypatch.setattr(F, "load", lambda dom: rows)
    older, newer = F.weekly_table("nba", today="2026-12-14")
    assert older["fill_rate"] == .25 and "scope" not in older
    assert newer["field"] == "p_3pm_bb" and newer["fill_rate"] == 1.0
    assert newer["n"] == newer["scope_n"] == 100 and newer["raw_n"] == 800
    assert newer["scope"] == "fg3m" and newer["scope_days"] == 1 and newer["raw_days"] == 2
    rows[-1]["fill_rate"] = 0
    assert F.weekly_table("nba", today="2026-12-14")[-1]["fill_rate"] == 0


def test_weekly_missing_applicable_days_do_not_become_full_or_raw_rate(monkeypatch):
    def metric(field, date, fill=.25):
        return {"field": field, "date": date, "n": 70, "fill_rate": fill, "distinct": 14}
    raw = "p_3pm_bb"
    rows = [metric(raw, "2026-12-08"), metric(raw, "2026-12-09"),
            metric("fg3m." + raw, "2026-12-09", 1.0), metric(raw, "2026-12-11"),
            metric("market", "2026-12-14"), metric(raw, "2026-12-15")]
    monkeypatch.setattr(F, "load", lambda dom: rows)
    older, newer = [r for r in F.weekly_table("nba", today="2026-12-21") if r["field"] == raw]
    assert older["scope_missing_dates"] == ["2026-12-11"]
    assert older["scope_days"] == 1 and older["scope_n"] == 70 and older["raw_n"] == 210
    assert newer["scope_missing_dates"] == ["2026-12-14", "2026-12-15"]
    assert newer["fill_rate"] is None and newer["scope_n"] == newer["n"] == 0
    assert newer["raw_n"] == 70 and newer["raw_days"] == 1


def test_nba_broken_input_cannot_hide_behind_same_day_success(tmp_path, monkeypatch, capsys):
    import json
    monkeypatch.syspath_prepend(str(F.NBA_AUTO.parent))
    import nba_schedule
    day = "2026-12-16"
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setenv("WONGCHOI_NBA_MARKET_LEDGER_ROOT", str(tmp_path))
    monkeypatch.setattr(nba_schedule, "load_espn_schedule", lambda day: ([{}], True))
    path = tmp_path / "ledger" / (day + ".jsonl")
    path.parent.mkdir()
    F.write_day("nba", day, [{"field": "game_tag", "n": 9, "fill_rate": 1, "distinct": 1}])
    before = F.ledger_file("nba").read_bytes()
    partial = json.dumps({"row_type": "availability_obs", "team": "A"}) + "\n"
    for tail, reason in (("{", "JSONDecodeError"), ("", "missing_pre_tip_models")):
        path.write_text(partial + tail)
        result = F.run_day("nba", day)
        assert result["read_error"] == reason and result["alerts"][0]["kind"] == "unreadable"
        assert "今次讀取唔完整" in F.telegram_text("nba", day, result["alerts"])
        assert F.main(["--domain", "nba", "--date", day]) == 1
        assert reason in capsys.readouterr().out
        assert F.ledger_file("nba").read_bytes() == before
    monkeypatch.setattr(nba_schedule, "load_espn_schedule", lambda day: ([], True))
    path.unlink()
    assert F.main(["--domain", "nba", "--date", day]) == 0
    assert F.ledger_file("nba").read_bytes() == before


def test_unconfirmed_empty_schedule_never_makes_missing_models_look_healthy(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(F.NBA_AUTO.parent))
    import nba_schedule
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    day = "2026-12-16"
    F.write_day("nba", day, [{"field":"keep", "n":1, "fill_rate":1, "distinct":1}])
    before = F.ledger_file("nba").read_bytes()
    def fail(_):
        raise TimeoutError("unavailable")
    for source in (fail, lambda _: (set(), False), lambda _: ({"partial"}, False), lambda _: (None,True)):
        monkeypatch.setattr(nba_schedule, "load_espn_schedule", source)
        for rows in ([], [{"availability.team":"A"}], [{"market":" "}]):
            monkeypatch.setattr(F, "nba_rows", lambda _, rows=rows: rows)
            res = F.run_day("nba", day)
            assert res["read_error"] == "unconfirmed_schedule_no_models"
            assert res["alerts"][0]["reason"] == res["read_error"]
            assert F.ledger_file("nba").read_bytes() == before
    monkeypatch.setattr(nba_schedule, "load_espn_schedule", lambda _: (set(), False))
    monkeypatch.setattr(F, "nba_rows", lambda _: [{"market":"fg3m"}])
    assert "read_error" not in F.run_day("nba", day)


def test_scan_delivery_deduplicates_by_cause_and_day_but_preserves_weekly_trends(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    day = "2026-12-16"
    scan = {"field":"ledger", "kind":"unreadable", "reason":"missing_pre_tip_models"}
    changed = dict(scan, reason="OSError")
    trend = {"field":"P", "kind":"dead"}
    F.mark_sent("nba", day, [scan, trend])
    assert F.due_alerts("nba", "2026-12-15", [scan, trend]) == []
    F.mark_sent("nba", "2026-12-15", [scan, trend])
    assert F.due_alerts("nba", day, [scan, changed, trend]) == [changed]
    assert F.due_alerts("nba", "2026-12-17", [scan, trend]) == [scan]
    assert F.due_alerts("nba", "2026-12-23", [scan, trend]) == [scan, trend]


def test_low_volume_day_is_one_line_not_every_field():
    """2026-12-25 網球：場數少，71 個欄由 114 跌到 26，逐個欄當壞咁報。"""
    small = [{"field": f"f{i}", "kind": "shrunk", "detail": "n 114 → 26"} for i in range(71)]
    text = F.telegram_text("tennis", "2026-12-25", small)
    assert "71 個欄位一齊縮" in text and "n 114 → 26" in text and "f0" not in text
    mixed = F.telegram_text("tennis", "2026-12-25", small + [{"field": "round", "kind": "dead", "detail": "填充 1 → 0"}])
    assert "1 個欄位突然唔妥" in mixed and "round：死咗" in mixed and "71 個欄位一齊縮" in mixed
    few = F.telegram_text("tennis", "2026-12-25", small[:3])
    assert "3 個欄位突然唔妥" in few and "f2：成批少咗" in few
