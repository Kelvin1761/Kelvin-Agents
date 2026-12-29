"""K253 第 4 點：每日頁「今日預測」同「值得考慮嘅注」，零注原因由每關實際剷走數計。"""
from __future__ import annotations

import json

from datetime import datetime, timedelta

import pytest

from conftest import configure_test_db

DAY = "2026-12-29"
START = "2026-12-29T01:00:00Z"
GOOD = {"version": 1, "source_quality": 0.8, "profiles": {"serve_return": {
    "1": {"matches": 12, "serve": {"hold_rate": 0.7}},
    "2": {"matches": 9, "serve": {"hold_rate": 0.66}}}}}
THIN = {"version": 1, "source_quality": 0.8, "profiles": {"serve_return": {
    "1": {"matches": 2, "serve": {"hold_rate": 0.7}},
    "2": {"matches": 9, "serve": {"hold_rate": 0.66}}}}}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    init_db()
    c = get_connection()
    c.executemany("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'WTA','t','now','now')",
                  [(1, "Ann"), (2, "Bea"), (3, "Cat"), (4, "Dee"), (5, "Eve"), (6, "Fay"), (7, "Gia/Hal"), (8, "Ivy/Joy")])
    c.executemany("INSERT INTO tournaments (id,name,tour,external_id,source_provider,created_at,updated_at) "
                  "VALUES (?,?,'WTA',?,'t','now','now')",
                  [(1, "WTA Brisbane", "b"), (2, "ITF W15 Cairo", "c"), (3, "UTR Pro Series", "u"), (4, "Colina", "k")])
    c.execute("INSERT INTO tournament_levels (tournament_id,tour,level,source_provider,raw_response_id,created_at,updated_at) "
              "VALUES (4,'WTA','WTA_125','t',0,'now','now')")
    c.commit()
    yield c
    c.close()


def _match(c, mid, tournament, a, b, day=DAY, start=START):
    c.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,"
              "round,source_provider,created_at,updated_at,start_time_utc) VALUES (?,?,'WTA',?,?,?,?,'R1','t','now','now',?)",
              (mid, f"m{mid}", day, tournament, a, b, start))
    c.commit()


def _prediction(c, mid, *, model, market, edge, selection_id=1, selection="Ann", player_a=None):
    pricing = {"pricing": {"model": {"player_a_probability": player_a}}}
    c.execute("INSERT INTO predictions (match_id,feature_set_version,selection_player_id,selection_name,model_probability,"
              "no_vig_market_probability,edge,decision,stake_units,confidence,risk,pricing_json,created_at) "
              "VALUES (?,'v',?,?,?,?,?,'MODEL',0,0,'',?,'2026-12-28T10:00:00Z')",
              (mid, selection_id, selection, model, market, edge, json.dumps(pricing)))
    c.commit()


def _prop(c, mid=1, *, evidence=GOOD, is_value=True, odds=2.0, edge=0.08):
    from tennis_wc.store.ledger import record_rows

    record_rows(c, [dict(match_id=mid, match_date=DAY, match_label="Ann vs Bea", market_key="first_set_winner_1",
                         line=0.5, selection="Ann", side="over", prop_scope="player_first_set", subject_player_id=1,
                         decimal_odds=odds, model_prob=0.5, model_prob_raw=0.55, temper_strength=0.9,
                         market_prob_fair=0.47, blended_prob=0.5, edge=edge, ev=0.1, predicted_mean=0.55,
                         stake_units=1.0, is_value=is_value, feed_market_key="winner_related",
                         feed_market_name="Set 1 Winner", feed_selection_name="Ann", feed_line=None,
                         pricing_evidence_json=json.dumps(evidence))], "2026-12-28T10:00:00Z")


def _build(c, day=DAY):
    from tennis_wc.publish import daily_view
    return daily_view.build(c, day)


def test_no_fixtures_is_not_reported_as_no_main_events(conn):
    view = _build(conn)
    assert view["status"] == "ok" and view["no_pick_reason"] == "no_fixtures"
    assert "唔代表冇賽事" in view["no_pick_text"]


def test_low_tier_only_lists_nothing_and_counts_them(conn):
    _match(conn, 2, 2, 3, 4)
    _match(conn, 3, 3, 5, 6)
    _match(conn, 4, 1, 7, 8)  # 雙打：唔計
    view = _build(conn)
    assert view["predictions"] == []
    assert view["funnel"]["singles"] == 2 and view["funnel"]["main"] == 0
    assert view["low_tier_matches"] == 2 and view["no_pick_reason"] == "no_main_events"
    assert view["low_tier_text"] == "另有 2 場低級別賽事（UTR／ITF），模型冇資料，唔列。"


def test_prediction_numbers_are_the_engine_row_not_recomputed(conn):
    _match(conn, 1, 1, 1, 2)
    _prediction(conn, 1, model=0.61, market=0.55, edge=0.0412)   # edge 刻意唔等於 0.61−0.55
    view = _build(conn)
    [p] = view["predictions"]
    assert (p["model_probability"], p["market_probability"], p["edge"]) == (0.61, 0.55, 0.0412)
    assert p["selection_name"] == "Ann" and p["has_market"] and p["tier_label"] == "巡迴賽"
    assert view["no_pick_reason"] == "no_market"
    assert "主要賽事 1 場" in view["no_pick_text"]


def test_no_market_prediction_uses_stored_player_a_probability(conn):
    _match(conn, 1, 1, 1, 2)
    _prediction(conn, 1, model=None, market=None, edge=None, selection_id=None, selection=None, player_a=0.58)
    [p] = _build(conn)["predictions"]
    assert p["has_market"] is False and p["model_probability"] == 0.58 and p["selection_name"] == "Ann"


def test_wta125_is_main_and_labelled_from_the_shared_level(conn):
    from tennis_wc.pricing.props import match_tier

    _match(conn, 5, 4, 1, 2)
    assert match_tier(conn, 5) == ("TOUR", "WTA_125")
    [p] = _build(conn)["predictions"]
    assert p["tier_label"] == "WTA125"


@pytest.mark.parametrize("kwargs,reason", [
    (dict(evidence=THIN), "data_incomplete"),
    (dict(evidence={**GOOD, "source_quality": 0.5}), "data_incomplete"),
    (dict(is_value=False), "no_edge"),
    (dict(odds=3.4), "odds_cap"),
    (dict(edge=0.25), "disagreement"),
    (dict(), "other_gates"),
])
def test_zero_pick_reason_is_the_first_gate_that_empties(conn, kwargs, reason):
    _match(conn, 1, 1, 1, 2)
    _prop(conn, **kwargs)
    conn.execute("INSERT INTO featured_run_log VALUES (?, '23:00', 'r1', 'now')", (DAY,))
    view = _build(conn)
    assert view["no_pick_reason"] == reason
    assert view["funnel"]["main"] == 1 and view["funnel"]["priced"] == 1
    assert view["no_pick_text"]


def test_a_frozen_pick_means_no_reason(conn):
    _match(conn, 1, 1, 1, 2)
    _prop(conn)
    conn.execute("INSERT INTO featured_picks (prop_id,match_id,match_date,rank,run_label,market_key,selection,"
                 "match_label,start_time_utc,odds,featured_at) VALUES (1,1,?,1,'23:00','first_set_winner_1','Ann',"
                 "'Ann vs Bea',?,2.0,'now')", (DAY, START))
    conn.commit()
    view = _build(conn)
    assert view["picks"] == 1 and view["no_pick_reason"] is None and view["predictions"][0]["picked"]


def test_unreadable_data_says_so(conn):
    _match(conn, 1, 1, 1, 2)
    conn.execute("ALTER TABLE prop_tracker RENAME TO prop_tracker_gone")
    view = _build(conn)
    assert view["status"] == "unreadable" and view["no_pick_reason"] == "unreadable"
    assert view["no_pick_text"].startswith("讀唔到") and "唔代表冇賽事" in view["no_pick_text"]


def test_report_and_telegram_split_predictions_and_picks(conn):
    from tennis_wc.publish import daily_view, report
    from tennis_wc.select import featured

    _match(conn, 1, 1, 1, 2)
    _match(conn, 2, 2, 3, 4)
    _prediction(conn, 1, model=0.61, market=0.55, edge=0.0412)
    _prop(conn, is_value=False)
    text = report.render(DAY)
    assert text.index("今日預測（紙上、未證實賺錢）") < text.index("值得考慮嘅注：精選 0／10")
    assert "Ann vs Bea｜WTA Brisbane（巡迴賽）｜模型 Ann 61.0%｜莊家（去水）55.0%｜差距 +4.1 百分點" in text
    assert "另有 1 場低級別賽事（UTR／ITF）" in text and "Cat vs Dee" not in text
    assert "零注：主要賽事 1 場、資料齊 1 場，模型冇優勢" in text

    empty = featured.performance([])
    view = daily_view.build(conn, DAY)
    card = featured.telegram_message(DAY, [], kind="main", perf=empty, view=view)
    assert card.index("今日預測") < card.index("值得考慮嘅注") < card.index("聽日暫時無精選：主要賽事 1 場")
    old = featured.telegram_message(DAY, [], kind="main", perf=empty)
    assert "今日預測" not in old and "聽日暫時無精選。明朝 09:00" in old


def test_telegram_is_a_summary_and_incomplete_data_is_flagged(conn):
    from tennis_wc.publish import daily_view

    _match(conn, 1, 1, 1, 2)
    _prediction(conn, 1, model=0.48, market=0.11, edge=0.37)
    _prop(conn, evidence=THIN)
    view = daily_view.build(conn, DAY)
    assert view["predictions"][0]["data_complete"] is False
    assert any("資料未齊，只供參考" in line for line in daily_view.prediction_lines(view))
    short = daily_view.telegram_prediction_lines(view)
    assert "主要賽事 1 場，資料未齊 1 場" in short[0] and "Ann vs Bea" not in "\n".join(short)


def test_internal_event_codes_are_not_shown_as_names(conn):
    from tennis_wc.publish.daily_view import _event_name

    assert _event_name("380-2026") is None and _event_name("") is None
    assert _event_name("WTA 125 Quito") == "WTA 125 Quito"


def test_before_the_selection_pass_zero_picks_is_not_blamed_on_rules(conn):
    _match(conn, 1, 1, 1, 2)
    _prop(conn)
    view = _build(conn)
    assert view["selected"] is False and view["no_pick_reason"] == "not_selected_yet"
    assert "21:00" in view["no_pick_text"] and "剷走" not in view["no_pick_text"]


@pytest.mark.parametrize("column,value", [("fixture_status", "NOT_LISTED"), ("fixture_status", "SUPERSEDED"), ("source_provider", "mock")])
def test_inactive_and_mock_fixtures_are_not_listed(conn, column, value):
    _match(conn, 1, 1, 1, 2)
    from tennis_wc.publish import daily_view

    conn.execute(f"UPDATE matches SET {column} = ? WHERE id = 1", (value,))
    before = datetime.fromisoformat(START.replace("Z", "+00:00")) - timedelta(hours=1)
    assert daily_view.build(conn, DAY, before)["predictions"] == []


def test_started_match_stays_listed_after_sportsbet_drops_it(conn):
    from tennis_wc.publish import daily_view

    _match(conn, 1, 1, 1, 2)
    conn.execute("UPDATE matches SET fixture_status = 'NOT_LISTED' WHERE id = 1")
    after = datetime.fromisoformat(START.replace("Z", "+00:00")) + timedelta(hours=1)
    assert len(daily_view.build(conn, DAY, after)["predictions"]) == 1


def test_no_prop_market_is_not_called_incomplete_data(conn):
    from tennis_wc.publish import daily_view

    _match(conn, 1, 1, 1, 2)
    _prediction(conn, 1, model=0.61, market=0.55, edge=0.04)
    view = _build(conn)
    assert view["predictions"][0]["data_complete"] is None
    assert not any("資料未齊" in line for line in daily_view.prediction_lines(view))


def test_error_detail_stays_out_of_public_text(conn):
    from tennis_wc.publish import daily_view

    conn.execute("ALTER TABLE prop_tracker RENAME TO prop_tracker_gone")
    view = _build(conn)
    public = "\n".join([view["no_pick_text"], *daily_view.telegram_prediction_lines(view), *daily_view.prediction_lines(view)])
    assert view["error"] and view["error"] not in public


def _run_marker(c, day=DAY, readiness=None, legacy=False):
    from tennis_wc.sources.raw_response_store import store_raw_response

    body = {"mode": "live_full", "errors": [], "warnings": []}
    if not legacy:
        body["readiness"] = readiness
    store_raw_response("tennis_wc_pipeline", "/run-daily/source-errors", {"date": day}, body, 200,
                       "run_daily_source_errors", day, conn=c)
    c.commit()


def test_analysis_completed_only_when_latest_run_marker_is_ready(conn):
    """2026-12-29：當日分析成功但 0 注，feed 停喺舊日；「已完成」要有證據先算，唔可以放寬成永遠成功。"""
    from tennis_wc.publish import daily_view

    assert daily_view.analysis_completed(conn, DAY) is False          # 未分析
    _run_marker(conn, legacy=True)
    assert daily_view.analysis_completed(conn, DAY) is False          # 舊標記冇 readiness：證明唔到
    _run_marker(conn, readiness={"severity": "ok"})
    assert daily_view.analysis_completed(conn, DAY) is True
    assert daily_view.analysis_completed(conn, "2026-12-30") is False  # 第二日唔借
    _run_marker(conn, readiness={"severity": "retry"})
    assert daily_view.analysis_completed(conn, DAY) is False          # 最新一次失敗就唔算
    _match(conn, 2, 2, 3, 4)
    assert _build(conn)["analysis_completed"] is False


def test_record_run_writes_readiness_into_the_marker(conn):
    from tennis_wc import run
    from tennis_wc.publish import daily_view

    run._record_run(DAY, {"source_errors": [], "source_warnings": [],
                          "readiness": {"horizon": "same_day", "severity": "ok", "observed": [], "reasons": []}})
    assert daily_view.analysis_completed(conn, DAY) is True


def test_telegram_does_not_call_unpriced_matches_incomplete(conn):
    from tennis_wc.publish import daily_view

    assert daily_view.telegram_prediction_lines(_build(conn)) == [f"今日預測：未有賽程資料（{daily_view.PAPER_NOTICE}）"]
    _match(conn, 1, 1, 1, 2)
    line = daily_view.telegram_prediction_lines(_build(conn))[0]
    assert "未有玩法盤 1 場" in line and "資料齊" not in line and "資料未齊" not in line
