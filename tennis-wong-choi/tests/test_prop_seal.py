"""Full-slate prop seal: witnessed prediction ids, pre-start eligibility, first-seen extraction."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import configure_test_db

DATE = "2026-12-10"
NOW = "2026-12-10T08:00:00Z"
START = "2026-12-10T10:00:00Z"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    init_db()
    c = get_connection()
    c.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) "
              "VALUES (1,'Ann','WTA','t','now','now'),(2,'Bea','WTA','t','now','now')")
    c.execute("INSERT INTO matches (id,provider_match_id,market_event_id,tour,match_date,tournament_id,player_a_id,"
              "player_b_id,round,source_provider,created_at,updated_at,start_time_utc) "
              "VALUES (1,'m','sb-1','WTA',?,1,1,2,'R1','t','now','now',?)", (DATE, START))
    c.commit()
    yield c
    c.close()


def observe(conn, observed_at, start=START, oid=None):
    conn.execute("INSERT INTO fixture_observations (match_id, source_provider, provider_match_id, observation_kind, "
                 "fixture_json, observed_at) VALUES (1, 't', 'm', 'seen', ?, ?)",
                 (json.dumps({"start_time_utc": start}), observed_at))
    conn.commit()


def predict(conn, p=0.6, created="2026-12-10T07:00:00Z"):
    cur = conn.execute(
        "INSERT INTO predictions (match_id, feature_set_version, selection_player_id, model_probability, "
        "decision, stake_units, confidence, risk, pricing_json, created_at) "
        "VALUES (1,'fs1',1,?,'x',0,1,'low','{}',?)", (p, created))
    conn.commit()
    return cur.lastrowid


def row(**over):
    base = dict(match_id=1, match_date=DATE, match_label="Ann vs Bea",
                market_key="first_set_winner_1", line=0.5, selection="Ann", side="over",
                prop_scope="player_first_set", subject_player_id=1, decimal_odds=2.2,
                model_prob=0.47, model_prob_raw=0.55, temper_strength=0.9, market_prob_fair=0.45,
                blended_prob=0.47, edge=0.1, ev=0.21, predicted_mean=0.55, stake_units=1.0,
                is_value=True, feed_market_key="winner_related", feed_market_name="Set 1 Winner",
                feed_selection_name="Ann", feed_line=None,
                pricing_evidence_json=json.dumps({"version": 1, "priced_at": NOW,
                                                  "fixture": {"market_event_id": "sb-1"},
                                                  "quote": {"id": 77}}))
    base.update(over)
    return base


def seal(conn, rows, ids, root, run_id="r1", now=NOW):
    from tennis_wc.select.prop_seal import seal_priced_rows
    return seal_priced_rows(conn, DATE, rows, ids, now, run_id, root=root)


def test_same_second_prediction_does_not_shift_the_witnessed_id(conn, tmp_path):
    from tennis_wc.pricing.props import _match_probabilities_witnessed, match_probabilities

    used = predict(conn, 0.6)
    probs, ids = _match_probabilities_witnessed(conn, DATE)
    predict(conn, 0.9)  # arrives right after pricing
    assert ids == {1: used} and probs == {1: pytest.approx(0.6)}
    assert match_probabilities(conn, DATE) == {1: pytest.approx(0.9)}  # public view unchanged
    observe(conn, "2026-12-10T07:30:00Z")
    path = seal(conn, [row()], ids, tmp_path)
    sealed = json.loads((path / "prop_seal.json").read_text())
    assert sealed["rows"][0]["match_prediction_id"] == used
    assert sealed["rows"][0]["quote_id"] == 77 and sealed["rows"][0]["sportsbet_event_id"] == "sb-1"


def test_b_side_subject_direction_and_line_sign(conn, tmp_path):
    observe(conn, "2026-12-10T07:30:00Z")
    rows = [row(market_key="player_total_games_2_9.5", prop_scope="player_games", subject_player_id=2,
                line=9.5, side="under", selection="Under 9.5"),
            row(market_key="player_game_handicap_2.5", prop_scope="player_game_margin", subject_player_id=1,
                line=-2.5, side="over", selection="Ann (+2.5)")]
    data = json.loads((seal(conn, rows, {}, tmp_path) / "prop_seal.json").read_text())
    first, second = data["rows"]
    assert (first["player_position"], first["player_name"], first["side"], first["line"]) == ("B", "Bea", "under", 9.5)
    assert (second["player_position"], second["side"], second["line"]) == ("A", "over", -2.5)
    assert first["match_prediction_id"] is None  # never guessed


def test_non_priced_families_are_not_sealed(conn, tmp_path):
    observe(conn, "2026-12-10T07:30:00Z")
    assert seal(conn, [row(market_key="player_aces_1_5.5")], {}, tmp_path) is None
    data = json.loads((seal(conn, [row(), row(market_key="player_exact_set_score_1_2-0")], {}, tmp_path,
                            run_id="r2") / "prop_seal.json").read_text())
    assert [r["market_key"] for r in data["rows"]] == ["first_set_winner_1"]


def test_start_moved_to_before_the_seal_is_not_eligible(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:30:00Z", start="2026-12-10T07:45:00Z")  # start before sealing at 08:00
    seal(conn, [row()], {}, tmp_path)
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_fixture_conflict_is_not_eligible(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:30:00.100Z", start="2026-12-10T10:00:00Z")
    observe(conn, "2026-12-10T07:30:00.100Z", start="2026-12-10T11:00:00Z")
    seal(conn, [row()], {}, tmp_path)
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_rerun_keeps_first_and_adds_new_keys(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")
    seal(conn, [row(decimal_odds=2.2)], {}, tmp_path, run_id="a", now="2026-12-10T08:00:00Z")
    seal(conn, [row(decimal_odds=1.9), row(market_key="first_set_winner_2", subject_player_id=2)], {},
         tmp_path, run_id="b", now="2026-12-10T09:00:00Z")
    got = first_sealed_rows(tmp_path, DATE, DATE)
    assert len(got) == 2
    old = next(r for r in got if r["market_key"] == "first_set_winner_1")
    assert old["decimal_odds"] == 2.2 and old["run_id"] == "a"
    assert next(r for r in got if r["market_key"] == "first_set_winner_2")["run_id"] == "b"


def test_tampered_manifest_hash_is_skipped(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")
    path = seal(conn, [row()], {}, tmp_path)
    assert len(first_sealed_rows(tmp_path, DATE, DATE)) == 1
    target = path / "prop_seal.json"
    target.chmod(0o644)
    target.write_text(target.read_text().replace("2.2", "9.9"))
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_seal_failure_does_not_block_record_rows(conn, monkeypatch, caplog):
    from tennis_wc import run
    from tennis_wc.pricing import props
    from tennis_wc.select import prop_seal
    from tennis_wc.store import db

    monkeypatch.setattr(props, "price_date_witnessed", lambda *a: ([row(), row(selection="Ann 2")], {1: 1}))
    monkeypatch.setattr(prop_seal, "seal_priced_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr("tennis_wc.settle.props.settle_props", lambda c: None)
    monkeypatch.setattr(db, "get_connection", lambda: conn)
    monkeypatch.setattr(run, "get_connection", lambda: conn)
    written = run.price_props(DATE)
    assert written == 2
    assert conn.execute("SELECT COUNT(*) FROM prop_tracker").fetchone()[0] == 2
    assert "prop seal skipped" in caplog.text


def test_witnessed_rows_equal_price_date(conn, monkeypatch):
    from tennis_wc.pricing import props

    predict(conn, 0.6)
    fake = [row(), row(selection="Ann 2", side="under")]

    class _M:
        def __init__(self, conn, meta, quotes, now):
            pass

    monkeypatch.setattr(props.q, "rows_for_date", lambda c, d: [
        {"match_id": 1, "bookmaker": "sb", "source_provider": "s"}])
    monkeypatch.setattr(props, "_match_meta", lambda c, i, n=None: {
        "a_name": "Ann", "b_name": "Bea", "id": 1})
    monkeypatch.setattr(props, "_is_best_of_three", lambda meta: True)
    monkeypatch.setattr(props, "_Match", _M)
    monkeypatch.setattr(props, "conflicting_result_matches", lambda c: set())
    monkeypatch.setattr(props, "_price_match", lambda c, m, rows, d, p, w: [dict(r) for r in fake] + [{"p": p}])
    plain = props.price_date(conn, DATE, NOW)
    witnessed, ids = props.price_date_witnessed(conn, DATE, NOW)
    assert plain == witnessed and plain[-1] == {"p": pytest.approx(0.6)} and ids == {1: 1}
