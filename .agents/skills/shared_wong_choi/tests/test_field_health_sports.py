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
    h += _hist("gone", 14)
    h += _hist("always_empty", 14, fill_rate=0.0) + [{"date": day, "field": "always_empty", "n": 100, "fill_rate": 0, "distinct": 0, "mean": None}]
    h += _hist("few_days", 3) + [{"date": day, "field": "few_days", "n": 100, "fill_rate": 0.0, "distinct": 0, "mean": None}]
    got = {(a["field"], a["kind"]) for a in F.alerts("nba", day, h)}
    assert got == {("dead_one", "dead"), ("const_num", "constant"), ("gone", "shrunk")}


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
