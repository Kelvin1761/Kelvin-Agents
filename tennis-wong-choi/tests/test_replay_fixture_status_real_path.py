"""重播賽事狀態：用正式寫入路徑（upsert_fixture／quarantine_fixture）產生快照。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from conftest import configure_test_db
from tennis_wc.select import featured
from tennis_wc.sources.fixture_versions import fixture_status_at, quarantine_fixture, upsert_fixture
from tennis_wc.store.db import get_connection
from tennis_wc.store.migrations import init_db

DAY = "2026-12-02"
T_CREATE = "2026-12-02T00:00:00Z"
ROUND = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)           # 輪次時刻
BEFORE, AFTER = "2026-12-02T01:30:00Z", "2026-12-02T02:30:00Z"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    init_db()
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    with get_connection() as c:
        yield c


def _fixture():
    return dict(provider_match_id="900", market_event_id="900", tour="ATP", match_date=DAY, tournament_id="1",
                player_a_id=11, player_b_id=12, round="R1", source_provider="sportsbet",
                start_time_utc=f"{DAY}T05:00:00Z")


def _match(conn):
    for pid, name in ((11, "A One"), (12, "B Two")):
        conn.execute("INSERT OR IGNORE INTO players (id, name) VALUES (?, ?)", (pid, name))
    mid = upsert_fixture(conn, _fixture(), T_CREATE)
    upsert_fixture(conn, _fixture(), "2026-12-02T00:30:00Z")        # 正常更新（REFRESH）
    ev = json.dumps({"version": 1, "source_quality": 0.9, "profiles": {"serve_return": {
        "11": {"matches": 20, "serve": {"hold_rate": 0.75}, "returning": {}},
        "12": {"matches": 20, "serve": {"hold_rate": 0.75}, "returning": {}}}}})
    conn.execute("""INSERT INTO prop_tracker (id, line, stake_units, updated_at, prop_key, match_id, match_date, market_key, selection, match_label,
        feed_market_name, feed_selection_name, decimal_odds, edge, ev, model_prob_raw, blended_prob,
        pricing_evidence_json, priced_at, recorded_at, is_value, result_status)
        VALUES (1,0,1,'2026-12-02T01:00:00Z','k1',?,?,'first_set_winner','A','A v B','','',1.9,0.08,0.1,0.6,0.6,?,?,?,1,'PENDING')""",
                 (mid, DAY, ev, f"{DAY}T01:00:00Z", f"{DAY}T01:00:00Z"))
    return mid


def _replay(conn):
    return featured.candidates(conn, DAY, ROUND, pending_only=False)


def test_never_changed_fixture_is_replayed_not_unavailable(conn):
    mid = _match(conn)
    assert conn.execute("SELECT COUNT(*) FROM fixture_observations WHERE observation_kind IN ('CREATED','REFRESH')").fetchone()[0] == 2
    assert fixture_status_at(conn, mid, ROUND, "ACTIVE") == "ACTIVE"
    assert [c.prop_id for c in _replay(conn)] == [1]


def test_disputed_before_round_is_dropped_in_replay(conn):
    mid = _match(conn)
    quarantine_fixture(conn, mid, {"x": 1}, BEFORE)                  # 輪次前隔離，封存舊 ACTIVE
    assert fixture_status_at(conn, mid, ROUND, "DISPUTED") == "DISPUTED"
    assert _replay(conn) == []
    assert featured.candidates(conn, DAY, ROUND) == []              # live 一致


def test_disputed_after_round_is_still_picked_in_replay(conn):
    mid = _match(conn)
    quarantine_fixture(conn, mid, {"x": 1}, AFTER)                   # 輪次後先隔離
    assert fixture_status_at(conn, mid, ROUND, "DISPUTED") == "ACTIVE"
    assert [c.prop_id for c in _replay(conn)] == [1]


def test_transition_row_without_stored_status_is_undeterminable(conn):
    mid = _match(conn)
    quarantine_fixture(conn, mid, {"x": 1}, AFTER)
    conn.execute("UPDATE fixture_observations SET fixture_json='{}' WHERE observation_kind='EVENT_PAIR_CONFLICT'")
    assert fixture_status_at(conn, mid, ROUND, "DISPUTED") is None
    with pytest.raises(featured.ReplayUnavailable, match="賽事狀態"):
        _replay(conn)


def test_same_second_transition_is_undeterminable(conn):
    mid = _match(conn)
    quarantine_fixture(conn, mid, {"x": 1}, "2026-12-02T02:00:00Z")      # 同輪次同一秒
    assert fixture_status_at(conn, mid, ROUND, "DISPUTED") is None
    with pytest.raises(featured.ReplayUnavailable, match="賽事狀態"):
        _replay(conn)


def test_refresh_without_start_time_keeps_previous_start_in_replay(conn):
    mid = _match(conn)
    no_start = {k: v for k, v in _fixture().items() if k != "start_time_utc"}
    upsert_fixture(conn, no_start, "2026-12-02T01:00:00Z")               # 正式寫入：保留原開賽時間
    assert conn.execute("SELECT start_time_utc FROM matches WHERE id=?", (mid,)).fetchone()[0] == f"{DAY}T05:00:00Z"
    assert json.loads(conn.execute("SELECT fixture_json FROM fixture_observations WHERE id=(SELECT MAX(id) FROM fixture_observations)").fetchone()[0]).get("start_time_utc") is None
    assert [c.prop_id for c in _replay(conn)] == [1]
    assert [c.prop_id for c in featured.candidates(conn, DAY, ROUND)] == [1]


def test_same_second_start_time_change_is_undeterminable(conn):
    mid = _match(conn)
    later = {**_fixture(), "start_time_utc": f"{DAY}T09:00:00Z"}
    upsert_fixture(conn, later, "2026-12-02T02:00:00Z")                  # 同輪次同一秒延期
    with pytest.raises(featured.ReplayUnavailable, match="開賽時間"):
        _replay(conn)


def test_same_second_refresh_with_same_start_is_fine(conn):
    mid = _match(conn)
    upsert_fixture(conn, _fixture(), "2026-12-02T02:00:00Z")             # 同秒但開賽時間冇變
    assert [c.prop_id for c in _replay(conn)] == [1]
