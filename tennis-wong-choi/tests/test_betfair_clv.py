import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import tennis_wc.select.betfair_clv as C
import tennis_wc.select.sharp_forward as SF
import tennis_wc.sources.betfair_prices as BF

START = datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc)
PICK_AT = START - timedelta(hours=5)


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE matches (id INTEGER PRIMARY KEY, match_date TEXT, start_time_utc TEXT,
            player_a_id INTEGER, player_b_id INTEGER, fixture_status TEXT DEFAULT 'ACTIVE');
        CREATE TABLE match_results (match_id INTEGER, winner_player_id INTEGER, source_provider TEXT, score_json TEXT);
        CREATE TABLE predictions (id INTEGER PRIMARY KEY, match_id INTEGER, selection_player_id INTEGER,
            model_probability REAL, created_at TEXT);
        CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, subject_player_id INTEGER, side TEXT);
        CREATE TABLE featured_picks (id INTEGER PRIMARY KEY, prop_id INTEGER, match_id INTEGER, match_date TEXT,
            market_key TEXT, featured_at TEXT);
        INSERT INTO players VALUES (1, 'Tristan Schoolkate'), (2, 'Carl Emil Overbeck');
        INSERT INTO matches VALUES (10, '2026-11-17', '2026-11-17T02:00:00Z', 1, 2, 'ACTIVE');
        INSERT INTO prop_tracker VALUES (5, 1, 'over');
        INSERT INTO featured_picks VALUES (1, 5, 10, '2026-11-17', 'player_win_a_set_1', '%s');
        INSERT INTO predictions VALUES (1, 10, 1, 0.70, '%s');
    """ % (BF.iso(PICK_AT), BF.iso(PICK_AT - timedelta(hours=1))))
    C.ensure_schema(c)
    return c


def mk_market(start="2026-11-17T02:00:00Z"):
    return {"marketId": "1.1", "marketStartTime": start.replace("Z", ".000Z"), "event": {"name": "x"},
            "competition": {"name": "c"},
            "runners": [{"selectionId": 100 + i, "runnerName": n, "sortPriority": i + 1}
                        for i, n in enumerate(("Tristan Schoolkate", "Carl Emil Overbeck"))]}


def snap(conn, at, a_back, a_lay, b_back, b_lay, inplay=False):
    lad = lambda p: [{"price": p}]
    bk = {"marketId": "1.1", "status": "OPEN", "inplay": inplay, "isMarketDataDelayed": True,
          "runners": [{"selectionId": 100, "ex": {"availableToBack": lad(a_back), "availableToLay": lad(a_lay)}},
                      {"selectionId": 101, "ex": {"availableToBack": lad(b_back), "availableToLay": lad(b_lay)}}]}
    BF.snapshot(conn, at, lambda m, p: [mk_market()] if m == "listMarketCatalogue" else [bk])


def test_clv_math_orients_to_the_subject():
    d = C.clv_math(0.60, 0.66, 0.70, "a")
    assert d["move_subject"] == pytest.approx(0.06) and d["model_minus_close_subject"] == pytest.approx(0.04)
    d = C.clv_math(0.60, 0.66, 0.70, "b")
    assert d["bf_pick_p_subject"] == pytest.approx(0.40) and d["move_subject"] == pytest.approx(-0.06)
    assert C.clv_math(0.6, 0.6, 0.7, None)["move_subject"] is None


def test_pick_price_is_nearest_before_and_close_never_after_start(conn):
    snap(conn, PICK_AT - timedelta(minutes=10), 2.0, 2.02, 1.98, 2.0)     # before the pick
    snap(conn, PICK_AT + timedelta(minutes=10), 1.5, 1.52, 3.0, 3.05)     # after the pick: must not be used
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)        # closing
    snap(conn, START + timedelta(minutes=5), 1.05, 1.06, 12.0, 13.0)      # after start: must never be used
    pick = C.pick_price(conn, "1.1", PICK_AT, START)
    assert pick["a_back"] == 2.0
    close = C.close_price(conn, "1.1", START, START)
    assert close["a_back"] == 1.4
    # a pick time after the start is clamped to before the start
    assert C.pick_price(conn, "1.1", START + timedelta(hours=1), START)["a_back"] == 1.4


def test_stale_close_is_rejected(conn):
    snap(conn, START - timedelta(hours=3), 1.4, 1.42, 3.3, 3.35)
    assert C.close_price(conn, "1.1", START, START) is None


def test_record_stores_clv_row_is_idempotent_and_fills_winner(conn):
    snap(conn, PICK_AT - timedelta(minutes=10), 2.0, 2.02, 1.98, 2.0)
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    snap(conn, START + timedelta(minutes=5), 1.05, 1.06, 12.0, 13.0)
    assert C.record(conn, START - timedelta(minutes=1))["new"] == 0       # not started yet
    out = C.record(conn, START + timedelta(hours=3))
    assert out["new"] == 1 and out["winners"] == 0
    row = dict(conn.execute("SELECT * FROM betfair_clv").fetchone())
    assert row["subject_side"] == "a" and row["model_p_a"] == pytest.approx(0.70)
    p_close = (1 / 1.41) / (1 / 1.41 + 1 / 3.325)
    assert row["bf_close_p_a"] == pytest.approx(p_close)
    assert row["move_subject"] == pytest.approx(p_close - row["bf_pick_p_subject"])
    conn.execute("INSERT INTO match_results VALUES (10, 1, 'espn', '{}')")
    out = C.record(conn, START + timedelta(hours=4))
    assert out["new"] == 0 and out["winners"] == 1
    s = C.summary(conn)
    assert s["n"] == 1 and s["n_scored"] == 1 and s["pct_positive"] == 1.0
    assert s["logloss_betfair_close"] == pytest.approx(-__import__("math").log(p_close))
    assert "W47" in "".join(s["by_week"]) and "精選 vs Betfair" in C.format_summary(s)


def test_prediction_after_pick_time_is_not_used(conn):
    conn.execute("DELETE FROM predictions")
    conn.execute("INSERT INTO predictions VALUES (2, 10, 1, 0.9, ?)", (BF.iso(PICK_AT + timedelta(hours=1)),))
    assert C.model_p_a(conn, 10, 1, BF.iso(PICK_AT)) is None


def test_earlier_market_start_caps_pick_and_close(conn):
    snap(conn, START - timedelta(minutes=25), 2.0, 2.02, 1.98, 2.0)
    snap(conn, START - timedelta(minutes=6), 1.4, 1.42, 3.3, 3.35)
    conn.execute("UPDATE betfair_markets SET market_start_utc = ?", (BF.iso(START - timedelta(minutes=20)),))
    conn.execute("UPDATE featured_picks SET featured_at = ?", (BF.iso(START - timedelta(minutes=1)),))
    C.record(conn, START + timedelta(hours=1))
    row = conn.execute("SELECT * FROM betfair_clv").fetchone()
    assert row["pick_snapshot_id"] == row["close_snapshot_id"]
    assert row["bf_pick_p_a"] == row["bf_close_p_a"]


def test_later_last_seen_does_not_prove_pre_cutoff_freshness(conn):
    snap(conn, PICK_AT - timedelta(hours=2), 2.0, 2.02, 1.98, 2.0)
    snap(conn, PICK_AT + timedelta(minutes=1), 2.0, 2.02, 1.98, 2.0)
    assert C.pick_price(conn, "1.1", PICK_AT, START) is None
    assert C.close_price(conn, "1.1", PICK_AT, PICK_AT) is None


def test_snapshot_timestamp_is_after_book_rpc(conn):
    after = START + timedelta(seconds=2)
    bk = {"marketId": "1.1", "status": "OPEN", "inplay": False, "runners": [
        {"selectionId": i, "ex": {"availableToBack": [{"price": 2}], "availableToLay": [{"price": 2.02}]}}
        for i in (100, 101)]}
    BF.snapshot(conn, START - timedelta(seconds=1),
                lambda m, p: [mk_market()] if m == "listMarketCatalogue" else [bk], clock=lambda: after)
    assert conn.execute("SELECT fetched_at FROM betfair_price_snapshots").fetchone()[0] == BF.iso(after)
    assert C.close_price(conn, "1.1", START, START) is None


@pytest.mark.parametrize("family", ["player_game_handicap", "player_first_set_game_handicap", "player_set_handicap"])
@pytest.mark.parametrize("choice,expected", [("over", "a"), ("under", "b")])
def test_handicap_direction_follows_actual_selection(conn, family, choice, expected):
    conn.execute("UPDATE featured_picks SET market_key = ?", (family + "_1.5",))
    conn.execute("UPDATE prop_tracker SET side = ?", (choice,))
    snap(conn, PICK_AT - timedelta(minutes=5), 2.0, 2.02, 1.98, 2.0)
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    C.record(conn, START + timedelta(hours=1))
    row = conn.execute("SELECT * FROM betfair_clv").fetchone()
    assert row["subject_side"] == expected
    assert (row["move_subject"] > 0) == (expected == "a")
    difference = row["model_p_a"] - row["bf_close_p_a"]
    assert row["model_minus_close_subject"] == pytest.approx(difference if expected == "a" else -difference)


@pytest.mark.parametrize("choice", ["over", "under"])
def test_total_games_has_no_direction_but_retains_match_probabilities(conn, choice):
    conn.execute("UPDATE featured_picks SET market_key = 'player_total_games_1_10.5'")
    conn.execute("UPDATE prop_tracker SET side = ?", (choice,))
    snap(conn, PICK_AT - timedelta(minutes=5), 2.0, 2.02, 1.98, 2.0)
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    conn.execute("INSERT INTO match_results VALUES (10, 1, 'espn', '{}')")
    C.record(conn, START + timedelta(hours=1))
    row = conn.execute("SELECT * FROM betfair_clv").fetchone()
    for field in ("subject_side", "bf_pick_p_subject", "bf_close_p_subject", "move_subject", "model_minus_close_subject"):
        assert row[field] is None
    assert row["model_p_a"] is not None and row["bf_close_p_a"] is not None
    assert C.summary(conn)["n_scored"] == 1


def test_summary_excludes_retirement_and_reports_delayed_close(conn):
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    C.record(conn, START + timedelta(hours=1))
    conn.execute("INSERT INTO match_results VALUES (10, 1, 'espn', ?)", ('{"retired": true}',))
    C.record(conn, START + timedelta(hours=2))
    s = C.summary(conn)
    assert s["n_incomplete"] == 1 and s["n_scored"] == 0
    assert s["n_close_delayed"] == s["n_close_delay_known"] == 1


def test_raw_and_pricing_probabilities_are_distinct(conn):
    conn.execute('ALTER TABLE predictions ADD COLUMN pricing_json TEXT')
    conn.execute('UPDATE predictions SET pricing_json = ?', ('{"pricing":{"model":{"player_a_probability":0.8}}}',))
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    C.record(conn, START + timedelta(hours=1))
    s = C.summary(conn)
    assert s['n_raw_model'] == 1
    assert s['mean_raw_model_minus_close'] - s['mean_model_minus_close'] == pytest.approx(0.1)


def test_summary_excludes_level_set_score_without_retired_flag(conn):
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    C.record(conn, START + timedelta(hours=1))
    conn.execute("INSERT INTO match_results VALUES (10, 1, 'espn', ?)", ('{"player_a_sets": 1, "player_b_sets": 1}',))
    C.record(conn, START + timedelta(hours=2))
    s = C.summary(conn)
    assert s["n_incomplete"] == 1 and s["n_scored"] == 0


def test_summary_rechecks_winner_after_conflict_and_correction(conn):
    import math
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    conn.execute("INSERT INTO match_results VALUES (10, 1, 'espn', '{}')")
    C.record(conn, START + timedelta(hours=1))
    assert C.summary(conn)['logloss_model'] == pytest.approx(-math.log(0.7))
    conn.execute("INSERT INTO match_results VALUES (10, 2, 'other', '{}')")
    assert C.summary(conn)['n_scored'] == 0
    conn.execute("UPDATE match_results SET winner_player_id=2 WHERE source_provider='espn'")
    assert C.summary(conn)['logloss_model'] == pytest.approx(-math.log(0.3))
    assert C.summary(conn)['n_scored'] == 1


def test_summary_excludes_previously_recorded_winner_after_dispute(conn):
    snap(conn, START - timedelta(minutes=5), 1.4, 1.42, 3.3, 3.35)
    conn.execute("INSERT INTO match_results VALUES (10, 1, 'tml', '{}')")
    C.record(conn, START + timedelta(hours=1))
    assert C.summary(conn)['n_scored'] == 1
    conn.execute("UPDATE match_results SET score_json=?", ('{"source_conflict": true}',))
    assert C.summary(conn)['n_scored'] == 0
    assert C.summary(conn)['n_result_unknown'] == 1
