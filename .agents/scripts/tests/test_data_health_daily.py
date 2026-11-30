"""每日數據健康總檢（2026-11-30，Sol 覆核後修正版）：獨立活躍訊號、逐產物賽程檢查、匯入結果、唔當休季嘅錯誤、Telegram 去重。"""
import json
import os
import sqlite3
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import data_health_daily as D  # noqa: E402

NOW = 1_800_000_000.0
H = 3600.0
ACT = {"x": (True, "t")}


def src(name, age_h, max_h, domain="x", **kw):
    ts = None if age_h is None else NOW - age_h * H
    return D.Source(domain, name, max_h, lambda: ts, **kw)


def st(rows):
    return [r["status"] for r in rows]


# ---- 1. 獨立活躍訊號：過期／讀唔到唔會變休季 ----------------------------------

def test_active_domain_with_stale_source_is_dead():
    assert st(D.check_sources([src("a", 1, 30), src("b", 600, 30)], NOW, ACT)) == ["ok", "dead"]


def test_dormant_only_when_independent_signal_says_so():
    assert st(D.check_sources([src("a", 600, 30)], NOW, {"x": (False, "dormant")})) == ["dormant"]


def test_unknown_activity_is_error_not_dormant():
    rows = D.check_sources([src("a", 600, 30)], NOW, {"x": (None, "冇 run")})
    assert st(rows) == ["error"] and "冇 run" in rows[0]["error"]


def test_reader_exception_is_error_even_if_domain_dormant():
    def boom():
        raise sqlite3.OperationalError("database is locked")
    rows = D.check_sources([D.Source("x", "壞", 30, boom)], NOW, {"x": (False, "dormant")})
    assert st(rows) == ["error"] and "locked" in rows[0]["error"]


def test_never_written_source_with_active_domain_is_dead():
    rows = D.check_sources([src("新來源", None, 30)], NOW, ACT)
    assert st(rows) == ["dead"] and rows[0]["age_h"] is None


def _manifest(runs, domain, day, slot, state, completed):
    p = runs / domain / day / "mode" / slot
    p.mkdir(parents=True, exist_ok=True)
    (p / "attempt-1.json").write_text(json.dumps({"state": state, "completed_at": completed.isoformat()}))


def test_manifest_activity(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    ts = now.timestamp()
    day = datetime.fromtimestamp(ts).date().isoformat()
    runs = tmp_path
    assert D.manifest_activity("nba", ts, runs)[0] is None                     # 冇 manifest = 未能確認
    _manifest(runs, "nba", day, "a", "dormant", now - timedelta(hours=2))
    assert D.manifest_activity("nba", ts, runs)[0] is False
    _manifest(runs, "nba", day, "b", "succeeded", now - timedelta(hours=1))
    assert D.manifest_activity("nba", ts, runs)[0] is True
    _manifest(runs, "tennis", day, "a", "failed", now - timedelta(hours=1))
    assert D.manifest_activity("tennis", ts, runs)[0] is None                  # 全部失敗 = 未能確認，唔係休季
    _manifest(runs, "au", day, "a", "partial", now - timedelta(hours=1))
    assert D.manifest_activity("au", ts, runs)[0] is True


def test_old_manifest_does_not_count(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    day = datetime.fromtimestamp(now.timestamp()).date().isoformat()
    _manifest(tmp_path, "nba", day, "a", "succeeded", now - timedelta(hours=60))
    assert D.manifest_activity("nba", now.timestamp(), tmp_path)[0] is None


# ---- 2. 逐產物、按賽程 ----------------------------------------------------------

def _touch(p, mtime=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x")
    if mtime:
        os.utime(p, (mtime, mtime))


def test_au_each_expected_meeting_needs_racecard_and_formguide(tmp_path, monkeypatch):
    day = datetime.fromtimestamp(NOW).date()
    a = tmp_path / f"{day} Bendigo Race 1-8"
    b = tmp_path / "Archive" / f"{day} Tamworth Race 1-7"
    _touch(a / "Race 1 Racecard.md", NOW - 2 * H)
    _touch(a / "Race 1 Formguide.md", NOW - 2 * H)
    _touch(b / "Race 1 Racecard.md", NOW - 3 * H)                    # Tamworth 冇 Formguide
    _touch(tmp_path / f"{day - timedelta(days=1)} Old Race 1-8" / "Race 1 Formguide.md", NOW - 1 * H)   # 舊場次新 Formguide 唔可以掩蓋
    monkeypatch.setattr(D, "_au_root", lambda: tmp_path)
    monkeypatch.setattr(D, "_hk_root", lambda: tmp_path / "hk")
    rows = {r["source"]: r for r in D.check_sources(D.build_sources(NOW), NOW, {"au": (True, "t"), "hkjc": (True, "t")})
            if r["domain"] == "au"}
    assert rows["Racecard（每個今日場次都要有）"]["status"] == "ok"
    assert rows["Formguide（每個今日場次都要有）"]["status"] == "dead"      # 一個場次冇 Formguide


def _hk(tmp_path, *dates):
    for d in dates:
        (tmp_path / f"{d}_ShaTin").mkdir(parents=True, exist_ok=True)


def _hk_ts(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=ZoneInfo("Asia/Hong_Kong")).timestamp()


def test_hk_gap_120h_between_meetings_not_dormant(tmp_path):
    # 上一賽日 11-22，今日 11-28（6 日後），下一賽日 11-29 排位表缺失 = 要報；舊制 120 小時會當休季
    _hk(tmp_path, "2026-11-22")
    c = D.hk_context(tmp_path, _hk_ts(2026, 11, 28))
    assert c["next"] is None and c["expect_card"] is True
    _hk(tmp_path, "2026-11-29")
    c = D.hk_context(tmp_path, _hk_ts(2026, 11, 28))
    assert c["next"][0].isoformat() == "2026-11-29" and c["expect_card"] is True


def test_hk_off_season_and_early_gap_not_expected(tmp_path):
    _hk(tmp_path, "2026-06-28")
    assert D.hk_context(tmp_path, _hk_ts(2026, 8, 20))["expect_card"] is False       # 休季
    assert D.hk_context(tmp_path, _hk_ts(2026, 6, 30))["expect_card"] is False       # 剛賽完


def test_hk_products_read_from_next_meeting_and_sections_file(tmp_path, monkeypatch):
    now = _hk_ts(2026, 12, 1)
    hk = tmp_path / "hk"
    nxt = hk / "2026-12-02_HappyValley"
    _touch(nxt / "12-02 Race 1 排位表.md", now - 3600)
    _touch(nxt / "12-02 Race 1 賽績.md", now - 3600)
    (hk / "2026-11-29_ShaTin").mkdir(parents=True)
    _touch(hk / "HKJC_Sections" / "barrier_trials.json", now - 3600)           # 其他檔新唔代表 pit_sections 新
    _touch(hk / "HKJC_Sections" / "pit_sections.json", _hk_ts(2026, 11, 28))   # 上一賽日 11-29 之前就冇重建過
    monkeypatch.setattr(D, "_au_root", lambda: tmp_path / "au")
    monkeypatch.setattr(D, "_hk_root", lambda: hk)
    rows = {r["source"]: r for r in D.check_sources(D.build_sources(now), now, {"hkjc": (True, "t")}) if r["domain"] == "hkjc"}
    assert rows["HKJC 排位表（下一賽日）"]["status"] == "ok"
    assert rows["HKJC 晨操（下一賽日；賽前 1 日內）"]["status"] == "dead"          # 賽前 1 日冇晨操
    assert rows["HKJC 逐駒分段（pit_sections.json；賽後重建）"]["status"] == "dead"
    os.utime(hk / "HKJC_Sections" / "pit_sections.json", (_hk_ts(2026, 11, 30), _hk_ts(2026, 11, 30)))
    rows = {r["source"]: r for r in D.check_sources(D.build_sources(now), now, {"hkjc": (True, "t")}) if r["domain"] == "hkjc"}
    assert rows["HKJC 逐駒分段（pit_sections.json；賽後重建）"]["status"] == "ok"


def test_hk_today_uses_hong_kong_date():
    # 悉尼 12-01 00:30（AEDT）= 香港 11-30 21:30
    syd = datetime(2026, 12, 1, 0, 30, tzinfo=ZoneInfo("Australia/Sydney")).timestamp()
    assert D.hk_today(syd).isoformat() == "2026-11-30"


# ---- 3 + 5. TennisMyLife 匯入結果、SQLite 有界唯讀 ------------------------------

def _db(tmp_path):
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE raw_api_responses (id INTEGER PRIMARY KEY, provider_name TEXT, endpoint TEXT, status_code INT, fetched_at TEXT)")
    con.execute("CREATE TABLE player_match_history (id INTEGER PRIMARY KEY, source_provider TEXT, created_at TEXT, "
                "UNIQUE(source_provider, id))")
    con.execute("CREATE TABLE betfair_price_snapshots (id INTEGER PRIMARY KEY, market_id TEXT, fetched_at TEXT)")
    con.commit()
    return db, con


def test_tennis_provider_last_ignores_errors(tmp_path):
    db, con = _db(tmp_path)
    con.executemany("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES (?,?,?,?)", [
        ("p", "/x", 200, "2026-11-05T07:01:28Z"), ("p", "/x", 500, "2026-11-29T07:00:00Z")])
    con.commit()
    assert D.tennis_provider_last("p", db=db) == D._iso_ts("2026-11-05T07:01:28Z")


def test_tml_http_200_does_not_hide_failed_import(tmp_path):
    db, con = _db(tmp_path)
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES ('tennismylife_history','/c',200,'2026-11-30T12:00:00Z')")
    con.execute("INSERT INTO player_match_history (source_provider,created_at) VALUES ('tennismylife_history','2026-11-20T01:00:00Z')")
    con.commit()
    fetch = D.tennis_provider_last("tennismylife_history", db=db)
    imp = D.tennis_import_last("tennismylife_history", db=db)
    now = D._iso_ts("2026-11-30T13:00:00Z")
    rows = D.check_sources([D.Source("x", "抓取", 30, lambda: fetch), D.Source("x", "匯入", 72, lambda: imp)], now, ACT)
    assert st(rows) == ["ok", "dead"]            # 抓取新鮮、匯入 10 日冇新行 → 報


def test_sqlite_queries_are_rowid_bounded_and_readonly(tmp_path):
    db, con = _db(tmp_path)
    con.commit()
    ro = D._ro(db)
    plan = " ".join(r[3] for r in ro.execute(
        "EXPLAIN QUERY PLAN SELECT fetched_at FROM raw_api_responses NOT INDEXED WHERE id > 0 AND provider_name='p' ORDER BY id DESC LIMIT 1"))
    assert "SEARCH" in plan and "SCAN" not in plan.replace("SEARCH", "")
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO betfair_price_snapshots (market_id) VALUES ('m')")
    ro.close()
    assert D.tennis_latest_row("betfair_price_snapshots", "fetched_at", db=db) is None


def test_sqlite_lock_is_error_not_dormant(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES ('p','/',200,'2026-11-30T00:00:00Z')")
    con.commit()
    con.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(D.sqlite3, "connect", lambda *a, **k: sqlite3.connect(*a, **{**k, "timeout": 0.05}))
    rows = D.check_sources([D.Source("x", "t", 30, lambda: D.tennis_provider_last("p", db=db))], NOW, {"x": (False, "dormant")})
    con.rollback()
    assert st(rows) == ["error"]


# ---- 4. WTA 官方數據唔登記 ------------------------------------------------------

def test_wta_official_stats_not_registered():
    names = " ".join(s.name for s in D.build_sources())
    assert "WTA" not in names


# ---- 6. Telegram 去重 -----------------------------------------------------------

def _rep(rows, jobs=()):
    return {"date": "2026-11-30", "summary": {"dead_sources": 0, "dormant_domains": [], "field_alerts": 0, "stale_jobs": 0,
                                               "error_sources": 0, "check_errors": [], "ok": False},
            "sources": [{"domain": "tennis", "source": n, "status": s, "model_input": True, "max_age_h": 30, "age_h": 600,
                         "note": "", "error": None} for n, s in rows],
            "field_alerts": {"tennis": [{"field": "f", "kind": "dead"}]}, "coverage_gaps": {},
            "stale_jobs": [{"label": j, "message": "m"} for j in jobs]}


def _tg(monkeypatch, result):
    sent = []
    fake = types.SimpleNamespace(send_message=lambda msg, audience: sent.append((msg, audience)) or dict(result))
    monkeypatch.setitem(sys.modules, "racing_telegram", fake)
    return sent


OK_SENT = {"ok": True, "status": "sent", "sent_parts": 1}


def test_telegram_only_new_and_healed_and_field_alerts_not_pushed(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    D.write_and_notify(_rep([("A", "dead")]), telegram=True)
    assert len(sent) == 1 and sent[0][1] == "primary"
    D.write_and_notify(_rep([("A", "dead")]), telegram=True)          # 同一件事：唔再報
    assert len(sent) == 1
    D.write_and_notify(_rep([("A", "ok")]), telegram=True)            # 真係新鮮咗 → 恢復
    assert len(sent) == 2 and "已恢復" in sent[1][0]
    D.write_and_notify(_rep([("A", "ok")]), telegram=True)            # 淨係欄位警報 → 唔推
    assert len(sent) == 2
    assert json.loads((tmp_path / "data_health" / "latest.json").read_text())["date"] == "2026-11-30"


@pytest.mark.parametrize("res", [{"ok": True, "status": "disabled", "sent_parts": 0},
                                 {"ok": True, "status": "dry_run", "sent_parts": 2},
                                 {"ok": False, "status": "request_failed", "sent_parts": 0}])
def test_undelivered_send_does_not_mark_state(tmp_path, monkeypatch, res):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, res)
    D.write_and_notify(_rep([("A", "dead")]), telegram=True)
    D.write_and_notify(_rep([("A", "dead")]), telegram=True)
    assert len(sent) == 2                                              # 冇送到 → 下次照試
    assert not (tmp_path / "data_health" / "alert_state.json").exists()


def test_dead_to_dormant_is_not_recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    D.write_and_notify(_rep([("A", "dead")]), telegram=True)
    D.write_and_notify(_rep([("A", "dormant")]), telegram=True)
    D.write_and_notify(_rep([("A", "error")]), telegram=True)
    assert len(sent) == 1
    D.write_and_notify(_rep([("A", "ok")]), telegram=True)
    assert len(sent) == 2 and "已恢復" in sent[1][0]


# ---- 7. 排程判斷、崩潰、import 失敗 ---------------------------------------------

def test_failed_manifest_with_fresh_output_is_reported(tmp_path, monkeypatch):
    import job_freshness as J
    plist = tmp_path / "Library" / "LaunchAgents"
    plist.mkdir(parents=True)
    out = tmp_path / "out.json"
    out.write_text(json.dumps({"state": "failed"}))
    monkeypatch.setattr(J, "REGISTRY", {"lab": ([str(out)], 24)})
    (plist / "com.antigravity.lab.plist").write_text("x")
    monkeypatch.setattr(D, "HOME", tmp_path)
    res = D.schedule_freshness()
    assert [r["label"] for r in res] == ["lab"]


def test_field_health_import_failure_is_not_green(monkeypatch):
    monkeypatch.setitem(sys.modules, "field_health_sports", None)       # import → ImportError
    rep_fa = D.field_alerts("2026-11-30")
    assert "error" in rep_fa
    monkeypatch.setattr(D, "check_sources", lambda *a, **k: [])
    monkeypatch.setattr(D, "build_sources", lambda *a, **k: [])
    monkeypatch.setattr(D, "schedule_freshness", lambda: [])
    rep = D.build("2026-11-30", NOW)
    assert rep["summary"]["ok"] is False and rep["summary"]["check_errors"]


def test_main_crash_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(D, "build", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert D.main([]) == 2


def test_wrapper_distinguishes_crash_and_self_updates():
    sh = (Path(__file__).resolve().parents[2] / "skills/central_wong_choi/scripts/run_data_health.sh").read_text()
    assert "wongchoi_self_update.py" in sh and "|| true\nprint" not in sh.split("data_health_daily.py")[1]
    assert '"$rc" -eq 1' in sh and 'exit "$rc"' in sh


# ---- 8. 一個標準 ----------------------------------------------------------------

def test_coverage_threshold_is_gap_reports():
    import gap_report as G
    assert D.coverage_gap_threshold() == G.LOW_FILL == 0.80
    assert not hasattr(D, "COVERAGE_GAP")


def test_registered_in_job_freshness():
    import job_freshness as J
    assert "central-wong-choi.data-health" in J.REGISTRY
    assert "central-wong-choi.data-health" in J.EXIT_1_BY_DESIGN


def test_sources_have_known_domains():
    assert {s.domain for s in D.build_sources()} == {"au", "hkjc", "nba", "tennis"}


def test_field_alerts_judge_latest_recorded_day_not_yesterday(monkeypatch):
    # 網球 18:00 先記前一日：12-01 朝早最新係 11-29，唔應該報「冇數據」
    fake = types.SimpleNamespace(
        load=lambda d: [{"date": "2026-11-29", "field": "x"}],
        alerts=lambda d, day: [] if day == "2026-11-29" else [{"field": "（全部欄位）", "kind": "empty"}],
    )
    monkeypatch.setitem(sys.modules, "field_health_sports", fake)
    assert D.field_alerts("2026-12-01") == {"nba": [], "tennis": []}
    stale = types.SimpleNamespace(load=lambda d: [{"date": "2026-11-25", "field": "x"}], alerts=lambda d, day: [])
    monkeypatch.setitem(sys.modules, "field_health_sports", stale)
    assert D.field_alerts("2026-12-01")["tennis"][0]["kind"] == "empty"
