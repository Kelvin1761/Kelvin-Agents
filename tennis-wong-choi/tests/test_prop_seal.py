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
        "VALUES (1,'fs1',1,?,'x',0,1,'low',?,?)", (p, json.dumps({'pricing': {'model': {}}}), created))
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


SEALED = datetime(2026, 12, 10, 8, 0, 5, tzinfo=timezone.utc)


def seal(conn, rows, ids, root, run_id="r1", now=NOW, sealed_at=SEALED, date=DATE, published=None):
    from tennis_wc.select.prop_seal import seal_priced_rows
    clock = (lambda: published) if published else (lambda: sealed_at.replace(second=sealed_at.second + 1))
    # Populate realistic, append-only synthetic quote evidence for the basic
    # timing tests; explicit custom evidence is left untouched.
    from copy import deepcopy
    rows = deepcopy(rows)
    for item in rows:
        evidence = json.loads(item.get("pricing_evidence_json") or "{}")
        if evidence.get("quote") != {"id": 77} or evidence.get("fixture") != {"market_event_id": "sb-1"}:
            continue
        quote = {"match_id": 1, "market_key": "winner_related", "market_name": "Set 1 Winner",
                 "selection_name": "Bea" if item.get("subject_player_id") == 2 else "Ann", "line": None, "odds": item["decimal_odds"],
                 "source_provider": "sportsbet", "bookmaker": "Sportsbet", "raw_response_id": 1,
                 "fetched_at": NOW, "created_at": NOW}
        cursor = conn.execute("INSERT INTO market_odds_snapshots (event_id, match_id, market_key, market_name, "
            "selection_name, line, odds, source_provider, bookmaker, raw_response_id, fetched_at, created_at) "
            "VALUES ('sb-1', :match_id, :market_key, :market_name, :selection_name, :line, :odds, "
            ":source_provider, :bookmaker, :raw_response_id, :fetched_at, :created_at)", quote)
        quote["id"] = cursor.lastrowid
        evidence["quote"] = quote
        evidence["replay_inputs"] = {"meta": {"id": 1, "player_a_id": 1, "player_b_id": 2,
                                                 "a_name": "Ann", "b_name": "Bea"}}
        evidence["fixture"] = {"id": 1, "player_a_id": 1, "player_b_id": 2,
                               "market_event_id": "sb-1", "match_date": date, "fixture_status": "ACTIVE"}
        item["pricing_evidence_json"] = json.dumps(evidence)
    conn.commit()
    return seal_priced_rows(conn, date, rows, ids, now, run_id, root=root, sealed_at=sealed_at,
                            published_clock=clock)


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
    assert sealed["rows"][0]["quote_id"] is not None and sealed["rows"][0]["sportsbet_event_id"] == "sb-1"


def test_seal_hash_covers_pricing_evidence_and_prediction_snapshot(conn, tmp_path):
    import hashlib

    prediction_id = predict(conn)
    snapshot = {"player_a": {"current_rank": {"value": 12}},
                "data_quality": {"score": 90, "warnings": ["missing surface"]}}
    conn.execute("UPDATE predictions SET pricing_json=? WHERE id=?",
                 (json.dumps({"feature_snapshot": snapshot}), prediction_id))
    conn.commit()
    observe(conn, "2026-12-10T07:30:00Z")
    evidence = {"version": 1, "priced_at": NOW, "quote": {"id": 77},
                "profiles": {"serve_return": {"1": {"matches": 25, "serve": {"hold_rate": 0.7}}}}}
    path = seal(conn, [row(pricing_evidence_json=json.dumps(evidence))], {1: prediction_id}, tmp_path)
    raw = (path / "prop_seal.json").read_bytes()
    payload = json.loads(raw)
    assert payload["schema_version"] == 2
    assert payload["pricing_inputs_complete"] is False
    assert payload["rows"][0]["pricing_evidence"] == {**evidence, "pricing_quotes": None, "two_sided_unverified": True}
    assert payload["rows"][0]["match_prediction"]["feature_snapshot"] == snapshot
    manifest = json.loads((path / "manifest.json").read_bytes())
    assert any(f["name"] == "prop_seal.json" and f["sha256"] == hashlib.sha256(raw).hexdigest()
               for f in manifest["files"])


def test_prediction_persists_the_actual_feature_snapshot(conn):
    from tennis_wc.store.predictions import store_prediction

    snapshot = {"player_a": {"current_rank": {"value": 12}},
                "data_quality": {"score": 90, "warnings": ["missing surface"]}}
    prediction_id = store_prediction(1, "fs1", {"selection_player_id": 1}, feature_snapshot=snapshot)
    stored = conn.execute("SELECT pricing_json FROM predictions WHERE id=?", (prediction_id,)).fetchone()
    assert json.loads(stored[0])["feature_snapshot"] == snapshot


def test_b_side_subject_direction_and_line_sign(conn, tmp_path):
    observe(conn, "2026-12-10T07:30:00Z")
    rows = [row(market_key="player_total_games_2_9.5", prop_scope="player_games", subject_player_id=2,
                line=9.5, side="under", selection="Under 9.5"),
            # real _spread_rows format: line = -a_h on BOTH rows; A row = over, B row = under
            row(market_key="player_game_handicap_2.5", prop_scope="player_game_margin", subject_player_id=1,
                line=2.5, side="over", selection="Ann (-2.5)"),
            row(market_key="player_game_handicap_2.5", prop_scope="player_game_margin", subject_player_id=1,
                line=2.5, side="under", selection="Bea (+2.5)"),
            row(market_key="player_game_handicap_3.5", prop_scope="player_game_margin", subject_player_id=1,
                line=-3.5, side="under", selection="Bea (-3.5)")]
    data = json.loads((seal(conn, rows, {}, tmp_path) / "prop_seal.json").read_text())
    first, a_fav, b_dog, b_fav = data["rows"]
    assert (first["player_position"], first["player_name"], first["side"], first["line"]) == ("B", "Bea", "under", 9.5)
    assert (a_fav["player_position"], a_fav["player_name"], a_fav["line"]) == ("A", "Ann", 2.5)
    assert (b_dog["player_position"], b_dog["player_name"], b_dog["subject_position"]) == ("B", "Bea", "A")
    assert (b_dog["side"], b_dog["line"]) == ("under", 2.5)
    assert (b_fav["player_position"], b_fav["player_name"], b_fav["line"]) == ("B", "Bea", -3.5)  # B gives games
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
    seal(conn, [row(decimal_odds=2.2)], {}, tmp_path, run_id="a",
         sealed_at=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc))
    seal(conn, [row(decimal_odds=1.9), row(market_key="first_set_winner_2", subject_player_id=2)], {},
         tmp_path, run_id="b", sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))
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


def test_start_reported_early_then_moved_later_is_not_eligible(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T06:00:00Z", start="2026-12-10T07:45:00Z")  # once said 07:45
    observe(conn, "2026-12-10T07:50:00Z", start="2026-12-10T10:00:00Z")  # then moved to 10:00
    seal(conn, [row()], {}, tmp_path)  # sealed 08:00:05, after the 07:45 that was once reported
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_eligibility_uses_the_write_time_not_the_pricing_clock(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")  # start 10:00
    seal(conn, [row()], {}, tmp_path, run_id="late", now="2026-12-10T08:00:00Z",
         sealed_at=datetime(2026, 12, 10, 10, 5, 0, tzinfo=timezone.utc))  # priced early, written after kick-off
    assert first_sealed_rows(tmp_path, DATE, DATE) == []
    payload = json.loads(next(tmp_path.glob("*/Prop_Seal/late/*/prop_seal.json")).read_text())
    assert payload["priced_at"] == "2026-12-10T08:00:00Z" and payload["sealed_at"] == "2026-12-10T10:05:00Z"


def test_rows_without_a_quote_id_are_never_sealed(conn, tmp_path):
    observe(conn, "2026-12-10T07:00:00Z")
    nq = row(pricing_evidence_json=json.dumps({"version": 1, "priced_at": NOW, "quote": None}))
    assert seal(conn, [nq], {}, tmp_path) is None
    data = json.loads((seal(conn, [nq, row()], {}, tmp_path, run_id="r2") / "prop_seal.json").read_text())
    assert len(data["rows"]) == 1 and data["rows"][0]["quote_id"] is not None


def test_unpublished_tmp_and_unlisted_files_are_ignored(conn, tmp_path):
    import shutil
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")
    path = seal(conn, [row()], {}, tmp_path)
    staging = path.parent / f".{path.name}.tmp"
    shutil.copytree(path, staging)  # a staging copy WITH a valid manifest must still be ignored
    shutil.rmtree(path)
    assert first_sealed_rows(tmp_path, DATE, DATE) == []
    # a published dir whose manifest does not list the file
    shutil.copytree(staging, path.parent / "20261210T080005.000000+0000-x")
    odd = path.parent / "20261210T080005.000000+0000-x"
    manifest = json.loads((odd / "manifest.json").read_text())
    manifest["files"] = []
    (odd / "manifest.json").write_text(json.dumps(manifest))
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_window_filter_applies_after_first_seen_dedup(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")
    seal(conn, [row()], {}, tmp_path, run_id="a", sealed_at=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc))
    seal(conn, [row(decimal_odds=1.9)], {}, tmp_path, run_id="b",
         sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))
    assert [r["run_id"] for r in first_sealed_rows(tmp_path, DATE, DATE)] == ["a"]
    # Window starts after the first seal's date: the key is not "new" just because later reseals fall inside.
    assert first_sealed_rows(tmp_path, "2026-12-11", "2026-12-12") == []


def test_witnessed_rows_equal_price_date_on_a_real_pricing_run(conn):
    """Real price_date over a real fixture DB (no pricing mocks): rows equal, ids are MAX(id)."""
    from tennis_wc.pricing import props

    conn.execute("INSERT INTO raw_api_responses (id,provider_name,endpoint,request_url_hash,request_params_json,"
                 "response_json,status_code,fetched_at,created_at) VALUES (1,'test','/x','h','{}','{}',200,?,?)",
                 (NOW, NOW))
    for who, odds in (("Ann", 1.80), ("Bea", 2.05)):
        conn.execute("INSERT INTO market_odds_snapshots (event_id,match_id,bookmaker,market_key,market_name,"
                     "selection_name,odds,source_provider,raw_response_id,fetched_at,created_at) "
                     "VALUES ('sb-1',1,'Sportsbet','winner_related','Set 1 Winner',?,?,'sportsbet',1,?,?)",
                     (who, odds, NOW, NOW))
    predict(conn, 0.30, "2026-12-10T06:00:00Z")
    latest = predict(conn, 0.62, "2026-12-10T07:00:00Z")
    conn.commit()
    plain = props.price_date(conn, DATE, NOW)
    witnessed, ids = props.price_date_witnessed(conn, DATE, NOW)
    assert plain and plain == witnessed
    assert {r["market_key"] for r in plain} >= {"first_set_winner_1"}
    assert ids == {1: latest}
    assert ids[1] == conn.execute("SELECT MAX(id) FROM predictions WHERE match_id=1").fetchone()[0]
    assert all(json.loads(r["pricing_evidence_json"])["quote"]["id"] for r in plain)
    assert {json.loads(r["pricing_evidence_json"])["match_prediction_id"] for r in plain} == {latest}


def test_pricing_output_ignores_later_ledger_entry(conn, monkeypatch):
    from tennis_wc.pricing import props
    from tennis_wc.pricing.families import ValueProfile
    from tennis_wc.store.ledger import record_rows

    def price_match(*args):
        return props._Side(.38, 1.95, 1.48, .1, ValueProfile()).rows(
            row(), {"selection": "Ann"}, {"selection": "Bea", "subject_player_id": 2})

    monkeypatch.setattr(props.q, "rows_for_date", lambda *args: [
        {"match_id": 1, "bookmaker": "Sportsbet", "source_provider": "sportsbet"}])
    monkeypatch.setattr(props, "_match_probabilities_witnessed", lambda *args: ({}, {}))
    monkeypatch.setattr(props, "_price_match", price_match)
    before = props.price_date(conn, DATE, NOW)
    assert len(before) == 1 and all("update_only" not in r for r in before)
    record_rows(conn, [row(selection="Bea", subject_player_id=2)], "2026-12-10T09:00:00Z")
    assert props.price_date(conn, DATE, NOW) == before
    assert props.price_date_witnessed(conn, DATE, NOW)[0] == before
    conn.execute("UPDATE prop_tracker SET result_status='WON'")
    assert props.price_date(conn, DATE, NOW) == before


def test_start_between_write_and_publish_is_not_eligible(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")  # start 10:00
    seal(conn, [row()], {}, tmp_path, run_id="x", sealed_at=datetime(2026, 12, 10, 9, 59, 58, tzinfo=timezone.utc),
         published=datetime(2026, 12, 10, 10, 0, 3, tzinfo=timezone.utc))  # kick-off falls in between
    assert first_sealed_rows(tmp_path, DATE, DATE) == []
    seal(conn, [row()], {}, tmp_path, run_id="y", sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc),
         published=datetime(2026, 12, 10, 9, 0, 2, tzinfo=timezone.utc))
    assert [r["run_id"] for r in first_sealed_rows(tmp_path, DATE, DATE)] == ["y"]


def test_seal_without_a_valid_receipt_is_ineligible(conn, tmp_path):
    import shutil
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")
    seal(conn, [row()], {}, tmp_path)
    assert len(first_sealed_rows(tmp_path, DATE, DATE)) == 1
    shutil.rmtree(next(tmp_path.glob("*/Prop_Seal_Receipt")))
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_first_seal_outside_window_is_not_a_new_first_inside_it(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")
    seal(conn, [row()], {}, tmp_path, run_id="a", date="2026-12-09",
         sealed_at=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc))  # first seen, dated before the window
    seal(conn, [row(decimal_odds=1.9)], {}, tmp_path, run_id="b", date=DATE,
         sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))  # re-seal inside the window
    assert first_sealed_rows(tmp_path, DATE, DATE) == []
    assert [r["run_id"] for r in first_sealed_rows(tmp_path, "2026-12-09", DATE)] == ["a"]


def test_observation_that_moves_start_earlier_before_publish_is_not_eligible(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows

    observe(conn, "2026-12-10T07:00:00Z")  # start 10:00 when the seal is written (09:00:00)
    published = datetime(2026, 12, 10, 9, 0, 2, tzinfo=timezone.utc)

    def clock():  # a new observation lands after the write, before publication completes
        observe(conn, "2026-12-10T09:00:01Z", start="2026-12-10T09:00:01Z")
        return published

    from tennis_wc.select.prop_seal import seal_priced_rows
    seal_priced_rows(conn, DATE, [row()], {}, NOW, "m", root=tmp_path,
                     sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc), published_clock=clock)
    assert first_sealed_rows(tmp_path, DATE, DATE) == []  # start moved to 09:00:01, before publish 09:00:02


def test_replay_captured_inputs_without_database(conn, tmp_path):
    from unittest.mock import patch
    from tennis_wc.model.serve import ServeReturnProfile
    from tennis_wc.pricing import props
    from tennis_wc.select.seal_replay import replay_seal

    meta = {'id': 1, 'player_a_id': 1, 'player_b_id': 2, 'a_name': 'Ann', 'b_name': 'Bea',
            'start_time_utc': START, 'match_date': DATE, 'tournament_name': 'WTA',
            'tournament_level': 'TOUR', 'surface': 'Hard'}
    quotes = [dict(match_id=1, market_key='set_1_winner', market_name='Set 1 Winner',
                   selection_name=name, line=None, odds=odds, id=number, bookmaker='sportsbet',
                   source_provider='sportsbet', raw_response_id=10, fetched_at=NOW, created_at=NOW)
              for name, odds, number in [('Ann', 1.9, 77), ('Bea', 2.1, 78)]]
    match = props._Match.__new__(props._Match)
    match.conn, match.meta, match.start, match.label = None, meta, START, 'Ann vs Bea'
    match._profiles = {pid: ServeReturnProfile(pid, DATE, 0, {}, {}, None, 'Hard') for pid in (1, 2)}
    from dataclasses import asdict
    match.evidence = {'version': 1, 'priced_at': NOW, 'fixture': {'market_event_id': 'sb-1'},
                      'profiles': {'serve_return': {str(k): asdict(v) for k, v in match._profiles.items()}},
                      '_quotes': quotes}
    with patch.object(props, '_feature_quality', return_value=1.0), patch.object(props, 'combined_hold', return_value=None):
        priced = props._price_match(None, match, quotes, DATE, 0.6, lambda family: 0.7)
    assert priced
    observe(conn, '2026-12-10T07:30:00Z')
    seal_path = seal(conn, priced, {}, tmp_path)
    result = replay_seal('r1', root=tmp_path)
    assert all(r['status'] == 'ok' and abs(r['difference']) <= 1e-9 for r in result['rows'])
    assert all(r['source_identity_status'] == 'unverified' and not r['source_identity_verified'] for r in result['rows'])
    # Status describes math replay; it never upgrades source identity.
    import hashlib
    from tennis_wc.select import seal_replay as replay_module
    seal_file = seal_path / 'prop_seal.json'
    payload = json.loads(seal_file.read_text())
    manifest_file = seal_path / 'manifest.json'
    manifest = json.loads(manifest_file.read_text())
    for identity in ('consistent', 'conflict', None):
        for saved in payload['rows']:
            if identity is None:
                saved.pop('identity_status', None)
            else:
                saved['identity_status'] = identity
        raw = json.dumps(payload).encode(); seal_file.write_bytes(raw)
        next(x for x in manifest['files'] if x['name'] == seal_file.name)['sha256'] = hashlib.sha256(raw).hexdigest()
        manifest_file.write_text(json.dumps(manifest))
        with patch.object(replay_module, '_published_at', return_value=(
                datetime(2026, 12, 10, 8, 0, 6, tzinfo=timezone.utc), {'1': START})):
            got = replay_seal('r1', root=tmp_path)
        assert all(item['status'] == 'ok' and item['source_identity_status'] == (identity or 'legacy_unverified')
                   and not item['source_identity_verified'] for item in got['rows'])
    for saved in payload['rows']:
        saved['pricing_evidence']['fixture']['id'] = 999
    raw = json.dumps(payload).encode(); seal_file.write_bytes(raw)
    next(x for x in manifest['files'] if x['name'] == seal_file.name)['sha256'] = hashlib.sha256(raw).hexdigest()
    manifest_file.write_text(json.dumps(manifest))
    with patch.object(replay_module, '_published_at', return_value=(
            datetime(2026, 12, 10, 8, 0, 6, tzinfo=timezone.utc), {'1': START})):
        got = replay_seal('r1', root=tmp_path)
    assert all(item['status'] == 'ok' and item['source_identity_status'] == 'conflict'
               and not item['source_identity_verified'] for item in got['rows'])
    changed = [{**p, 'model_prob': p['model_prob'] + 0.01} for p in priced]
    seal(conn, changed, {}, tmp_path, run_id='different')
    assert all(r['status'] == 'mismatch' for r in replay_seal('different', root=tmp_path)['rows'])
    import shutil
    shutil.rmtree(tmp_path / DATE / 'Prop_Seal_Receipt' / 'different')
    assert all(r['status'] == 'unverified' for r in replay_seal('different', root=tmp_path)['rows'])
    evidence = json.loads(priced[0]['pricing_evidence_json'])
    assert [q['id'] for q in evidence['pricing_quotes']] == [77, 78]
    assert evidence['fallback']['used'] is True


def test_i479_every_row_seals_all_family_weights_without_changing_prices():
    from dataclasses import asdict
    from unittest.mock import patch
    from tennis_wc.model.serve import ServeReturnProfile
    from tennis_wc.pricing import props

    meta = {'id': 1, 'player_a_id': 1, 'player_b_id': 2, 'a_name': 'Ann', 'b_name': 'Bea',
            'start_time_utc': START, 'match_date': DATE, 'tournament_name': 'WTA',
            'tournament_level': 'TOUR', 'surface': 'Hard'}
    quotes = [dict(match_id=1, market_key='set_1_winner', market_name='Set 1 Winner',
                   selection_name=name, line=None, odds=odds, id=number, bookmaker='sportsbet',
                   source_provider='sportsbet', raw_response_id=10, fetched_at=NOW, created_at=NOW)
              for name, odds, number in [('Ann', 1.9, 77), ('Bea', 2.1, 78)]]

    def price(weight):
        match = props._Match.__new__(props._Match)
        match.conn, match.meta, match.start, match.label = None, meta, START, 'Ann vs Bea'
        match._profiles = {pid: ServeReturnProfile(pid, DATE, 0, {}, {}, None, 'Hard') for pid in (1, 2)}
        match.evidence = {'version': 1, 'priced_at': NOW, 'fixture': {'market_event_id': 'sb-1'},
                          'profiles': {'serve_return': {str(k): asdict(v) for k, v in match._profiles.items()}},
                          '_quotes': quotes}
        with patch.object(props, '_feature_quality', return_value=1.0), \
                patch.object(props, 'combined_hold', return_value=None):
            return props._price_match(None, match, quotes, DATE, 0.6, weight)

    weights = {family: round(0.1 * (i + 1), 2) for i, family in enumerate(props.PRICED_FAMILIES)}
    priced = price(weights.__getitem__)
    assert priced
    # 正例：每行都封住全部玩法權重（以前只封到出咗嗰幾個玩法）
    assert all(json.loads(p['pricing_evidence_json'])['replay_inputs']['weights'] == weights for p in priced)
    # 反例：其他玩法權重唔同，定價完全唔變（只係多記，唔郁價）
    only_own = price(lambda family: weights[family] if family == 'first_set_winner' else 0.0)
    fields = ('market_key', 'side', 'model_prob', 'blended_prob', 'edge', 'stake_units', 'is_value')
    assert [tuple(p[k] for k in fields) for p in only_own] == [tuple(p[k] for k in fields) for p in priced]


def test_seal_omits_unverified_two_sided_slate(conn, tmp_path):
    from tennis_wc.select.prop_seal import seal_priced_rows
    quote = {'id': 77, 'source_provider': 'sportsbet', 'raw_response_id': 10, 'fetched_at': NOW}
    for number, other in enumerate((
        {**quote, 'id': 78, 'raw_response_id': 11},
        {**quote, 'id': 78, 'fetched_at': '2026-12-10T08:59:59Z'},
        {**quote, 'id': 78, 'raw_response_id': None},
    )):
        evidence = {'version': 1, 'priced_at': NOW, 'quote': quote, 'pricing_quotes': [quote, other]}
        path = seal_priced_rows(conn, DATE, [row(pricing_evidence_json=json.dumps(evidence))], {},
                                NOW, f'unverified-{number}', root=tmp_path,
                                sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))
        frozen = json.loads((path / 'prop_seal.json').read_text())['rows'][0]['pricing_evidence']
        assert frozen['pricing_quotes'] is None
        assert frozen['two_sided_unverified'] is True
        assert frozen['quote'] == quote


def identity_row(conn, *, fixture_event='sb-1', quote_event='sb-1', fixture_ids=(1, 2), odds=2.2):
    """A synthetic pricing-time fixture and exact persisted quote."""
    quote = {'match_id': 1, 'market_key': 'winner_related', 'market_name': 'Set 1 Winner',
             'selection_name': 'Ann', 'line': None, 'odds': odds, 'source_provider': 'sportsbet',
             'bookmaker': 'Sportsbet', 'raw_response_id': 1, 'fetched_at': NOW, 'created_at': NOW}
    cursor = conn.execute("INSERT INTO market_odds_snapshots (event_id,match_id,market_key,market_name,"
        "selection_name,line,odds,source_provider,bookmaker,raw_response_id,fetched_at,created_at) "
        "VALUES (:event_id,:match_id,:market_key,:market_name,:selection_name,:line,:odds,:source_provider,"
        ":bookmaker,:raw_response_id,:fetched_at,:created_at)", {'event_id': quote_event, **quote})
    quote['id'] = cursor.lastrowid
    fixture = {'id': 1, 'player_a_id': fixture_ids[0], 'player_b_id': fixture_ids[1],
               'market_event_id': fixture_event, 'match_date': DATE, 'fixture_status': 'ACTIVE'}
    evidence = {'version': 1, 'priced_at': NOW, 'fixture': fixture, 'quote': quote,
                'replay_inputs': {'meta': {'id': 1, 'player_a_id': fixture_ids[0],
                    'player_b_id': fixture_ids[1], 'a_name': 'Ann', 'b_name': 'Bea'}}}
    conn.commit()
    return row(decimal_odds=odds, pricing_evidence_json=json.dumps(evidence))


def test_identity_consistent_at_pricing_and_quote(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows
    observe(conn, '2026-12-10T07:00:00Z')
    frozen = identity_row(conn)
    data = json.loads((seal(conn, [frozen], {}, tmp_path) / 'prop_seal.json').read_text())['rows'][0]
    assert data['identity_status'] == 'consistent'
    assert (data['player_a_id'], data['player_b_id'], data['sportsbet_event_id']) == (1, 2, 'sb-1')
    assert (data['player_position'], data['player_name']) == ('A', 'Ann')
    assert len(first_sealed_rows(tmp_path, DATE, DATE)) == 1


def test_fixture_change_after_pricing_never_rewrites_frozen_identity(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows
    observe(conn, '2026-12-10T07:00:00Z')
    frozen = identity_row(conn)
    conn.execute("UPDATE matches SET player_a_id=2, player_b_id=1, market_event_id='new-event' WHERE id=1")
    conn.commit()
    data = json.loads((seal(conn, [frozen], {}, tmp_path) / 'prop_seal.json').read_text())['rows'][0]
    assert data['identity_status'] == 'conflict'
    assert (data['player_a_id'], data['player_b_id'], data['fixture_event_id']) == (1, 2, 'sb-1')
    assert data['player_a_name'] is None and data['player_b_name'] is None
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_missing_frozen_identity_does_not_use_later_event(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows
    observe(conn, '2026-12-10T07:00:00Z')
    frozen = identity_row(conn, fixture_event=None)
    data = json.loads((seal(conn, [frozen], {}, tmp_path) / 'prop_seal.json').read_text())['rows'][0]
    assert data['identity_status'] == 'unverified' and data['sportsbet_event_id'] is None
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_wrong_or_missing_exact_quote_cannot_be_consistent(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows
    observe(conn, '2026-12-10T07:00:00Z')
    wrong = identity_row(conn, quote_event='another-event')
    data = json.loads((seal(conn, [wrong], {}, tmp_path, run_id='wrong') / 'prop_seal.json').read_text())['rows'][0]
    assert data['identity_status'] == 'consistent'
    missing = identity_row(conn)
    evidence = json.loads(missing['pricing_evidence_json']); evidence['quote']['id'] = 987654
    missing['pricing_evidence_json'] = json.dumps(evidence)
    data = json.loads((seal(conn, [missing], {}, tmp_path, run_id='missing') / 'prop_seal.json').read_text())['rows'][0]
    assert data['identity_status'] == 'unverified'
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_first_unverified_seal_cannot_be_replaced_by_later_seal(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows
    observe(conn, '2026-12-10T07:00:00Z')
    seal(conn, [identity_row(conn, fixture_event=None)], {}, tmp_path, run_id='first',
         sealed_at=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc))
    seal(conn, [identity_row(conn)], {}, tmp_path, run_id='later',
         sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_changed_live_event_and_changed_quote_values_are_not_verified(conn, tmp_path):
    observe(conn, '2026-12-10T07:00:00Z')
    captured = identity_row(conn)
    conn.execute("UPDATE matches SET market_event_id='changed' WHERE id=1"); conn.commit()
    result = json.loads((seal(conn, [captured], {}, tmp_path, run_id='changed-event') / 'prop_seal.json').read_text())['rows'][0]
    assert result['identity_status'] == 'conflict' and result['sportsbet_event_id'] is None
    conn.execute("UPDATE matches SET market_event_id='sb-1' WHERE id=1"); conn.commit()
    captured = identity_row(conn)
    evidence = json.loads(captured['pricing_evidence_json']); evidence['quote']['odds'] = 10
    captured['pricing_evidence_json'] = json.dumps(evidence)
    result = json.loads((seal(conn, [captured], {}, tmp_path, run_id='changed-quote') / 'prop_seal.json').read_text())['rows'][0]
    assert result['identity_status'] == 'unverified'


def test_captured_names_never_come_from_mutable_player_table(conn, tmp_path):
    observe(conn, '2026-12-10T07:00:00Z')
    captured = identity_row(conn)
    conn.execute("UPDATE players SET name='Later Name' WHERE id=1"); conn.commit()
    result = json.loads((seal(conn, [captured], {}, tmp_path) / 'prop_seal.json').read_text())['rows'][0]
    assert result['player_a_name'] == 'Ann' and result['identity_status'] == 'consistent'


def test_conflicting_frozen_identities_within_run_are_not_eligible(conn, tmp_path):
    from tennis_wc.select.prop_seal import first_sealed_rows
    observe(conn, '2026-12-10T07:00:00Z')
    one, two = identity_row(conn), identity_row(conn)
    evidence = json.loads(two['pricing_evidence_json'])
    evidence['replay_inputs']['meta']['a_name'] = 'Different At Price'
    two['pricing_evidence_json'] = json.dumps(evidence)
    rows = json.loads((seal(conn, [one, two], {}, tmp_path) / 'prop_seal.json').read_text())['rows']
    assert all(item['identity_status'] == 'conflict' for item in rows)
    assert first_sealed_rows(tmp_path, DATE, DATE) == []


def test_legacy_first_seal_remains_visible_and_unverified(conn, tmp_path, monkeypatch):
    import hashlib
    from tennis_wc.select import prop_seal
    observe(conn, '2026-12-10T07:00:00Z')
    path = seal(conn, [identity_row(conn)], {}, tmp_path, run_id='legacy',
                sealed_at=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc))
    file = path / 'prop_seal.json'
    payload = json.loads(file.read_text())
    del payload['rows'][0]['identity_status']
    raw = json.dumps(payload).encode(); file.write_bytes(raw)
    manifest_path = path / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    next(x for x in manifest['files'] if x['name'] == file.name)['sha256'] = hashlib.sha256(raw).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(prop_seal, '_published_at', lambda directory, seal: (
        datetime(2026, 12, 10, 8 if seal['run_id'] == 'legacy' else 9, 0, 1, tzinfo=timezone.utc), {'1': START}))
    seal(conn, [identity_row(conn)], {}, tmp_path, run_id='later',
         sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))
    rows = prop_seal.first_sealed_rows(tmp_path, DATE, DATE)
    assert len(rows) == 1 and rows[0]['run_id'] == 'legacy'
    assert rows[0]['identity_status'] == 'legacy_unverified'


def test_legacy_conflicting_fingerprint_not_upgraded_or_replaced(conn, tmp_path, monkeypatch):
    import hashlib
    from tennis_wc.select import prop_seal
    observe(conn, '2026-12-10T07:00:00Z')
    path = seal(conn, [identity_row(conn)], {}, tmp_path, run_id='legacy',
                sealed_at=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc))
    file = path / 'prop_seal.json'; payload = json.loads(file.read_text())
    old = payload['rows'][0]; del old['identity_status']
    old['pricing_evidence']['fixture']['id'] = 999
    raw = json.dumps(payload).encode(); file.write_bytes(raw)
    mf = path / 'manifest.json'; manifest = json.loads(mf.read_text())
    next(x for x in manifest['files'] if x['name'] == file.name)['sha256'] = hashlib.sha256(raw).hexdigest()
    mf.write_text(json.dumps(manifest))
    monkeypatch.setattr(prop_seal, '_published_at', lambda directory, seal: (
        datetime(2026, 12, 10, 8 if seal['run_id'] == 'legacy' else 9, 0, 1, tzinfo=timezone.utc), {'1': START}))
    seal(conn, [identity_row(conn)], {}, tmp_path, run_id='later',
         sealed_at=datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc))
    assert prop_seal.first_sealed_rows(tmp_path, DATE, DATE) == []


def test_seal_distinguishes_fixture_and_bookmaker_events_and_player(conn, tmp_path):
    observe(conn, '2026-12-10T07:00:00Z')
    conn.execute("UPDATE matches SET market_event_id='espn-123' WHERE id=1")
    valid = identity_row(conn, fixture_event='espn-123', quote_event='sb-456')
    result = json.loads((seal(conn, [valid], {}, tmp_path, run_id='separate') / 'prop_seal.json').read_text())['rows'][0]
    assert result['identity_status'] == 'consistent'
    assert result['sportsbet_event_id'] == 'sb-456'
    wrong = identity_row(conn, fixture_event='espn-123', quote_event='sb-456')
    wrong['subject_player_id'] = 2
    result = json.loads((seal(conn, [wrong], {}, tmp_path, run_id='wrong-player') / 'prop_seal.json').read_text())['rows'][0]
    assert result['identity_status'] == 'conflict'


def test_legacy_rejects_outside_player_without_rejecting_missing_ids():
    from tennis_wc.select.prop_seal import _legacy_identity_conflict
    assert _legacy_identity_conflict({'player_a_id': 1, 'player_b_id': 2, 'subject_player_id': 3})
    assert _legacy_identity_conflict({'player_a_id': 1, 'player_b_id': 2, 'player_id': 3})
    assert not _legacy_identity_conflict({'player_a_id': 1, 'player_b_id': 2, 'subject_player_id': 1})
    assert not _legacy_identity_conflict({'subject_player_id': 3})


def test_ambiguous_quote_name_does_not_conflict_with_player_b(conn, tmp_path):
    observe(conn, '2026-12-10T07:00:00Z')
    frozen = identity_row(conn)
    evidence = json.loads(frozen['pricing_evidence_json'])
    evidence['quote']['selection_name'] = 'J. Smith'
    evidence['replay_inputs']['meta'].update(a_name='John Smith', b_name='James Smith')
    conn.execute("UPDATE market_odds_snapshots SET selection_name=? WHERE id=?",
                 ('J. Smith', evidence['quote']['id']))
    frozen['pricing_evidence_json'] = json.dumps(evidence)
    frozen['subject_player_id'] = 2
    conn.commit()
    data = json.loads((seal(conn, [frozen], {}, tmp_path) / 'prop_seal.json').read_text())['rows'][0]
    assert data['identity_status'] == 'consistent'
    assert data['quote_name_ambiguous'] is True
    from tennis_wc.select.prop_seal import first_sealed_rows
    assert len(first_sealed_rows(tmp_path, DATE, DATE)) == 1
