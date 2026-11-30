"""EXP-20261201-04: first-pricing capture and the blind, lock-once shrink-to-market verdict."""
from __future__ import annotations

import json
import random
from datetime import date as date_cls, timedelta
import sqlite3
from contextlib import contextmanager

import pytest

from conftest import configure_test_db
from tennis_wc.select import shrink_forward as SF
from tennis_wc.store import shrink_obs

START = "2026-12-05T10:00:00Z"
TODAY = "2027-01-20"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    init_db()
    c = get_connection()
    c.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) "
              "VALUES (1,'Ann','WTA','t','now','now'),(2,'Bea','WTA','t','now','now')")
    c.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,"
              "player_b_id,round,source_provider,created_at,updated_at,start_time_utc) "
              "VALUES (1,'m','WTA','2026-12-05',1,1,2,'R1','t','now','now',?)", (START,))
    c.commit()
    yield c
    c.close()


def _row(**over):
    row = dict(match_id=1, match_date="2026-12-05", match_label="Ann vs Bea",
               market_key="first_set_winner_1", line=0.5, selection="Ann", side="over",
               prop_scope="player_first_set", subject_player_id=1, decimal_odds=2.2,
               model_prob=0.47, model_prob_raw=0.55, temper_strength=0.9, market_prob_fair=0.45,
               blended_prob=0.47, edge=0.1, ev=0.21, predicted_mean=0.55, stake_units=1.0,
               is_value=True, feed_market_key="winner_related", feed_market_name="Set 1 Winner",
               feed_selection_name="Ann", feed_line=None, scorecard_row=True,
               pricing_evidence_json=json.dumps({"version": 1}))
    row.update(over)
    return row


def test_first_pricing_is_frozen_and_later_repricing_never_overwrites(conn):
    from tennis_wc.store.ledger import record_rows

    record_rows(conn, [_row()], "2026-12-05T08:00:00Z")
    record_rows(conn, [_row(model_prob_raw=0.70, market_prob_fair=0.60, decimal_odds=1.7)], "2026-12-05T09:00:00Z")
    obs = conn.execute("SELECT * FROM shrink_forward_obs").fetchall()
    assert len(obs) == 1
    assert (obs[0]["model_prob_raw"], obs[0]["market_prob_fair"], obs[0]["decimal_odds"]) == (0.55, 0.45, 2.2)
    assert obs[0]["priced_at"] == "2026-12-05T08:00:00Z"
    # the tracker row itself moved on, which is exactly why the capture exists
    assert conn.execute("SELECT model_prob_raw FROM prop_tracker").fetchone()[0] == 0.70


def test_post_start_first_pricing_is_not_captured(conn):
    from tennis_wc.store.ledger import record_rows

    record_rows(conn, [_row()], "2026-12-05T11:00:00Z")  # after start
    assert conn.execute("SELECT COUNT(*) FROM shrink_forward_obs").fetchone()[0] == 0
    record_rows(conn, [_row()], "2026-12-05T12:00:00Z")
    assert conn.execute("SELECT COUNT(*) FROM shrink_forward_obs").fetchone()[0] == 0


def test_second_side_rows_are_not_scorecard(conn):
    from tennis_wc.store.ledger import record_rows

    record_rows(conn, [_row(), _row(selection="Bea", market_key="first_set_winner_2", scorecard_row=False)],
                "2026-12-05T08:00:00Z")
    got = {r["selection"]: r["scorecard"] for r in conn.execute("SELECT selection, scorecard FROM shrink_forward_obs")}
    assert got == {"Ann": 1, "Bea": 0}


def test_unrevised_existing_row_is_captured_but_revised_one_is_not(conn):
    from tennis_wc.store.ledger import record_rows

    # Row written before capture existed: simulate by deleting the obs.
    record_rows(conn, [_row()], "2026-12-05T08:00:00Z")
    conn.execute("DELETE FROM shrink_forward_obs")
    assert shrink_obs.backfill_unrevised(conn, "2026-12-01", "2026-12-06T00:00:00Z") == 1
    assert conn.execute("SELECT source, model_prob_raw FROM shrink_forward_obs").fetchone()[:] == ("unrevised", 0.55)
    # A row that was re-priced before capture shipped has lost its first quote: never captured.
    conn.execute("DELETE FROM shrink_forward_obs")
    conn.execute("UPDATE prop_tracker SET updated_at='2026-12-05T09:00:00Z'")
    assert shrink_obs.backfill_unrevised(conn, "2026-12-01", "x") == 0
    record_rows(conn, [_row(model_prob_raw=0.7)], "2026-12-05T09:30:00Z")  # revised before capture: first quote is gone
    assert conn.execute("SELECT COUNT(*) FROM shrink_forward_obs").fetchone()[0] == 0


def _seed(conn, days, *, raw_gap, fair_gap, per_day=6, seed=1, first="2026-12-01"):
    """Synthetic frozen obs: truth p; market = p+fair_gap noise-free offset, model = p+raw_gap noise."""
    shrink_obs.ensure_schema(conn)
    rng = random.Random(seed)
    first_day = date_cls.fromisoformat(first)
    for d in range(days):
        date = (first_day + timedelta(days=d)).isoformat()
        for i in range(per_day):
            p = rng.uniform(0.2, 0.8)
            y = rng.random() < p
            raw = min(0.99, max(0.01, p + rng.gauss(0, raw_gap)))
            fair = min(0.99, max(0.01, p + rng.gauss(0, fair_gap)))
            key = f"{date}|{i}|s"
            conn.execute(
                "INSERT INTO prop_tracker (prop_key, match_id, match_date, match_label, market_key, line, selection, "
                "side, prop_scope, decimal_odds, model_prob, model_prob_raw, market_prob_fair, result_status, "
                "stake_units, is_value, recorded_at, updated_at) VALUES (?,1,?,'x',?,0.5,'s','over','sc',2,?,?,?,?,0,0,'t','t')",
                (key, date, f"mk{i}", raw, raw, fair, "WON" if y else "LOST"))
            conn.execute(
                "INSERT INTO shrink_forward_obs (prop_key, match_id, match_date, market_key, selection, priced_at, "
                "decimal_odds, model_prob_raw, market_prob_fair, scorecard, captured_at) "
                "VALUES (?,1,?,?,?,'t',2,?,?,1,'t')", (key, date, f"mk{i}", "s", raw, fair))
    conn.commit()


def test_supported_when_mixing_beats_both(conn):
    # noisy model, less noisy market: 0.9*fair+0.1*raw is below the model's error and slightly below the market's
    _seed(conn, 40, raw_gap=0.25, fair_gap=0.12, per_day=200, seed=3)
    got = SF.judge_if_due(conn, TODAY)
    d = got["detail"]
    assert got["verdict"] == "SUPPORTED", d
    assert d["d_model"]["ci"][1] < 0 and d["d_market"]["ci"][1] < 0


def test_rejected_when_candidate_is_worse_than_current_model(conn):
    # model is exact, market is noisy: shrinking to the market hurts
    _seed(conn, 40, raw_gap=0.0, fair_gap=0.25, per_day=60, seed=5)
    got = SF.judge_if_due(conn, TODAY)
    assert got["verdict"] == "REJECTED"
    assert got["detail"]["d_model"]["ci"][0] > 0


def test_undecided_when_no_clear_difference(conn):
    _seed(conn, 40, raw_gap=0.15, fair_gap=0.15, per_day=3, seed=9)  # tiny sample: CI straddles zero
    got = SF.judge_if_due(conn, TODAY)
    assert got["verdict"] == "UNDECIDED"


def test_blind_before_judgement_and_not_judged_with_39_days(conn):
    _seed(conn, 39, raw_gap=0.15, fair_gap=0.15, per_day=5)
    assert SF.judge_if_due(conn, "2027-01-10") is None
    st = SF.status(conn, "2027-01-10")
    assert st["state"] == "blind" and st["sample_days"] == 39 and st["obs_settled"] == 39 * 5
    assert set(st) == {"experiment", "start_date", "min_days", "latest_judge_date", "obs_frozen", "obs_settled",
                       "sample_days", "state"}, "no Brier or verdict leaks before judgement"


def test_judgement_locks_once_and_uses_only_first_40_days(conn):
    _seed(conn, 40, raw_gap=0.15, fair_gap=0.15, per_day=5, seed=2)
    first = SF.judge_if_due(conn, TODAY)
    assert first is not None and first["n_days"] == 40
    # more days arrive afterwards, even wildly different: nothing changes
    _seed(conn, 5, raw_gap=0.0, fair_gap=0.4, per_day=50, seed=4, first="2027-01-20")
    assert SF.judge_if_due(conn, TODAY) is None
    again = SF.locked_verdict(conn)
    assert again["verdict"] == first["verdict"] and again["judged_at"] == first["judged_at"]
    assert SF.status(conn, TODAY)["state"] == "judged"


def test_deadline_with_too_few_days_is_undecided(conn):
    _seed(conn, 10, raw_gap=0.15, fair_gap=0.15, per_day=5)
    assert SF.judge_if_due(conn, "2027-01-31") is None
    got = SF.judge_if_due(conn, "2027-02-01")
    assert got["verdict"] == "UNDECIDED" and got["reason"] == "insufficient_days_at_deadline"


def test_days_before_start_date_are_excluded(conn):
    _seed(conn, 3, raw_gap=0.1, fair_gap=0.1, per_day=4)
    conn.execute("UPDATE shrink_forward_obs SET match_date = '2026-11-30'")
    conn.execute("UPDATE prop_tracker SET match_date = '2026-11-30'")
    conn.commit()
    assert SF.status(conn, TODAY)["sample_days"] == 0 and SF.status(conn, TODAY)["obs_frozen"] == 0


def test_day_with_pending_props_is_not_a_sample_day_yet(conn):
    _seed(conn, 2, raw_gap=0.1, fair_gap=0.1, per_day=4)
    conn.execute("UPDATE prop_tracker SET result_status='PENDING' WHERE match_date='2026-12-02'")
    conn.commit()
    assert SF.status(conn, "2026-12-03")["sample_days"] == 1
    assert SF.status(conn, "2026-12-20")["sample_days"] == 1  # stale leftovers are dropped; day has no settled obs


def test_milestone_pushes_once_to_primary(conn, tmp_path, monkeypatch):
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db

    _seed(conn, 40, raw_gap=0.15, fair_gap=0.15, per_day=5, seed=2)

    @contextmanager
    def fake_conn():
        yield conn

    monkeypatch.setattr(db, "get_connection", fake_conn)
    sent = []
    monkeypatch.setattr(T, "notify", lambda msg, audience="primary": sent.append((msg, audience)) or True)
    v = T.shrink_forward_milestone(tmp_path, TODAY)
    assert v in {"SUPPORTED", "REJECTED", "UNDECIDED"}
    assert T.shrink_forward_milestone(tmp_path, TODAY) is None
    assert len(sent) == 1 and sent[0][1] == "primary" and "EXP-20261201-04" in sent[0][0]


def test_board_row_is_blind_and_registered(conn, tmp_path, monkeypatch):
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.featured as F
    import tennis_wc.select.featured_shadow as S
    import tennis_wc.select.sharp_forward as SH
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield conn

    _seed(conn, 5, raw_gap=0.15, fair_gap=0.15, per_day=5)
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(F, "picks_with_results", lambda c, **kw: [])
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm: [])
    monkeypatch.setattr(SH, "picks_with_results", lambda c: [])
    T.publish_forward_board(tmp_path)
    tests = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
    row = next(t for t in tests if t["key"] == "shrink")
    assert row["experiment"] == "EXP-20261201-04" and row["minimum"] == 40 and row["status"] == "collecting"
    assert "verdict" not in row
