"""實力分新版：正式寫入格式 → 撤回監察 → 通知（EXP-20261224-38）。"""
from __future__ import annotations

import math

import pytest

from tennis_wc.model import match
from tennis_wc.model.match_pricing import price_match_snapshot
from tennis_wc.select import elo_forward
from tennis_wc.store import predictions
from tennis_wc.store.db import get_connection
from tennis_wc.store.migrations import init_db


def _snapshot():
    point = lambda v: {"value": v, "provenance": {"source_provider": "test", "warnings": []}}
    player = lambda o: {"name": "x", "overall_elo": point(o), "surface_elo": point(o)}
    return {"match_context": {"surface": {"value": "hard"}}, "market": {},
            "player_a": player(1600.0), "player_b": player(1600.0),
            "shadow_backbone": {"surface": "hard", "player_a": {"overall": 1700.0, "surface": 1700.0},
                                "player_b": {"overall": 1600.0, "surface": 1600.0}}}


@pytest.fixture
def db(tmp_path, monkeypatch):
    from conftest import configure_test_db
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.setattr(match, "ELO_VERSION", "v2")
    init_db()
    return monkeypatch


def _insert(conn, table, **row):
    """按正式 schema 插入；其餘必填欄補中性值。"""
    for _, name, kind, required, default, key in conn.execute(f"PRAGMA table_info({table})").fetchall():
        if required and default is None and not key:
            row.setdefault(name, 1 if "INT" in kind.upper() or "REAL" in kind.upper() else "test")
    conn.execute(f"INSERT OR IGNORE INTO {table}({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))


def _match(monkeypatch, mid, *, day="2026-12-25", at="2026-12-25T01:00:00+00:00", start="2026-12-25T10:00:00+00:00",
           result_at="2026-12-25T13:00:00+00:00", event=None, players=None):
    a, b = players or (mid * 2, mid * 2 + 1)
    with get_connection() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        for pid in (a, b):
            _insert(conn, "players", id=pid, name=f"p{pid}")
        _insert(conn, "matches", id=mid, provider_match_id=str(mid), match_date=day, player_a_id=a, player_b_id=b,
                start_time_utc=start, market_event_id=event, fixture_status="ACTIVE")
        assert conn.execute("SELECT 1 FROM matches WHERE id=?", (mid,)).fetchone()
        _insert(conn, "match_results", match_id=mid, winner_player_id=a, created_at=result_at)
    monkeypatch.setattr(predictions, "utc_now", lambda: at)
    snap = _snapshot()
    predictions.store_prediction(mid, "test", price_match_snapshot(snap), feature_snapshot=snap)


def _compare(**kw):
    with get_connection() as conn:
        return elo_forward.comparison(conn, "2026-12-25", **kw)


def test_production_rows_reach_the_monitor(db):
    _match(db, 1)
    out = _compare()
    assert (out["n"], out["market_n"]) == (1, 0)            # 冇市場價都照計新舊比較
    p = match.predict_match_probability(_snapshot())["player_a_probability"]
    assert out["rollback"]["delta"] == pytest.approx(-math.log(p) + math.log(.5))


def test_prediction_made_before_the_start_day_never_counts_even_if_rescheduled(db):
    _match(db, 1, at="2026-12-24T01:00:00+00:00")
    assert _compare()["n"] == 0


def test_late_duplicate_and_pre_launch_rows_do_not_count(db):
    _match(db, 1, event="e1")
    _match(db, 2, event="e1")                                                     # 同一場兩個編號
    _match(db, 3, players=(2, 3))                                                 # 同日同一對球員
    _match(db, 4, result_at="2026-12-25T00:30:00+00:00")                          # 預測遲過賽果
    _match(db, 5, at="2026-12-25T11:00:00+00:00")                                 # 開波後先預測
    _match(db, 6, day="2026-12-24")                                               # 上線前
    assert _compare()["n"] == 1


def test_second_id_cannot_hide_an_earlier_or_conflicting_result(db):
    _match(db, 1, event="e1", players=(2, 3), result_at="2026-12-25T00:30:00+00:00")   # 呢個編號賽果早過預測
    _match(db, 2, event="e1", players=(2, 3))
    _match(db, 5, event="e5", players=(8, 9))
    _match(db, 6, event="e5", players=(9, 8))                                          # 勝方唔同
    _match(db, 7)
    assert _compare()["n"] == 1


def test_result_filed_under_an_id_without_a_prediction_still_counts(db):
    _match(db, 1, event="e1")
    _match(db, 2, event="e2")
    with get_connection() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        for mid, event, winner, at, day in ((11, "e1", 2, "2026-12-25T00:30:00+00:00", "2026-12-24"),      # 編號日期早一日
                                            (12, "e2", 5, "2026-12-25T13:00:00+00:00", "2026-12-25")):
            _insert(conn, "matches", id=mid, provider_match_id=str(mid), match_date=day, market_event_id=event,
                    player_a_id=mid * 2, player_b_id=mid * 2 + 1, fixture_status="ACTIVE")
            _insert(conn, "match_results", match_id=mid, winner_player_id=winner, created_at=at)
    assert _compare()["n"] == 0          # 一場賽果早過預測，一場勝方唔同


def test_prices_from_before_the_switch_cannot_enter_the_new_sequence(db):
    import json
    from tennis_wc.select import featured
    db.setattr(match, "ELO_VERSION", "v1")
    _match(db, 1)
    db.setattr(match, "ELO_VERSION", "v2")
    _match(db, 2)
    with get_connection() as conn:
        ids = {r["match_id"]: r["id"] for r in conn.execute("SELECT id, match_id FROM predictions")}
        def ok(mid, code, prediction):
            evidence = json.dumps({"version": 1, "elo_code": code, "match_prediction_id": prediction})
            return featured._priced_under_v2(conn, mid, evidence)
        assert ok(2, "v2", ids[2]) and ok(2, "v2", None)
        assert not ok(1, "v2", ids[1])          # 換版後定價，但仲用緊舊預測
        assert not ok(2, "v1", ids[2])          # 換版前定價
        assert not ok(2, "v2", ids[1]) and not featured._priced_under_v2(conn, 2, '{"version": 1, "elo_code": "v2"}')
    assert featured.max20_state_key(600) == "pre_max20:600"
    db.setattr(featured, "RULE", featured.ELO2_RULE)
    assert featured.max20_state_key(600) != "pre_max20:600"


def test_match_priced_on_the_old_rating_last_is_excluded(db):
    _match(db, 1)
    db.setattr(match, "ELO_VERSION", "v1")
    db.setattr(predictions, "utc_now", lambda: "2026-12-25T02:00:00+00:00")
    predictions.store_prediction(1, "test", price_match_snapshot(_snapshot()), feature_snapshot=_snapshot())
    assert _compare()["n"] == 0


def test_freeze_waits_for_enough_days_instead_of_getting_stuck(db):
    db.setattr(elo_forward, "MIN_DAYS", 2)
    for mid in (1, 2, 3):
        _match(db, mid)
    _match(db, 4, day="2026-12-26", at="2026-12-26T01:00:00+00:00", start="2026-12-26T10:00:00+00:00",
           result_at="2026-12-26T13:00:00+00:00")
    out = _compare(limit=2)
    assert (out["n"], out["days"]) == (4, 2)
    assert elo_forward.verdict(out) == "維持"
    assert elo_forward.verdict({"days": 1}) is None


def test_milestone_only_sends_once_and_is_silent_on_v1(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.store import db as store_db
    monkeypatch.setattr(match, "ELO_V2_SINCE", "2026-12-24")
    monkeypatch.setattr(store_db, "get_connection", lambda: nullcontext(None))
    monkeypatch.setattr(elo_forward, "comparison", lambda conn, since, limit=None: {
        "n": min(700, limit), "days": 20, "market_n": 0, "rollback": {"delta": .01, "ci": [.001, .02]},
        "market": {"delta": None, "ci": None}})
    sent, ok = [], [False, True]
    monkeypatch.setattr(telegram, "notify", lambda message, audience: sent.append(message) or ok.pop(0))
    monkeypatch.setattr(match, "ELO_VERSION", "v1")
    assert telegram.forward_milestone(tmp_path) is None and not sent
    monkeypatch.setattr(match, "ELO_VERSION", "v2")
    assert telegram.forward_milestone(tmp_path) is None          # 發送失敗
    assert telegram.forward_milestone(tmp_path) == "建議退回"     # 重試同一個判決
    assert telegram.forward_milestone(tmp_path) is None
    assert len(sent) == 2 and sent[0] == sent[1]


@pytest.mark.parametrize("step", ["replace_post_match", "record"])
def test_failed_v2_rebuild_leaves_no_stale_ratings(db, step):
    from tennis_wc.model import elo_builder, elo_history
    with get_connection() as conn:
        elo_history.ensure_schema(conn)
        elo_history.replace_post_match(conn, [(1, "2026-01-01", "", 1700.0, 1)])
    def boom(*_a, **_k):
        raise RuntimeError("x")
    db.setattr(elo_history, step, boom)
    with pytest.raises(RuntimeError):
        elo_builder.build_sackmann_elo()
    with get_connection() as conn:
        assert elo_history.start_of_day_rating(conn, 1, "2026-01-05") is None


def test_new_rating_restarts_the_featured_sequence_and_keeps_the_max20_filter(monkeypatch):
    from tennis_wc.select import featured
    empty, new = featured.performance([]), {**featured.performance([]), "settled": 3, "roi": .1}
    old_card = featured.telegram_message("2026-12-25", [], kind="main", perf=empty)
    assert match.ELO_V2_LABEL not in old_card
    monkeypatch.setattr(featured, "RULE", featured.ELO2_RULE)
    card = featured.telegram_message("2026-12-25", [], kind="main", perf=empty, elo2_perf=new)
    assert featured.max20_active() and match.ELO_V2_LABEL in card and "由零計）：3 注" in card


def test_pending_retention_clears_without_sending(tmp_path, monkeypatch):
    from tennis_wc.publish import telegram
    state = {'elo_v2:600': {'verdict': '維持', 'message': 'm', 'notification_pending': True}}
    path = tmp_path / telegram.FORWARD_STATE
    calls = []
    monkeypatch.setattr(telegram, 'notify', lambda *args, **kw: calls.append(args) or True)
    telegram._send_frozen(path, state, 'elo_v2:600', sent_only=True)
    assert not calls and not telegram.load_forward_state(tmp_path)['elo_v2:600']['notification_pending']
