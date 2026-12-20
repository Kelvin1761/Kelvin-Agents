"""每日數據健康總檢（2026-11-30，Sol 覆核後修正版）：獨立活躍訊號、逐產物賽程檢查、匯入結果、唔當休季嘅錯誤、Telegram 去重。"""
import json
from datetime import date as Date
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


def _manifest(runs, domain, day, slot, state, completed, mode="mode", payload=None):
    p = runs / domain / day / mode / slot
    p.mkdir(parents=True, exist_ok=True)
    op = {"detail": {"source_payload": payload}} if payload is not None else {}
    (p / "attempt-1.json").write_text(json.dumps({"state": state, "completed_at": completed.isoformat(),
                                                  "operations": [op] if op else []}))
    return p / "attempt-1.json"


def _local_day(dt):
    return datetime.fromtimestamp(dt.timestamp()).date().isoformat()


def test_manifest_activity(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    ts = now.timestamp()
    day = _local_day(now)
    runs = tmp_path
    assert D.manifest_activity("nba", ts, runs)[0] is None                     # 冇 manifest = 未能確認
    _manifest(runs, "nba", day, "a", "dormant", now - timedelta(hours=2), "pregame")
    assert D.manifest_activity("nba", ts, runs)[0] is False
    _manifest(runs, "nba", day, "b", "succeeded", now - timedelta(hours=1), "pregame")
    assert D.manifest_activity("nba", ts, runs)[0] is True
    _manifest(runs, "tennis", day, "a", "failed", now - timedelta(hours=1), "daily")
    assert D.manifest_activity("tennis", ts, runs)[0] is None                  # 全部失敗 = 未能確認，唔係休季
    _manifest(runs, "au", day, "a", "partial", now - timedelta(hours=1), "morning")
    assert D.manifest_activity("au", ts, runs)[0] is True


def test_old_manifest_does_not_count(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    _manifest(tmp_path, "nba", _local_day(now - timedelta(hours=60)), "a", "succeeded", now - timedelta(hours=60), "pregame")
    assert D.manifest_activity("nba", now.timestamp(), tmp_path)[0] is None


def test_todays_dormant_beats_yesterdays_success(tmp_path):
    # Sol 1：07:45 今日 NBA 休眠，昨日 21:00 succeeded —— 最新有效訊號話事 = 休眠
    now = datetime(2026, 12, 1, 7, 45)                                   # 本機（悉尼）時間
    ts = now.timestamp()
    yest = datetime.fromtimestamp(ts) - timedelta(hours=11)
    _manifest(tmp_path, "nba", yest.date().isoformat(), "21:00", "succeeded", yest.astimezone(timezone.utc), "pregame")
    _manifest(tmp_path, "nba", now.date().isoformat(), "06:30", "dormant",
              (now - timedelta(hours=1)).astimezone(timezone.utc), "pregame")
    assert D.manifest_activity("nba", ts, tmp_path)[0] is False


def test_manifest_34h_ago_across_calendar_days_is_read(tmp_path):
    # Sol 1：34 鐘前嘅 manifest 跨兩個日曆日資料夾，按時間戳揀，唔係按日曆日
    now = datetime(2026, 12, 2, 7, 45)
    ts = now.timestamp()
    old = datetime.fromtimestamp(ts) - timedelta(hours=34)
    _manifest(tmp_path, "tennis", old.date().isoformat(), "x", "succeeded", old.astimezone(timezone.utc), "daily")
    assert (now.date() - old.date()).days == 2
    assert D.manifest_activity("tennis", ts, tmp_path)[0] is True


def test_only_relevant_modes_count(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    day = _local_day(now)
    _manifest(tmp_path, "nba", day, "a", "dormant", now - timedelta(hours=1), "pregame")
    _manifest(tmp_path, "nba", day, "b", "succeeded", now - timedelta(minutes=10), "health")      # 唔係資料抓取
    assert D.manifest_activity("nba", now.timestamp(), tmp_path)[0] is False


def test_unreadable_newer_manifest_is_not_silently_ignored(tmp_path):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    day = _local_day(now)
    _manifest(tmp_path, "nba", day, "a", "succeeded", now - timedelta(hours=5), "pregame")
    bad = tmp_path / "nba" / day / "pregame" / "z" / "attempt-1.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{not json")
    os.utime(bad, (now.timestamp() - 60, now.timestamp() - 60))
    act, why = D.manifest_activity("nba", now.timestamp(), tmp_path)
    assert act is None and "讀唔到" in why


# ---- 2. 逐產物、按賽程 ----------------------------------------------------------

def _touch(p, mtime=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x")
    if mtime:
        os.utime(p, (mtime, mtime))


def _au_manifest(runs, now, meetings, unopened=(), state="succeeded"):
    dt = datetime.fromtimestamp(now - 3600, timezone.utc)
    return _manifest(runs, "au", _local_day(dt), "10:00", state, dt, "morning",
                     {"steps": [{"step": "discover", "status": "ok", "race_day": datetime.fromtimestamp(now).date().isoformat(), "api_venues": [k.split("|")[1] for k in meetings if k.split("|")[0] == datetime.fromtimestamp(now).date().isoformat() and k.split("|")[1] not in D.HK_VENUES]}], "dashboard_validation": {"meetings": meetings, "odds_not_open": list(unopened)}})


def _au_rows(tmp_path, monkeypatch, runs):
    monkeypatch.setattr(D, "_au_root", lambda: tmp_path)
    monkeypatch.setattr(D, "_hk_root", lambda: tmp_path / "hk")
    return {r["source"]: r for r in D.check_sources(D.build_sources(NOW, runs), NOW, {"au": (True, "t"), "hkjc": (True, "t")})
            if r["domain"] == "au"}


def test_au_each_confirmed_meeting_needs_racecard_and_formguide(tmp_path, monkeypatch):
    day = datetime.fromtimestamp(NOW).date()
    runs = tmp_path / "runs"
    _au_manifest(runs, NOW, [f"{day}|Bendigo", f"{day}|Tamworth", f"{day - timedelta(days=1)}|Old", f"{day}|ShaTin"])
    a = tmp_path / f"{day} Bendigo Race 1-8"
    b = tmp_path / "Archive" / f"{day} Tamworth Race 1-7"
    _touch(a / "Race 1 Racecard.md", NOW - 2 * H)
    _touch(a / "Race 1 Formguide.md", NOW - 2 * H)
    _touch(b / "Race 1 Racecard.md", NOW - 3 * H)                    # Tamworth 冇 Formguide
    _touch(tmp_path / f"{day - timedelta(days=1)} Old Race 1-8" / "Race 1 Formguide.md", NOW - 1 * H)   # 舊場次新 Formguide 唔可以掩蓋
    rows = _au_rows(tmp_path, monkeypatch, runs)
    assert rows["Racecard（每個今日場次都要有）"]["status"] == "ok"
    assert rows["Formguide（每個今日場次都要有）"]["status"] == "dead"      # 一個場次冇 Formguide


def test_au_confirmed_meeting_with_no_folder_is_dead(tmp_path, monkeypatch):
    # Sol 2：整個場次冇建目錄，舊制由「已存在目錄」推斷 → 漏報
    day = datetime.fromtimestamp(NOW).date()
    runs = tmp_path / "runs"
    _au_manifest(runs, NOW, [f"{day}|Bendigo", f"{day}|Tamworth"])
    for v in ("Bendigo",):
        for n in ("Racecard", "Formguide"):
            _touch(tmp_path / f"{day} {v} Race 1-8" / f"Race 1 {n}.md", NOW - H)
    rows = _au_rows(tmp_path, monkeypatch, runs)
    assert rows["Racecard（每個今日場次都要有）"]["status"] == "dead"
    assert rows["Formguide（每個今日場次都要有）"]["status"] == "dead"


def test_au_prices_per_meeting_with_unopened_exemption(tmp_path, monkeypatch):
    # Sol 2：兩個場次只有一個有價，Sportsbet／Betfair 都唔可以報 ok；未開盤場次（run 自己算嘅 odds_not_open）豁免
    day = datetime.fromtimestamp(NOW).date()
    runs = tmp_path / "runs"
    _au_manifest(runs, NOW, [f"{day}|Bendigo", f"{day}|Tamworth"])
    for v in ("Bendigo", "Tamworth"):
        d = tmp_path / f"{day} {v} Race 1-8"
        _touch(d / "Race 1 Racecard.md", NOW - H)
        _touch(d / "Race 1 Formguide.md", NOW - H)
    d = tmp_path / f"{day} Bendigo Race 1-8"
    _touch(d / "odds_history.json", NOW - H)
    _touch(d / "betfair_odds_history.json", NOW - H)
    rows = _au_rows(tmp_path, monkeypatch, runs)
    assert rows["Sportsbet 賠率快照（逐場；未開盤場次豁免）"]["status"] == "dead"
    assert rows["Betfair 賠率（逐場）"]["status"] == "warn"
    import shutil
    shutil.rmtree(runs)
    _au_manifest(runs, NOW, [f"{day}|Bendigo", f"{day}|Tamworth"], unopened=[f"{day}|Tamworth"])
    rows = _au_rows(tmp_path, monkeypatch, runs)
    assert rows["Sportsbet 賠率快照（逐場；未開盤場次豁免）"]["status"] == "ok"
    assert rows["Betfair 賠率（逐場）"]["status"] == "warn"


def test_au_yesterdays_validation_does_not_prove_no_meetings_today(tmp_path, monkeypatch):
    day = datetime.fromtimestamp(NOW).date()
    runs = tmp_path / "runs"
    dt = datetime.fromtimestamp(NOW - 20 * H, timezone.utc)                       # 20 鐘前（昨日）嘅 run，淨係列昨日場次
    _manifest(runs, "au", _local_day(dt), "10:00", "succeeded", dt, "morning",
              {"dashboard_validation": {"meetings": [f"{day - timedelta(days=1)}|Old"], "odds_not_open": []}})
    rows = _au_rows(tmp_path, monkeypatch, runs)
    assert rows["Racecard（每個今日場次都要有）"]["status"] == "error"


def test_au_unknown_schedule_is_error_not_ok(tmp_path, monkeypatch):
    rows = _au_rows(tmp_path, monkeypatch, tmp_path / "runs")
    assert rows["Racecard（每個今日場次都要有）"]["status"] == "error"


def _hk_ts(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=ZoneInfo("Asia/Hong_Kong")).timestamp()


def _hk_watch(runs, now, meeting=None, state="succeeded"):
    dt = datetime.fromtimestamp(now - 3600, timezone.utc)
    payload = {"meeting": meeting} if meeting else {"reason": "no_future_racecard"}
    return _manifest(runs, "hkjc", _local_day(dt), "21:15", "dormant" if not meeting else state, dt, "watch", payload)


def _hk_rows(now, runs, hk, monkeypatch, tmp_path):
    monkeypatch.setattr(D, "_au_root", lambda: tmp_path / "au")
    monkeypatch.setattr(D, "_hk_root", lambda: hk)
    monkeypatch.setenv("WC_HKJC_STATE", str(tmp_path / "no-state.json"))       # 預設冇排程 state（唔讀真嘢）
    return {r["source"]: r for r in D.check_sources(D.build_sources(now, runs), now, {"hkjc": (True, "t")}) if r["domain"] == "hkjc"}


SEC = "HKJC 逐駒分段（pit_sections.json last_date；賽後重建）"


def test_hk_cards_follow_scheduler_fixture_even_when_dir_missing(tmp_path, monkeypatch):
    # Sol 3：下一賽日目錄缺失 + 上次賽後第 3 日；排程 watch 已見到 12-02 賽日 → 排位表要報 dead
    now = _hk_ts(2026, 12, 1)
    runs, hk = tmp_path / "runs", tmp_path / "hk"
    (hk / "2026-11-29_ShaTin").mkdir(parents=True)
    _hk_watch(runs, now, "2026-12-02|HappyValley")
    rows = _hk_rows(now, runs, hk, monkeypatch, tmp_path)
    assert rows["HKJC 排位表（下一賽日）"]["status"] == "dead"
    _touch(hk / "2026-12-02_HappyValley" / "12-02 Race 1 排位表.md", now - 3600)
    _touch(hk / "2026-12-02_HappyValley" / "12-02 Race 1 賽績.md", now - 3600)
    rows = _hk_rows(now, runs, hk, monkeypatch, tmp_path)
    assert rows["HKJC 排位表（下一賽日）"]["status"] == "ok"
    assert rows["HKJC 晨操（下一賽日；賽前 1 日內）"]["status"] == "dead"


def test_hk_far_fixture_and_offseason_not_expected(tmp_path, monkeypatch):
    now = _hk_ts(2026, 12, 1)
    runs, hk = tmp_path / "runs", tmp_path / "hk"
    hk.mkdir()
    _hk_watch(runs, now, "2026-12-09|ShaTin")                                  # 8 日後：未到出排位
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)["HKJC 排位表（下一賽日）"]["status"] == "dormant"
    import shutil
    shutil.rmtree(runs)
    _hk_watch(runs, now, None)                                                 # 官方站冇未來排位表 = 休季
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)["HKJC 排位表（下一賽日）"]["status"] == "dormant"
    shutil.rmtree(runs)
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)["HKJC 排位表（下一賽日）"]["status"] == "error"   # 冇 watch = 未能確認


def test_hk_sections_judged_by_last_date_content(tmp_path, monkeypatch):
    # Sol 3：超過 14 日冇更新 pit_sections 唔可以由 dead 變 ok；檔案重寫（mtime 新）但 last_date 冇前進都唔算
    now = _hk_ts(2026, 12, 20)
    runs, hk = tmp_path / "runs", tmp_path / "hk"
    (hk / "2026-11-29_ShaTin").mkdir(parents=True)
    (hk / "2026-12-13_ShaTin").mkdir()
    _hk_watch(runs, now, None)
    sec = hk / "HKJC_Sections" / "pit_sections.json"
    sec.parent.mkdir()
    sec.write_text(json.dumps({"last_date": "2026-11-29"}))                    # mtime 係而家，但冇覆蓋 12-13
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)[SEC]["status"] == "dead"
    sec.write_text(json.dumps({"last_date": "2026-12-13"}))
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)[SEC]["status"] == "ok"
    sec.write_text("{broken")
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)[SEC]["status"] == "error"


def test_hk_sections_grace_after_race_day(tmp_path, monkeypatch):
    now = _hk_ts(2026, 12, 1)                                                  # 11-29 賽後第 2 日
    runs, hk = tmp_path / "runs", tmp_path / "hk"
    (hk / "2026-11-29_ShaTin").mkdir(parents=True)
    (hk / "2026-11-26_HappyValley").mkdir()
    _hk_watch(runs, now, None)
    sec = hk / "HKJC_Sections" / "pit_sections.json"
    sec.parent.mkdir()
    sec.write_text(json.dumps({"last_date": "2026-11-26"}))
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)[SEC]["status"] == "dead"     # 11-29 已過緩衝仲未入庫


def test_hk_today_uses_hong_kong_date():
    # 悉尼 12-01 00:30（AEDT）= 香港 11-30 21:30
    syd = datetime(2026, 12, 1, 0, 30, tzinfo=ZoneInfo("Australia/Sydney")).timestamp()
    assert D.hk_today(syd).isoformat() == "2026-11-30"


# ---- 3 + 5. TennisMyLife 匯入結果、SQLite 有界唯讀 ------------------------------

def _db(tmp_path):
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE raw_api_responses (id INTEGER PRIMARY KEY, provider_name TEXT, endpoint TEXT, status_code INT, fetched_at TEXT, response_json TEXT, entity_external_id TEXT)")
    con.execute("CREATE TABLE player_match_history (id INTEGER PRIMARY KEY, source_provider TEXT, provider_match_id TEXT, "
                "player_id INT, tour TEXT, match_date TEXT, created_at TEXT, tournament_level TEXT, UNIQUE(source_provider, provider_match_id, player_id))")
    con.execute("CREATE TABLE matches (source_provider TEXT, match_date TEXT, start_time_utc TEXT, tour TEXT, tournament_id INT, fixture_status TEXT DEFAULT 'ACTIVE')")
    con.execute("CREATE TABLE tournament_levels (tournament_id INT, tour TEXT, level TEXT)")
    con.execute("CREATE TABLE betfair_price_snapshots (id INTEGER PRIMARY KEY, market_id TEXT, fetched_at TEXT)")
    con.commit()
    return db, con


def test_tennis_provider_last_ignores_errors(tmp_path):
    db, con = _db(tmp_path)
    con.executemany("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES (?,?,?,?)", [
        ("p", "/x", 200, "2026-11-05T07:01:28Z"), ("p", "/x", 500, "2026-11-29T07:00:00Z")])
    con.commit()
    assert D.tennis_provider_last("p", db=db) == D._iso_ts("2026-11-05T07:01:28Z")


def test_provider_last_not_lost_when_other_providers_push_ids_up(tmp_path, monkeypatch):
    # Sol 5：一筆只舊一分鐘嘅成功記錄，因其他 provider 推高 id 越出窗口而被當冇數據
    monkeypatch.setattr(D, "SQL_ID_WINDOW", 10)
    db, con = _db(tmp_path)
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES ('tml','/c',200,'2026-11-30T11:59:00Z')")
    con.executemany("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES ('other','/c',200,'2026-11-30T12:00:00Z')",
                    [()] * 50)
    con.commit()
    assert D.tennis_provider_last("tml", db=db) == D._iso_ts("2026-11-30T11:59:00Z")
    assert D.tennis_provider_last("never", db=db) is None


def test_tml_coverage_advances_even_without_new_rows(tmp_path):
    # Sol 4：成功匯入相同資料冇新 created_at —— 睇覆蓋（最新 match_date）而唔係 created_at
    db, con = _db(tmp_path)
    con.executemany("INSERT INTO player_match_history (source_provider,provider_match_id,player_id,tour,match_date,created_at) VALUES (?,?,?,?,?,?)", [
        ("tennismylife_history", "m1", 1, "ATP", "2026-11-28", "2026-10-01T00:00:00Z"),      # created_at 好舊
        ("tennismylife_history", "m0", 1, "ATP", "2026-11-01", "2026-10-01T00:00:00Z"),
        ("tennismylife_history", "w1", 2, "WTA", "2026-01-01", "2026-10-01T00:00:00Z"),
        ("other", "x", 3, "ATP", "2026-11-30", "2026-11-30T00:00:00Z")])
    con.commit()
    cov = D.tennis_history_coverage("tennismylife_history", "ATP", db=db)
    assert cov == D._iso_ts("2026-11-28T00:00:00Z")
    now = D._iso_ts("2026-11-30T13:00:00Z")
    assert st(D.check_sources([D.Source("x", "覆蓋", D.TML_COVERAGE_MAX_LAG_DAYS * 24, lambda: cov)], now, ACT)) == ["ok"]
    stuck = D._iso_ts("2026-10-20T00:00:00Z")                                        # 覆蓋 41 日冇前進
    assert st(D.check_sources([D.Source("x", "覆蓋", D.TML_COVERAGE_MAX_LAG_DAYS * 24, lambda: stuck)], now, ACT)) == ["dead"]
    plan = " ".join(r[3] for r in D._ro(db).execute(
        "EXPLAIN QUERY PLAN SELECT MAX(match_date) FROM player_match_history WHERE source_provider=? AND COALESCE(tournament_level,'') <> 'CHALLENGER'", ("a",)))
    assert "source_provider=?" in plan                                               # 用 per-source 索引 prefix，唔係全表


def test_tml_atp_and_challenger_coverage_judged_separately(tmp_path):
    # Sol 4：ATP 同 Challenger 各自覆蓋；Challenger 停咗唔可以被 ATP 前進蓋住（反之亦然）
    db, con = _db(tmp_path)
    con.executemany("INSERT INTO player_match_history (source_provider,provider_match_id,player_id,tour,match_date,tournament_level) VALUES (?,?,?,?,?,?)", [
        ("tennismylife_history", "a1", 1, "ATP", "2026-11-22", "ATP_FINALS"),
        ("tennismylife_history", "a2", 1, "ATP", "2026-11-10", "ATP_500"),
        ("tennismylife_history", "u1", 1, "ATP", "2026-09-01", None),
        ("tennismylife_history", "c1", 2, "ATP", "2026-10-01", "CHALLENGER"),     # Challenger 停咗 60 日
        ("other", "c9", 3, "ATP", "2026-11-30", "CHALLENGER")])
    con.commit()
    atp = D.tennis_history_coverage("tennismylife_history", "ATP", db=db)
    ch = D.tennis_history_coverage("tennismylife_history", "CHALLENGER", db=db)
    assert atp == D._iso_ts("2026-11-22T00:00:00Z") and ch == D._iso_ts("2026-10-01T00:00:00Z")
    now = D._iso_ts("2026-11-30T13:00:00Z")
    lim = D.TML_COVERAGE_MAX_LAG_DAYS * 24
    rows = D.check_sources([D.Source("x", "ATP", lim, lambda: atp), D.Source("x", "CH", lim, lambda: ch)], now, ACT)
    assert st(rows) == ["ok", "dead"]
    assert any("Challenger" in s.name for s in D.build_sources(now, tmp_path) if s.domain == "tennis")


def test_hk_sections_expected_includes_race_day_with_no_folder(tmp_path, monkeypatch):
    # Sol 3：賽日資料夾整個冇建，排程 state 見過嗰日 → 分段表 last_date 落後要報 dead，唔可以因為淨係睇資料夾就 ok
    now = _hk_ts(2026, 12, 5)
    runs, hk = tmp_path / "runs", tmp_path / "hk"
    (hk / "2026-11-22_ShaTin").mkdir(parents=True)
    _hk_watch(runs, now, None)
    sec = hk / "HKJC_Sections" / "pit_sections.json"
    sec.parent.mkdir()
    sec.write_text(json.dumps({"last_date": "2026-11-22"}))
    assert _hk_rows(now, runs, hk, monkeypatch, tmp_path)[SEC]["status"] == "ok"        # 只睇資料夾：以為 11-22 係最新
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"meetings": {"2026-11-29|ShaTin": {}, "2026-11-29_ShaTin": {}, "2026-12-02|HappyValley": {}}}))
    monkeypatch.setenv("WC_HKJC_STATE", str(state))
    rows = {r["source"]: r for r in D.check_sources(D.build_sources(now, runs), now, {"hkjc": (True, "t")}) if r["domain"] == "hkjc"}
    assert rows[SEC]["status"] == "dead"                                                # 排程見過 12-02／11-29 → 要覆蓋
    assert D.hk_scheduler_race_days() == {Date.fromisoformat("2026-11-29"), Date.fromisoformat("2026-12-02")}


def test_sqlite_queries_are_readonly_and_deadlined(tmp_path):
    db, con = _db(tmp_path)
    ro = D._ro(db)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO betfair_price_snapshots (market_id) VALUES ('m')")
    ro.close()
    assert D.tennis_latest_row("betfair_price_snapshots", "fetched_at", db=db) is None


def test_sqlite_deadline_interrupts_slow_query(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    monkeypatch.setattr(D, "SQL_DEADLINE_S", -1.0)                       # 死線已過 → 下一次 progress callback 即中斷
    ro = D._ro(db)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x<5000000) SELECT count(*) FROM c").fetchone()


def test_sqlite_lock_is_error_not_dormant(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,status_code,fetched_at) VALUES ('p','/',200,'2026-11-30T00:00:00Z')")
    con.commit()
    con.execute("BEGIN EXCLUSIVE")
    real_connect = sqlite3.connect                                       # 先攞真嘅，唔好令 monkeypatch 遞迴自己
    monkeypatch.setattr(D.sqlite3, "connect", lambda *a, **k: real_connect(*a, **{**k, "timeout": 0.05}))
    rows = D.check_sources([D.Source("x", "t", 30, lambda: D.tennis_provider_last("p", db=db))], NOW, {"x": (False, "dormant")})
    con.rollback()
    assert st(rows) == ["error"]
    assert "locked" in rows[0]["error"] and "Recursion" not in rows[0]["error"]


# ---- 4. WTA 官方數據唔登記 ------------------------------------------------------

def test_wta_official_stats_not_registered():
    names = " ".join(s.name for s in D.build_sources())
    assert "WTA" not in names


# ---- 6. Telegram 去重 -----------------------------------------------------------

def _rep(rows, jobs=(), levels=None):
    return {"job_levels": levels or {}, "date": "2026-11-30", "summary": {"dead_sources": 0, "dormant_domains": [], "field_alerts": 0, "stale_jobs": 0,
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


def test_stale_job_alert_clears_when_job_observed_healthy_and_realerts(tmp_path, monkeypatch):
    # Sol 6：已告警嘅 job 一定要有「觀察到健康」先清得走；恢復後再過期要再報
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    D.write_and_notify(_rep([], jobs=["j1"], levels={"j1": "bad"}), telegram=True)
    assert len(sent) == 1
    D.write_and_notify(_rep([], jobs=["j1"], levels={"j1": "bad"}), telegram=True)
    assert len(sent) == 1
    D.write_and_notify(_rep([], levels={"j1": "ok"}), telegram=True)                  # 恢復
    assert len(sent) == 2 and "已恢復" in sent[1][0] and "j1" in sent[1][0]
    D.write_and_notify(_rep([], jobs=["j1"], levels={"j1": "bad"}), telegram=True)    # 再過期 → 再報
    assert len(sent) == 3


def test_paused_job_clears_open_alert_silently(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    D.write_and_notify(_rep([], jobs=["j1"], levels={"j1": "bad"}), telegram=True)
    D.write_and_notify(_rep([], levels={"j1": "removed"}), telegram=True)
    assert len(sent) == 1
    assert json.loads((tmp_path / "data_health" / "alert_state.json").read_text())["open"] == {}
    D.write_and_notify(_rep([], jobs=["j1"], levels={"j1": "bad"}), telegram=True)
    assert len(sent) == 2


def test_schedule_freshness_records_levels(tmp_path, monkeypatch):
    import job_freshness as J
    plist = tmp_path / "Library" / "LaunchAgents"
    plist.mkdir(parents=True)
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"state": "succeeded"}))
    monkeypatch.setattr(J, "REGISTRY", {"good": ([str(good)], 24), "paused": ([str(tmp_path / "none")], 24)})
    (plist / "com.antigravity.good.plist").write_text("x")
    monkeypatch.setattr(D, "HOME", tmp_path)
    monkeypatch.setattr(D, "launchd_last_exit", lambda label: 0)
    levels = {}
    assert D.schedule_freshness(levels) == []
    assert levels == {"good": "ok", "paused": "removed"}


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
    monkeypatch.setattr(D, "launchd_last_exit", lambda label: 0)
    res = D.schedule_freshness()
    assert [r["label"] for r in res] == ["lab"]


def test_real_launchd_exit_code_reaches_classify(tmp_path, monkeypatch):
    # Sol 7：輸出新鮮但 launchd 話今次崩潰（退出碼 2）、最新 run 冇狀態可證明自癒 → 唔可以報健康
    import job_freshness as J
    plist = tmp_path / "Library" / "LaunchAgents"
    plist.mkdir(parents=True)
    out = tmp_path / "out.log"
    out.write_text("old but fresh log")
    monkeypatch.setattr(J, "REGISTRY", {"lab": ([str(out)], 24)})
    (plist / "com.antigravity.lab.plist").write_text("x")
    monkeypatch.setattr(D, "HOME", tmp_path)
    seen = []
    real = J.classify
    monkeypatch.setattr(J, "classify", lambda label, code, *a, **k: seen.append(code) or real(label, code, *a, **k))
    monkeypatch.setattr(D, "launchd_last_exit", lambda label: 2)
    levels = {}
    result = D.schedule_freshness(levels)
    assert result and result[0]["label"] == "lab"
    assert seen == [2] and levels["lab"] == "warn"                       # 唔再當 None／0 = ok


def test_launchd_last_exit_parses_launchctl(monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="x\n\tlast exit code = 78\n", returncode=0))
    assert D.launchd_last_exit("lab") == 78
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no launchctl")))
    with pytest.raises(RuntimeError, match="查詢失敗"):
        D.launchd_last_exit("lab")


def test_unloaded_launchd_with_fresh_output_is_warn(tmp_path, monkeypatch):
    import subprocess
    import job_freshness as J
    plist = tmp_path / "Library" / "LaunchAgents"
    plist.mkdir(parents=True)
    (plist / "com.antigravity.lab.plist").write_text("x")
    out = tmp_path / "out.json"
    out.write_text('{"state":"succeeded"}')
    monkeypatch.setattr(D, "HOME", tmp_path)
    monkeypatch.setattr(J, "REGISTRY", {"lab": ([str(out)], 24)})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="", returncode=113))
    levels = {}
    assert D.schedule_freshness(levels)[0]["level"] == "warn"
    assert levels["lab"] == "warn"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="state = running", returncode=0))
    assert D.launchd_last_exit("lab") is None


def test_per_domain_coverage_error_makes_summary_not_ok(monkeypatch):
    monkeypatch.setattr(D, "build_sources", lambda *a, **k: [])
    monkeypatch.setattr(D, "check_sources", lambda *a, **k: [])
    monkeypatch.setattr(D, "schedule_freshness", lambda levels=None: [])
    monkeypatch.setattr(D, "field_alerts", lambda day: {"nba": [], "tennis": []})
    monkeypatch.setattr(D, "coverage_gaps", lambda day: {"nba": {"error": "壞咗"}, "tennis": {"date": "x", "gaps": []}})
    rep = D.build("2026-11-30", NOW)
    assert rep["summary"]["ok"] is False and any("coverage[nba]" in e for e in rep["summary"]["check_errors"])


def test_field_health_import_failure_is_not_green(monkeypatch):
    monkeypatch.setitem(sys.modules, "field_health_sports", None)       # import → ImportError
    rep_fa = D.field_alerts("2026-11-30")
    assert "error" in rep_fa
    monkeypatch.setattr(D, "check_sources", lambda *a, **k: [])
    monkeypatch.setattr(D, "build_sources", lambda *a, **k: [])
    monkeypatch.setattr(D, "schedule_freshness", lambda levels=None: [])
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


def test_au_discovery_includes_meeting_missing_from_dashboard(tmp_path, monkeypatch):
    day = datetime.fromtimestamp(NOW).date().isoformat()
    runs = tmp_path / "runs"
    dt = datetime.fromtimestamp(NOW - H, timezone.utc)
    _manifest(runs, "au", day, "10:00", "succeeded", dt, "morning", {
        "steps": [{"step": "discover", "status": "ok", "race_day": day, "api_venues": ["Bendigo", "Tamworth"]}],
        "dashboard_validation": {"meetings": [f"{day}|Bendigo"], "odds_not_open": []}})
    for name in ("odds_history.json", "betfair_odds_history.json"):
        _touch(tmp_path / f"{day} Bendigo Race 1-8" / name, NOW - H)
    rows = _au_rows(tmp_path, monkeypatch, runs)
    assert rows["Sportsbet 賠率快照（逐場；未開盤場次豁免）"]["status"] == "dead"
    assert rows["Betfair 賠率（逐場）"]["status"] == "warn"


def test_manifest_directory_scan_error_is_not_ignored(tmp_path, monkeypatch):
    d = tmp_path / "nba" / "2026-11-30"
    d.mkdir(parents=True)
    original = D.os.scandir
    def fail(path):
        if Path(path) == d:
            raise PermissionError("denied")
        return original(path)
    monkeypatch.setattr(D.os, "scandir", fail)
    with pytest.raises(PermissionError, match="denied"):
        D.manifest_activity("nba", NOW, tmp_path)


def test_activity_ignores_newer_run_for_different_target_date(tmp_path):
    now = datetime(2026, 12, 1, 12, 0).astimezone()
    old = _manifest(tmp_path, "nba", "2026-12-01", "a", "dormant", now - timedelta(hours=2), "pregame")
    newer = _manifest(tmp_path, "nba", "2026-12-02", "b", "succeeded", now - timedelta(hours=1), "pregame")
    for p, day in ((old, "2026-12-01"), (newer, "2026-12-02")):
        data = json.loads(p.read_text())
        data["target_date"] = day
        p.write_text(json.dumps(data))
    assert D.manifest_activity("nba", now.timestamp(), tmp_path)[0] is False


def test_tennis_previous_target_and_au_evening_race_day(tmp_path):
    now = datetime(2026, 12, 1, 7, 45).astimezone()
    for domain, mode, payload in (("tennis", "daily", {}), ("au", "evening", {"steps": [{"step": "discover", "race_day": "2026-12-01"}]})):
        p = _manifest(tmp_path, domain, "2026-11-30", "x", "succeeded", now - timedelta(hours=9), mode, payload)
        m = json.loads(p.read_text()); m["target_date"] = "2026-11-29" if domain == "tennis" else "2026-11-30"; p.write_text(json.dumps(m))
        assert D.manifest_activity(domain, now.timestamp(), tmp_path)[0] is True


def test_nba_all_games_started_is_active(tmp_path):
    now = datetime(2026, 12, 1, 7, 45).astimezone()
    _manifest(tmp_path, "nba", "2026-12-01", "x", "dormant", now, "pregame", {"steps": [{"reason": "all_games_started"}]})
    assert D.manifest_activity("nba", now.timestamp(), tmp_path)[0] is True


def test_au_empty_api_failed_is_unknown(tmp_path):
    now = datetime(2026, 12, 1, 7, 45).astimezone()
    _manifest(tmp_path, "au", "2026-12-01", "x", "failed", now, "morning", {"steps": [{"step": "discover", "status": "ok", "race_day": "2026-12-01", "api_venues": []}]})
    assert D.au_expected(now.timestamp(), tmp_path)["known"] is False


def test_hk_watch_notification_date_counts(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"notifications": {"racecard_available": "2026-11-29|ShaTin"}}))
    monkeypatch.setenv("WC_HKJC_STATE", str(state))
    assert D.hk_sections_expected(tmp_path, _hk_ts(2026, 12, 5), tmp_path / "runs") == Date(2026, 11, 29)


def test_hk_previous_watch_meeting_survives_new_watch(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_HKJC_STATE", str(tmp_path / "missing"))
    now = _hk_ts(2026, 12, 5)
    runs = tmp_path / "runs"
    _manifest(runs, "hkjc", "2026-11-28", "x", "succeeded", datetime(2026, 11, 28, tzinfo=timezone.utc), "watch", {"meeting": "2026-11-29|ShaTin"})
    _hk_watch(runs, now, "2026-12-06|ShaTin")
    assert D.hk_sections_expected(tmp_path, now, runs) == Date(2026, 11, 29)


def test_au_failed_empty_discovery_does_not_hide_confirmed_list(tmp_path):
    now = datetime(2026, 12, 1, 7, 45).astimezone()
    _manifest(tmp_path, "au", "2026-12-01", "old", "succeeded", now - timedelta(hours=2), "morning", {"steps": [{"step": "discover", "status": "ok", "race_day": "2026-12-01", "api_venues": ["Bendigo"]}]})
    _manifest(tmp_path, "au", "2026-12-01", "new", "failed", now - timedelta(hours=1), "morning", {"steps": [{"step": "discover", "status": "ok", "race_day": "2026-12-01", "api_venues": []}]})
    result = D.au_expected(now.timestamp(), tmp_path)
    assert result["known"] and result["meetings"] == [("2026-12-01", "Bendigo")]


def test_tennis_today_activity_fixtures_and_unreadable_db(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo("Australia/Sydney")).timestamp()
    assert D.tennis_activity(now, db)[0] is None
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,entity_external_id,status_code,fetched_at) VALUES ('sportsbet','/mock/odds','2026-12-01',200,'2026-11-30T20:00:00Z')")
    con.commit()
    assert D.tennis_activity(now, db)[0] is False
    source = D.Source('tennis', '盤口', 30, lambda: now)
    assert D.check_sources([source], now, {'tennis': D.tennis_activity(now, db)})[0]['status'] == 'dormant'
    con.execute("INSERT INTO matches (source_provider,match_date,start_time_utc) VALUES ('composite','2026-11-30','2026-11-30T23:00:00Z')")
    con.commit()
    assert D.tennis_activity(now, db)[0] is True
    monkeypatch.setattr(D, '_tennis_db', lambda: tmp_path / 'missing.db')
    assert D.domain_activity(now)['tennis'][0] is None
    source = D.Source('tennis', '盤口', 30, lambda: now)
    assert D.check_sources([source], now, {'tennis': D.domain_activity(now)['tennis']})[0]['status'] == 'warn'


def test_tml_independent_group_activity_and_failed_import(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    con.execute("INSERT INTO player_match_history (source_provider,provider_match_id,player_id,tour,match_date,tournament_level) VALUES ('other','a',1,'ATP','2026-11-29','ATP_250')")
    con.commit()
    monkeypatch.setattr(D, '_tennis_db', lambda: db)
    assert D.tennis_group_activity(now.timestamp(), 'ATP')[0] is True
    assert D.tennis_group_activity(now.timestamp(), 'CHALLENGER')[0] is False
    con.execute("INSERT INTO tournament_levels VALUES (1,'ATP','CHALLENGER')")
    con.execute("INSERT INTO matches (tour,tournament_id,match_date) VALUES ('ATP',1,'2026-11-30')")
    con.commit()
    assert D.tennis_group_activity(now.timestamp(), 'CHALLENGER')[0] is True
    _manifest(tmp_path, 'tennis', '2026-12-01', 'a', 'partial', now, 'daily', {'stage_timings': [{'stage': 'history_lowtier', 'status': 'failed'}]})
    source = D.Source('tennis', 'TML', 504, lambda: now.timestamp(), active=lambda: (True, '有賽'), warning=lambda: D.tennis_import_warning(now.timestamp(), tmp_path))
    result = D.check_sources([source], now.timestamp(), {})[0]
    assert result['status'] == 'warn' and 'history_lowtier' in result['error']


def test_au_two_empty_discoveries_required(tmp_path):
    now = datetime(2026, 12, 1, 7, 45).astimezone()
    step = {'steps': [{'step': 'discover', 'status': 'ok', 'race_day': '2026-12-01', 'api_venues': []}]}
    _manifest(tmp_path, 'au', '2026-12-01', 'a', 'succeeded', now - timedelta(hours=3), 'morning', step)
    assert not D.au_expected(now.timestamp(), tmp_path)['known']
    _manifest(tmp_path, 'au', '2026-12-01', 'b', 'succeeded', now - timedelta(minutes=30), 'morning', step)
    result = D.au_expected(now.timestamp(), tmp_path)
    assert not result['known'] and result['meetings'] == []
    _manifest(tmp_path, 'au', '2026-12-01', 'c', 'failed', now, 'morning', {'steps': [{'step': 'discover', 'status': 'failed', 'race_day': '2026-12-01', 'api_venues': []}]})
    assert not D.au_expected(now.timestamp(), tmp_path)['known']


def test_au_betfair_sunshine_coast_before_and_after_deadline(tmp_path, monkeypatch):
    now = datetime(2026, 11, 29, 7, 45).astimezone()
    day = now.date().isoformat()
    runs = tmp_path / 'runs'
    _au_manifest(runs, now.timestamp(), [f'{day}|Sunshine Coast'])
    folder = tmp_path / f'{day} Sunshine Coast Race 1-8'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': (now + timedelta(hours=6)).timestamp()}}))
    monkeypatch.setattr(D, '_au_root', lambda: tmp_path)
    def row(at):
        source = next(s for s in D.build_sources(at, runs) if s.name == 'Betfair 賠率（逐場）')
        return D.check_sources([source], at, {})[0]
    early = row(now.timestamp())
    assert early['status'] == 'ok' and '未到期' in early['active_reason']
    assert row((now + timedelta(hours=5)).timestamp())['status'] == 'dead'
    (folder / 'Race_Start_Times.json').unlink()
    assert row(now.timestamp())['status'] == 'warn'


def test_tml_latest_pipeline_source_errors_warn(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(D, '_tennis_db', lambda: db)
    payload = json.dumps({'errors': [{'source': 'history_lowtier', 'error': 'timeout'}]})
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,response_json,fetched_at) VALUES (?,?,?,?)", ('tennis_wc_pipeline', '/run-daily/source-errors', payload, '2026-11-30T20:00:00Z'))
    con.commit()
    assert 'history_lowtier' in D.tennis_import_warning(now.timestamp(), tmp_path)
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,response_json,fetched_at) VALUES (?,?,?,?)", ('tennis_wc_pipeline', '/run-daily/source-errors', '{"errors": []}', '2026-11-30T20:01:00Z'))
    con.commit()
    assert D.tennis_import_warning(now.timestamp(), tmp_path) is None


def test_tennis_not_listed_and_successful_fixture_capture(tmp_path):
    db, con = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
    con.executemany("INSERT INTO matches (match_date, fixture_status) VALUES ('2026-12-01', 'NOT_LISTED')", [()] * 55)
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,entity_external_id,status_code,fetched_at) VALUES ('sportsbet','/mock/odds','2026-12-01',500,'2026-11-30T20:00:00Z')")
    con.commit()
    source = D.Source('tennis', '盤口', 30, lambda: now - 31 * H)
    assert D.check_sources([source], now, {'tennis': D.tennis_activity(now, db)})[0]['status'] == 'warn'
    con.execute("UPDATE raw_api_responses SET status_code=200")
    con.commit()
    assert D.tennis_activity(now, db)[0] is False
    con.execute("INSERT INTO matches (match_date,fixture_status) VALUES ('2026-12-01','ACTIVE')")
    con.commit()
    assert D.tennis_activity(now, db)[0] is True


def test_au_empty_discoveries_do_not_hide_dashboard(tmp_path):
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    step = {'steps': [{'step': 'discover', 'status': 'ok', 'race_day': '2026-12-01', 'api_venues': []}]}
    _manifest(tmp_path, 'au', '2026-12-01', 'a', 'partial', now - timedelta(hours=3), 'morning', step)
    _manifest(tmp_path, 'au', '2026-12-01', 'b', 'succeeded', now - timedelta(hours=1), 'morning', step)
    _manifest(tmp_path, 'au', '2026-12-01', 'c', 'succeeded', now - timedelta(hours=4), 'evening', {'dashboard_validation': {'meetings': ['2026-12-01|Bendigo']}})
    result = D.au_expected(now.timestamp(), tmp_path)
    assert not result['known'] and result['meetings'] == [('2026-12-01', 'Bendigo')]


def test_au_betfair_stale_due_not_masked_by_unknown(tmp_path, monkeypatch):
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    runs = tmp_path / 'runs'
    _au_manifest(runs, now.timestamp(), ['2026-12-01|Bendigo', '2026-12-01|Tamworth'])
    folder = tmp_path / '2026-12-01 Bendigo Race 1-8'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': (now + timedelta(minutes=30)).timestamp()}}))
    _touch(folder / 'betfair_odds_history.json', now.timestamp() - 31 * H)
    monkeypatch.setattr(D, '_au_root', lambda: tmp_path)
    source = next(s for s in D.build_sources(now.timestamp(), runs) if s.name == 'Betfair 賠率（逐場）')
    assert D.check_sources([source], now.timestamp(), {})[0]['status'] == 'dead'
    _touch(folder / 'betfair_odds_history.json', now.timestamp())
    other = tmp_path / '2026-12-01 Tamworth Race 1-8'
    other.mkdir()
    _touch(other / 'betfair_odds_history.json', now.timestamp())
    assert D.check_sources([source], now.timestamp(), {})[0]['status'] == 'warn'


def test_tml_group_warning_and_latest_manifest_vs_db(tmp_path, monkeypatch):
    db, con = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(D, '_tennis_db', lambda: db)
    payload = {'errors': [], 'warnings': [{'source': 'history_lowtier', 'warning': 'csv_not_found', 'kind': 'CHALLENGER'}]}
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,response_json,fetched_at) VALUES (?,?,?,?)", ('tennis_wc_pipeline', '/run-daily/source-errors', json.dumps(payload), '2026-11-30T20:00:00Z'))
    con.commit()
    assert D.tennis_import_warning(now.timestamp(), tmp_path, 'CHALLENGER')
    assert D.tennis_import_warning(now.timestamp(), tmp_path, 'ATP') is None
    _manifest(tmp_path, 'tennis', '2026-12-01', 'new', 'succeeded', now - timedelta(minutes=1), 'daily', {'stage_timings': [{'stage': 'history_lowtier', 'status': 'ok'}]})
    assert D.tennis_import_warning(now.timestamp(), tmp_path, 'CHALLENGER') is None
    con.execute("UPDATE raw_api_responses SET fetched_at='2026-11-30T20:44:30Z'")
    con.commit()
    assert D.tennis_import_warning(now.timestamp(), tmp_path, 'CHALLENGER')


def test_tennis_composite_empty_after_timeouts_is_not_dormant(tmp_path):
    db, con = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,entity_external_id,status_code,fetched_at,response_json) VALUES ('composite','/mock/upcoming-matches','2026-12-01',200,'2026-11-30T20:00:00Z','[]')")
    con.commit()
    source = D.Source('tennis', '盤口', 30, lambda: now - 31 * H)
    assert D.check_sources([source], now, {'tennis': D.tennis_activity(now, db)})[0]['status'] == 'warn'
    con.execute("INSERT INTO raw_api_responses (provider_name,endpoint,entity_external_id,status_code,fetched_at) VALUES ('sportsbet','/mock/odds','2026-12-01',200,'2026-11-30T14:00:00Z')")
    con.commit()
    assert D.tennis_activity(now, db)[0] is None


def test_au_betfair_dashboard_only_stale_due(tmp_path, monkeypatch):
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    runs = tmp_path / 'runs'
    _manifest(runs, 'au', '2026-12-01', 'a', 'succeeded', now, 'morning', {'dashboard_validation': {'meetings': ['2026-12-01|Bendigo']}})
    folder = tmp_path / '2026-12-01 Bendigo Race 1-8'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': (now + timedelta(minutes=30)).timestamp()}}))
    _touch(folder / 'betfair_odds_history.json', now.timestamp() - 31 * H)
    monkeypatch.setattr(D, '_au_root', lambda: tmp_path)
    source = next(s for s in D.build_sources(now.timestamp(), runs) if s.name == 'Betfair 賠率（逐場）')
    assert D.check_sources([source], now.timestamp(), {})[0]['status'] == 'dead'
    _touch(folder / 'betfair_odds_history.json', now.timestamp())
    assert D.check_sources([source], now.timestamp(), {})[0]['status'] == 'warn'


def test_tennis_import_warning_reads_partial_success_manifest(tmp_path, monkeypatch):
    db, _ = _db(tmp_path)
    now = datetime(2026, 12, 1, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(D, '_tennis_db', lambda: db)
    analysis = {'stage_timings': [{'stage': 'history_lowtier', 'status': 'ok'}],
                'imports': {'history_lowtier': {'matches': 50, 'held_identity_conflicts': 3}},
                'errors': [], 'warnings': [{'source': 'history_lowtier', 'warning': 'identity_conflicts_summary'}],
                'error_count': 0, 'warning_count': 1}
    _manifest(tmp_path, 'tennis', '2026-12-01', 'a', 'succeeded', now, 'daily', {'source_analyses': [analysis]})
    assert D.tennis_import_warning(now.timestamp(), tmp_path)


def test_tennis_output_checks_detect_zero_and_prop_collapse(tmp_path):
    import sqlite3
    db = tmp_path / 'tennis.db'
    con = sqlite3.connect(db)
    con.executescript('''
        CREATE TABLE matches(id INTEGER, match_date TEXT);
        CREATE TABLE match_results(match_id INTEGER, source_provider TEXT, winner_player_id INTEGER);
        CREATE TABLE player_match_history(match_date TEXT, source_provider TEXT, history_status TEXT);
        CREATE TABLE prop_tracker(match_date TEXT, result_status TEXT);
        INSERT INTO matches VALUES(1,'2026-12-15');
        INSERT INTO match_results VALUES(1,'tennisexplorer',1);
        INSERT INTO player_match_history VALUES('2026-12-15','tennisexplorer','ACTIVE');
    ''')
    con.executemany('INSERT INTO prop_tracker VALUES (?, ?)',
                    [('2026-12-15', 'WON')] * 18 + [('2026-12-15', 'PENDING')] * 2 +
                    [('2026-12-16', 'WON')] * 4 + [('2026-12-16', 'PENDING')] * 16)
    con.commit()
    con.close()
    checks = D.tennis_output_checks('2026-12-18', db, now=datetime.fromisoformat('2026-12-18T17:59:00+11:00').timestamp())
    assert [row['status'] for row in checks] == ['dead', 'dead', 'dead']

    con = sqlite3.connect(db)
    con.execute("DELETE FROM prop_tracker WHERE match_date='2026-12-16'")
    con.commit()
    con.close()
    checks = D.tennis_output_checks('2026-12-18', db, now=datetime.fromisoformat('2026-12-18T17:59:00+11:00').timestamp())
    assert [row['status'] for row in checks] == ['dormant', 'dormant', 'dormant']
    assert '樣本不足' in checks[2]['error']

    con = sqlite3.connect(db)
    con.executemany('INSERT INTO prop_tracker VALUES (?, ?)', [('2026-12-16', 'PENDING')] * 19)
    con.commit()
    con.close()
    checks = D.tennis_output_checks('2026-12-18', db, now=datetime.fromisoformat('2026-12-18T17:59:00+11:00').timestamp())
    assert [row['status'] for row in checks] == ['dead', 'dead', 'dormant']
    assert '樣本不足' in checks[2]['error']


def test_tennis_output_checks_sydney_settlement_boundary_and_warning(tmp_path):
    import sqlite3
    db = tmp_path / 'tennis.db'
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE matches(id INTEGER, match_date TEXT);
        CREATE TABLE match_results(match_id INTEGER, source_provider TEXT, winner_player_id INTEGER);
        CREATE TABLE player_match_history(match_date TEXT, source_provider TEXT, history_status TEXT);
        CREATE TABLE prop_tracker(match_date TEXT, result_status TEXT);
        INSERT INTO matches VALUES(1,'2026-12-16');
        INSERT INTO match_results VALUES(1,'tennisexplorer',1);
        INSERT INTO player_match_history VALUES('2026-12-16','tennisexplorer','ACTIVE');
    """)
    con.executemany('INSERT INTO prop_tracker VALUES (?, ?)',
                    [('2026-12-15', 'WON')] * 95 + [('2026-12-15', 'PENDING')] * 5 +
                    [('2026-12-16', 'WON')] * 74 + [('2026-12-16', 'PENDING')] * 26 +
                    [('2026-12-17', 'WON')] * 18 + [('2026-12-17', 'PENDING')] * 82)
    con.commit()
    con.close()
    before = D.tennis_output_checks('2026-12-18', db, now=datetime.fromisoformat('2026-12-18T17:59:00+11:00').timestamp())
    after = D.tennis_output_checks('2026-12-18', db, now=datetime.fromisoformat('2026-12-18T22:00:00+11:00').timestamp())
    assert before[2]['status'] == 'warn'
    assert '2026-12-16' in before[2]['error']
    assert [row['status'] for row in after] == ['dead', 'dead', 'dead']
    assert all('2026-12-17' in row['error'] for row in after)
    rep = {'date': '2026-12-18', 'summary': {'dead_sources': 3, 'field_alerts': 0, 'stale_jobs': 0, 'dormant_domains': []},
           'sources': after, 'field_alerts': {}, 'stale_jobs': [], 'coverage_gaps': {}}
    output = D.render(rep)
    assert '2026-12-17 有效行 0' in output
    assert '從未（按賽程）' not in output


def test_scheduled_health_alone_triggers_detached_summary(monkeypatch, tmp_path):
    import research_update_worker
    monkeypatch.setattr(D, 'control_root', lambda: tmp_path)
    calls = []
    monkeypatch.setattr(research_update_worker, 'launch', lambda root, **kwargs: calls.append((root, kwargs)))
    report = _rep([])
    report["date"] = datetime.now(D.ZoneInfo("Australia/Sydney")).date().isoformat()
    D.write_and_notify(report, telegram=False)
    assert not calls
    D.write_and_notify(report, telegram=True, refresh=True)
    assert calls == [(tmp_path, {'mode': 'health'})]
    assert (tmp_path / 'data_health/latest.json').exists()


def test_atomic_report_failure_preserves_previous_latest(tmp_path, monkeypatch):
    target = tmp_path / 'latest.json'
    target.write_text('{"version":"old"}')
    def fail(*args):
        raise OSError('interrupted')
    monkeypatch.setattr(D.os, 'replace', fail)
    import pytest
    with pytest.raises(OSError):
        D._atomic_report(target, '{"version":"new"}')
    assert json.loads(target.read_text()) == {'version': 'old'}
    assert sorted(p.name for p in tmp_path.iterdir()) == ['latest.json']


def test_au_result_audit_uses_paper_settlement_without_rewriting(tmp_path, monkeypatch):
    day = '2026-12-19'
    now = datetime(2026, 12, 20, 7, 45, tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
    monkeypatch.setattr(D, 'au_expected', lambda *a: {'known': True, 'meetings': [(day, 'Example')]})
    def audit():
        return D.au_result_check(now, root=tmp_path)
    assert audit()['status'] == 'error'
    folder = tmp_path / 'Archive' / (day + ' Example Race 1-1')
    folder.mkdir(parents=True)
    sheet = folder / 'Race_Results_Reflector.md'
    shadow = folder / 'AU_Exotic_Shadow.json'
    saved = folder / 'AU_Exotic_Shadow_Settlement.json'
    sheet.write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n5th: #4 D\n-5th: #6 F\n')
    race = {'sealed_at': day+'T10:00:00+11:00', 'race_start': day+'T14:00:00+11:00',
            'Q': [{'combo': [1, 6], 'price': 6, 'price_captured_at': day+'T10:03:00+11:00'},
                  {'combo': [2, 6]}]}
    shadow.write_text(json.dumps({'races': {'1': race}}))
    result = audit()
    assert result['status'] == 'warn' and not saved.exists()
    counts = result['runtime']
    assert counts['pending_priced'] == 1 and counts['pending'] == 2 and counts['pending_races'] == 1
    assert counts['irregular'] == counts['finish_gaps'] == counts['stale'] == counts['podiums'] == 1
    sheet.write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #4 D\n5th: #6 F\n')
    import au_exotic_settlement
    au_exotic_settlement.settle_meeting(folder)
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()}
    assert audit()['status'] == 'ok'
    assert before == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()}
    saved.write_text('{}')
    assert audit()['runtime']['stale'] == 1 and saved.read_text() == '{}'
    sheet.write_text(sheet.read_text() + '## Race 1\n1st: #2 B\n')
    assert audit()['status'] == 'error'
    sheet.write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #1 A\n')
    assert audit()['status'] == 'error'


def test_au_result_audit_distinguishes_closed_day_from_missing_feed(tmp_path, monkeypatch):
    now = datetime(2026, 12, 20, 7, 45, tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
    for known, status in [(False, 'warn'), (True, 'dormant')]:
        monkeypatch.setattr(D, 'au_expected', lambda *a: {'known': known, 'meetings': []})
        assert D.au_result_check(now, root=tmp_path)['status'] == status


def test_source_notes_read_only_expected_day_and_never_raise_a_new_alert(tmp_path, monkeypatch):
    import tennis_source_health as te
    au = tmp_path / 'au'
    folder = au / '2026-12-20 Test Race 1-7'
    folder.mkdir(parents=True)
    (au / '2026-12-19 Other Race 1-6').mkdir()
    (au / '2026-12-20 Link Race 1-6').symlink_to(folder)
    monkeypatch.setattr(D, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(D, '_au_root', lambda: au)
    stamp = datetime(2026,12,20,7,45,tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
    assert D.daily_observations('2026-12-19', stamp) == {}
    observed = D.daily_observations('2026-12-20', stamp)
    assert observed['fixed_q']['races_expected'] == 7
    assert observed['fixed_q']['before_cutoff']
    assert observed['tennis_history']['code'] == 'missing_selection'
    assert observed['tennis_history']['review_day'] == '2026-12-18'
    assert not observed['tennis_history']['automatic_alert']
    assert not any(folder.iterdir())
    def broken(*a, **k):
        raise OSError('/private/data')
    monkeypatch.setattr(te, 'audit_previous_daily', broken)
    notes = D.daily_observations('2026-12-20', stamp)
    assert notes['tennis_history'] == {'code': 'check_unavailable'}
    assert notes['fixed_q'] == observed['fixed_q']
    assert '/private/' not in json.dumps(notes)


def _job_report(level):
    key = "central-wong-choi.offsite-backup"
    report = _rep([], levels={key: level} if level else {})
    if level in ("warn", "bad"):
        report["stale_jobs"] = [{"label": key, "level": level, "message": "incomplete" if level == "warn" else "failed"}]
    return report


def test_job_worsening_realerts_once_and_only_resolves_after_ok(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    for level in ("warn", "warn", None, "bad", "bad", None, "warn", "bad", "ok", "ok"):
        D.write_and_notify(_job_report(level), telegram=True)
    assert len(sent) == 4 and all(a == 'primary' for _, a in sent)
    assert "⚠️" in sent[0][0] and all("failed" in msg for msg, _ in sent[1:3])
    assert "已恢復" in sent[-1][0]


def test_failed_delivery_does_not_swallow_worsening_or_issue_fake_recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    _tg(monkeypatch, OK_SENT)
    D.write_and_notify(_job_report("warn"), telegram=True)
    before = (tmp_path / "data_health/alert_state.json").read_bytes()
    sent = _tg(monkeypatch, {"ok": False, "status": "disabled"})
    D.write_and_notify(_job_report("bad"), telegram=True)
    assert "failed" in sent[0][0] and before == (tmp_path / "data_health/alert_state.json").read_bytes()
    new = _tg(monkeypatch, OK_SENT)
    for level in ("bad", "bad", "removed", "ok"):
        D.write_and_notify(_job_report(level), telegram=True)
    assert len(new) == 1 and "failed" in new[0][0] and "已恢復" not in new[0][0]


def test_check_errors_are_actionable_without_disclosing_exception_text(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    report = _rep([])
    report['summary']['check_errors'] = ['synthetic-private']
    report['field_alerts'] = {'nba': [{'kind': 'error', 'detail': 'synthetic-private', 'field': 'A'}]}
    report['coverage_gaps'] = {'tennis': {'error': 'synthetic-private'}}
    for _ in range(2):
        D.write_and_notify(report, telegram=True)
    assert len(sent) == 1 and 'NBA' in sent[0][0] and 'TENNIS' in sent[0][0]
    assert 'synthetic-private' in (tmp_path / "data_health/latest.json").read_text()
    D.write_and_notify(_rep([("A", "dead")]), telegram=True)
    assert not any('synthetic-private' in msg or '已恢復' in msg for msg, _ in sent)
    healthy = _rep([("A", "dead")])
    healthy['field_alerts'] = {'nba': [{'kind': 'empty'}]}
    healthy['coverage_gaps'] = {'tennis': {'date': None, 'gaps': []}}
    D.write_and_notify(healthy, telegram=True)
    assert len(sent) == 2
    healthy['field_alerts']['nba'] = []
    healthy['coverage_gaps']['tennis']['date'] = '2026-11-28'
    D.write_and_notify(healthy, telegram=True)
    assert len(sent) == 3 and '已恢復' in sent[-1][0] and 'NBA' in sent[-1][0] and 'TENNIS' in sent[-1][0]


def test_read_error_is_reported_even_without_dead_source_or_job(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    for value in (True, True, False):
        r = _rep([])
        if value:
            r['summary']['check_errors'] = ['private-message']
        D.write_and_notify(r, telegram=True)
    assert len(sent) == 2 and "已恢復" in sent[1][0]
    assert all("private-message" not in msg for msg, _ in sent)


def test_missing_configured_backup_job_is_not_an_intentional_pause(tmp_path, monkeypatch):
    import offsite_backup
    import job_freshness as J
    name = 'central-wong-choi.offsite-backup'
    config = tmp_path / "config"
    monkeypatch.setattr(offsite_backup, "CONFIG", config)
    monkeypatch.setattr(D, "HOME", tmp_path)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(J, "REGISTRY", {name: ([], 30)})
    levels = {}
    assert not D.schedule_freshness(levels) and levels[name] == "removed"
    config.touch()
    assert D.schedule_freshness(levels)[0]['level'] == 'bad' and levels[name] == "bad"
    (tmp_path / "paused-launchd").mkdir()
    (tmp_path / "paused-launchd" / f"com.antigravity.{name}.plist").touch()
    assert not D.schedule_freshness(levels) and levels[name] == "removed"


@pytest.mark.parametrize("value", [NOW + 1, NOW + 86400, float('nan'), float('inf'), 'tomorrow', True, 10**500])
@pytest.mark.parametrize("by_schedule", [True, False])
def test_clock_failure_does_not_clear_or_stop_other_checks(value, by_schedule):
    broken = D.Source("x", "clock", None if by_schedule else 30, lambda: value,
                      since=(lambda: NOW-H) if by_schedule else None)
    a, b = D.check_sources([broken, src('next', 1, 30)], NOW, ACT)
    assert a['status'] == 'error' and not a['fresh'] and a['age_h'] is None
    assert b['status'] == 'ok'
    assert D._alarm_state(_rep([("clock", a['status'])]))["src:tennis:clock"] == "bad"


def test_timestamp_exactly_now_is_valid_and_warning_cannot_hide_a_future_value():
    regular, other = D.check_sources([
        src('match', 0, 30), src('conflict', -5, 30, warning=lambda: 'otherwise warn')], NOW, ACT)
    assert regular['status'] == 'ok'
    assert other['status'] == 'error' and '時鐘' in other['error']


def test_exception_body_in_local_report_only(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)

    def broken():
        raise RuntimeError("individual-confidential-reason")

    r = _rep([], jobs=['auditjob'], levels={'auditjob': 'bad'})
    r['sources'] = D.check_sources([D.Source("x", "read-A", 5, broken),
                                    D.Source("x", "read-B", 5, lambda: NOW, warning=broken)], NOW, ACT)
    r['stale_jobs'][0].update(level="bad", read_failure=True, message="individual-confidential-reason")
    D.write_and_notify(r, telegram=True)
    assert len(sent) == 1 and "read-A" in sent[0][0] and 'auditjob' in sent[0][0]
    assert 'individual-confidential-reason' not in sent[0][0]
    assert "individual-confidential-reason" in (tmp_path/'data_health'/'latest.json').read_text()


@pytest.mark.parametrize('sample', ['https://example.invalid/?data=private', "token=private",
                                   "job\n/private/var/private", "Error: private", '/Users/private/log',
                                   'API_KEY=private', '/private', 'failed path=/private'])
def test_telegram_changes_keep_operational_information_and_drop_sensitive_fields(sample):
    report = _rep([('first', 'warn')], jobs=['job'])
    report['sources'][0].update(note=sample, error='今日候選 3 場')
    report['stale_jobs'][0]['message'] = sample
    report['runtime_checks'] = [{'domain': 'x', 'status': 'warn', 'source': 'r', 'error': sample}]
    safe = D.render(D._telegram_changes(report))
    assert 'private' not in safe and '今日候選 3 場' in safe and '本機每日報告' in safe
    assert sample == report['stale_jobs'][0]['message']


def test_dynamic_names_and_recovery_notice_do_not_repeat_sensitive_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = _tg(monkeypatch, OK_SENT)
    label = 'https://example.invalid/private'
    for state, level in (('dead', 'bad'), ('ok', 'ok')):
        report = _rep([('/private', state)], jobs=[label] if level == 'bad' else [], levels={label: level})
        report['summary']['dormant_domains'] = ['path=/private']
        D.write_and_notify(report, telegram=True)
    assert len(sent) == 2 and '已恢復' in sent[-1][0]
    assert all('private' not in text and '本機每日報告' in text for text, *_ in sent)
    assert D._telegram_detail('12/20 共 3/10，平均 0.4 秒') == '12/20 共 3/10，平均 0.4 秒'


def test_source_updated_during_live_read_does_not_override_pinned_time(monkeypatch):
    clock = [NOW]
    def read():
        clock[0] = NOW + 4
        return NOW + 3
    monkeypatch.setattr(D.time,"time", lambda:clock[0])
    s = D.Source('x', 'sample', 1, read)
    live = D.check_sources([s], activity=ACT)[0]
    assert live['status'] == 'ok' and live['age_h'] >= 0
    assert D.check_sources([s], NOW, ACT)[0]['status'] == 'error'
    future = D.Source('x','sample',1, lambda: NOW + 5)
    assert D.check_sources([future],activity=ACT)[0]['status'] == 'error'


def test_backup_config_error_does_not_abort_other_jobs(tmp_path,monkeypatch):
    import sys
    import job_freshness
    key = 'central-wong-choi.offsite-backup'
    monkeypatch.setattr(D, 'HOME', tmp_path)
    monkeypatch.setattr(job_freshness,'REGISTRY',{key:(), 'other':()})
    monkeypatch.setattr(job_freshness,'STEP_LABELS',{'other'})
    monkeypatch.setattr(job_freshness,'classify',lambda *a:('ok','verified'))
    monkeypatch.setitem(sys.modules,'offsite_backup',None)
    levels = {}
    rows = D.schedule_freshness(levels)
    assert levels == {key:'bad','other':'ok'}
    assert len(rows)==1 and rows[0]['read_failure'] is True
