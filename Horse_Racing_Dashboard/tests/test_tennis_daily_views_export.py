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


def test_merge_takes_local_daily_views_even_when_the_live_card_is_unavailable():
    sys.path.insert(0, str(DASHBOARD_DIR))
    import generate_static

    old = {"sports": {"tennis": {"validation_status": "valid", "analysis_run_id": "tennis:2026-12-20", "daily_views": {"a": 1}}}}
    new = {"sports": {"tennis": {"validation_status": "unavailable", "analysis_run_id": "tennis:unavailable", "daily_views": {"b": 2}}}}
    assert generate_static._merge_sports_feed(old, new)["sports"]["tennis"]["daily_views"] == {"b": 2}
    assert generate_static._merge_sports_feed(old, {"sports": {}})["sports"]["tennis"]["daily_views"] == {"a": 1}
