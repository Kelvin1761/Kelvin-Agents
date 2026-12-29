"""K253 第 4 點：網球 snapshot 帶 daily_views（今日預測＋零注原因），數字由 tennis_wc 出，exporter 唔計。"""
import json
import sys
from pathlib import Path

DASHBOARD_DIR = Path(__file__).resolve().parents[1]
REPO = DASHBOARD_DIR.parent
for path in (DASHBOARD_DIR / "backend", REPO / "tennis-wong-choi" / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

DAY = "2026-12-29"


def _db(tmp_path, monkeypatch):
    db_path = tmp_path / "tennis_wc.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    init_db()
    c = get_connection()
    c.executemany("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','t','now','now')",
                  [(1, "Alex Main"), (2, "Ben Main"), (3, "Carl Low"), (4, "Dan Low")])
    c.executemany("INSERT INTO tournaments (id,name,tour,external_id,source_provider,created_at,updated_at) "
                  "VALUES (?,?,'ATP',?,'t','now','now')", [(1, "Challenger Noumea", "n"), (2, "UTR Pro Series", "u")])
    c.executemany("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,"
                  "round,source_provider,created_at,updated_at,start_time_utc) "
                  "VALUES (?,?,'ATP',?,?,?,?,'R1','t','now','now','2026-12-29T02:00:00Z')",
                  [(1, "a", DAY, 1, 1, 2), (2, "b", DAY, 2, 3, 4)])
    c.execute("INSERT INTO predictions (match_id,feature_set_version,selection_player_id,selection_name,model_probability,"
              "no_vig_market_probability,edge,decision,stake_units,confidence,risk,pricing_json,created_at) "
              "VALUES (1,'v',2,'Ben Main',0.4433,0.4012,0.0321,'MODEL',0,0,'',?,'2026-12-28T10:00:00Z')",
              (json.dumps({"pricing": {}}),))
    c.commit()
    c.close()
    return db_path


def test_snapshot_carries_engine_daily_view_for_the_day_and_next(tmp_path, monkeypatch):
    from services import multisport_exporter
    from services.multisport_exporter import export_tennis_snapshot

    monkeypatch.setattr(multisport_exporter, "sydney_today", lambda: DAY)
    snapshot = export_tennis_snapshot(_db(tmp_path, monkeypatch), target_date=DAY)
    views = snapshot["daily_views"]
    assert set(views) == {DAY, "2026-12-30"}  # 今日同聽日
    view = views[DAY]
    assert view["status"] == "ok"
    [p] = view["predictions"]
    # 原樣搬引擎寫低嘅數（edge 唔等於 0.4433−0.4012），唔重算
    assert (p["selection_name"], p["model_probability"], p["market_probability"], p["edge"]) == (
        "Ben Main", 0.4433, 0.4012, 0.0321)
    assert p["tier_label"] == "挑戰賽" and p["has_market"] is True
    assert view["low_tier_matches"] == 1 and "Carl Low" not in json.dumps(view, ensure_ascii=False)
    assert view["no_pick_reason"] == "no_market"
    # 下一日未有賽程：講明未有資料，唔當冇主要賽事
    assert views["2026-12-30"]["no_pick_reason"] == "no_fixtures"
    assert "唔代表冇賽事" in views["2026-12-30"]["no_pick_text"]


def test_off_season_still_exports_today_and_tomorrow(tmp_path, monkeypatch):
    from services import multisport_exporter

    path = _db(tmp_path, monkeypatch)
    monkeypatch.setattr(multisport_exporter, "sydney_today", lambda: "2027-01-02")
    views = multisport_exporter.export_tennis_snapshot(path, target_date=DAY)["daily_views"]
    assert set(views) == {DAY, "2027-01-02", "2027-01-03"}


def _utr_only_today(tmp_path, monkeypatch, *, readiness="ok", legacy=False, selected=True):
    """2026-12-29 真例：今日 73 場全部 UTR／ITF、0 注；舊日（12-28）有 Sportsbet 盤。"""
    import sqlite3

    path = _db(tmp_path, monkeypatch)
    c = sqlite3.connect(path)
    c.execute("DELETE FROM predictions")
    c.execute("DELETE FROM matches WHERE id = 1")  # 今日淨低 UTR 嗰場
    c.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,"
              "round,source_provider,created_at,updated_at,start_time_utc) "
              "VALUES (3,'c','ATP','2026-12-28',1,1,2,'R1','t','now','now','2026-12-28T02:00:00Z')")
    c.execute("INSERT INTO odds_snapshots (event_id,match_id,bookmaker,market,player_a_odds,player_b_odds,"
              "source_provider,raw_response_id,fetched_at,created_at) "
              "VALUES ('e3',3,'sportsbet','h2h',1.8,2.0,'sportsbet',0,'2026-12-27T22:00:00Z','now')")
    if readiness is not None:
        body = {"mode": "live_full", "errors": [], "warnings": []}
        if not legacy:
            body["readiness"] = {"severity": readiness}
        c.execute("INSERT INTO raw_api_responses (provider_name,endpoint,request_url_hash,request_params_json,"
                  "response_json,status_code,fetched_at,entity_type,entity_external_id,created_at) "
                  "VALUES ('tennis_wc_pipeline','/run-daily/source-errors','h','{}',?,200,"
                  "'2026-12-28T22:30:00Z','run_daily_source_errors',?,'2026-12-28T22:30:00Z')",
                  (json.dumps(body), DAY))
    if selected:
        c.execute("INSERT INTO featured_run_log VALUES (?, '09:00', 'r1', '2026-12-28T22:31:00Z')", (DAY,))
    c.commit()
    c.close()
    return path


def test_completed_zero_pick_today_publishes_today_with_reason(tmp_path, monkeypatch):
    from services import multisport_exporter

    monkeypatch.setattr(multisport_exporter, "sydney_today", lambda: DAY)
    snap = multisport_exporter.export_tennis_snapshot(_utr_only_today(tmp_path, monkeypatch))
    assert snap["analysis_run_id"] == f"tennis:{DAY}"   # 唔係 tennis:2026-12-28
    assert snap["validation_status"] == "valid" and snap["recommendations"] == []
    assert snap["analysis_completed"] is True and snap["no_pick_reason"] == "no_main_events"
    assert "冇主要賽事" in snap["no_pick_text"]
    assert "tennis_zero_pick:no_main_events" in snap["warnings"]


def test_unfinished_or_unproven_today_is_still_reported_as_not_today(tmp_path, monkeypatch):
    """反例：未分析、最新一次 readiness 唔係 ok、舊標記冇 readiness —— 唔准放寬成今日已完成。"""
    from services import multisport_exporter

    monkeypatch.setattr(multisport_exporter, "sydney_today", lambda: DAY)
    for i, kwargs in enumerate((dict(readiness=None), dict(readiness="retry"), dict(readiness="error"),
                                dict(legacy=True))):
        sub = tmp_path / str(i)
        sub.mkdir()
        snap = multisport_exporter.export_tennis_snapshot(_utr_only_today(sub, monkeypatch, **kwargs))
        assert snap["analysis_run_id"] == "tennis:2026-12-28", kwargs
        assert snap["analysis_completed"] is False and snap["no_pick_reason"] is None, kwargs


def test_completed_analysis_without_a_selection_pass_is_not_a_zero_pick_answer(tmp_path, monkeypatch):
    from services import multisport_exporter

    monkeypatch.setattr(multisport_exporter, "sydney_today", lambda: DAY)
    snap = multisport_exporter.export_tennis_snapshot(_utr_only_today(tmp_path, monkeypatch, selected=False))
    assert snap["analysis_run_id"] == f"tennis:{DAY}"
    assert snap["validation_status"] == "unavailable" and snap["no_pick_reason"] is None


def test_merge_keeps_todays_zero_pick_feed_over_yesterdays_bets():
    sys.path.insert(0, str(DASHBOARD_DIR))
    import generate_static

    old = {"sports": {"tennis": {"validation_status": "valid", "analysis_run_id": "tennis:2026-12-28",
                                 "recommendations": [{"id": "tennis:prop:1"}]}}}
    today = {"validation_status": "valid", "analysis_run_id": f"tennis:{DAY}", "recommendations": [],
             "analysis_completed": True, "no_pick_reason": "no_main_events"}
    kept = generate_static._merge_sports_feed(old, {"sports": {"tennis": today}}, today=DAY)["sports"]["tennis"]
    assert kept["analysis_run_id"] == f"tennis:{DAY}" and kept["recommendations"] == []
    assert kept["no_pick_reason"] == "no_main_events"
    # 反例：今日真係未完成（unavailable）就保留舊日，但日期照寫舊日，唔扮今日
    unfinished = dict(today, validation_status="unavailable", analysis_completed=False, no_pick_reason=None)
    kept = generate_static._merge_sports_feed(old, {"sports": {"tennis": unfinished}}, today=DAY)["sports"]["tennis"]
    assert kept["analysis_run_id"] == "tennis:2026-12-28"
    assert "preserved_from_live_snapshot:local_domain_unavailable_or_older" in kept["warnings"]


def test_merge_takes_local_daily_views_even_when_the_live_card_is_unavailable():
    sys.path.insert(0, str(DASHBOARD_DIR))
    import generate_static

    old = {"sports": {"tennis": {"validation_status": "valid", "analysis_run_id": "tennis:2026-12-20", "daily_views": {"a": 1}}}}
    new = {"sports": {"tennis": {"validation_status": "unavailable", "analysis_run_id": "tennis:unavailable", "daily_views": {"b": 2}}}}
    assert generate_static._merge_sports_feed(old, new)["sports"]["tennis"]["daily_views"] == {"b": 2}
    assert generate_static._merge_sports_feed(old, {"sports": {}})["sports"]["tennis"]["daily_views"] == {"a": 1}
