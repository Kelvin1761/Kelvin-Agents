from __future__ import annotations

from datetime import date

import pytest

from conftest import configure_test_db
from tennis_wc.sources.confirmed_metadata import (
    CONFIRMED_METADATA_PROVIDER, backfill_confirmed_metadata_for_date, confirmed_competition_meta,
)
from tennis_wc.sources.raw_response_store import utc_now
from tennis_wc.sources.sportsbet_fixture_mapping import sportsbet_competition_meta

NAME = "United Cup"
DAY = "2027-01-02"


@pytest.mark.parametrize("tour", ["ATP", "WTA"])
@pytest.mark.parametrize("stamp", ["2027-01-01", "2027-01-10"])
def test_united_cup_2027_dates(tour, stamp):
    meta = confirmed_competition_meta(NAME, tour, match_date=stamp)
    assert (meta.tour, meta.level, meta.surface, meta.indoor_outdoor) == (tour, "TEAM_EVENT", "Hard", None)


@pytest.mark.parametrize("stamp", ["2026-12-31", "2027-01-11", "2028-01-02"])
def test_united_cup_outside_dates(stamp):
    assert confirmed_competition_meta(NAME, "ATP", match_date=stamp) is None


def test_no_tour_does_not_pick_one():
    # 冇 tour 唔可以靜靜揀咗 ATP；Sportsbet 入庫照舊 UNKNOWN
    assert confirmed_competition_meta(NAME, None, match_date=DAY) is None
    assert sportsbet_competition_meta(NAME, DAY).tour == "UNKNOWN"
    assert confirmed_competition_meta(NAME + " Doubles", "ATP", match_date=DAY) is None
    # 其他賽事唔變：冇 tour 照舊攞第一條
    assert confirmed_competition_meta("Eastbourne Open", None).tour == "ATP"


def _db(tmp_path, monkeypatch, rows, name=NAME):
    """rows: (match_id, a_name, b_name, a_tour, b_tour)；tour None = 冇排名。"""
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    init_db()
    with get_connection() as conn:
        conn.execute("INSERT INTO tournaments (id,name,tour,external_id,source_provider,created_at,updated_at) "
                     "VALUES (1,?,'UNKNOWN','competition-united-cup','sportsbet','now','now')", (name,))
        pid = 0
        for mid, a, b, ta, tb in rows:
            ids = []
            for pname, ptour in ((a, ta), (b, tb)):
                pid += 1
                ids.append(pid)
                conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) "
                             "VALUES (?,?,'UNKNOWN','sportsbet','now','now')", (pid, pname))
                if ptour:
                    conn.execute("INSERT INTO rankings_history (player_id,ranking_date,tour,rank,source_provider,"
                                 "raw_response_id,created_at) VALUES (?,'2026-12-29',?,10,'atp_official_numeric_pdf',0,'now')",
                                 (pid, ptour))
            conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,"
                         "round,source_provider,created_at,updated_at) VALUES (?,?,'UNKNOWN',?,1,?,?,'GROUP STAGE','sportsbet','now','now')",
                         (mid, str(mid), DAY, *ids))
    return get_connection


def _tours(gc):
    with gc() as conn:
        return {r[0]: r[1] for r in conn.execute("SELECT id, tour FROM matches")}


def test_singles_tour_from_players(tmp_path, monkeypatch):
    gc = _db(tmp_path, monkeypatch, [
        (1, "A One", "A Two", "ATP", "ATP"),       # ATP 單打
        (2, "W One", "W Two", "WTA", "WTA"),       # WTA 單打
        (3, "A Three", "W Three", "ATP", "WTA"),   # 唔一致
        (4, "A Four", "Nobody", "ATP", None),      # 未知
        (5, "A/B", "C/D", "ATP", "ATP"),           # 雙打（pair 名）
    ])
    backfill_confirmed_metadata_for_date(DAY)
    assert _tours(gc) == {1: "ATP", 2: "WTA", 3: "UNKNOWN", 4: "UNKNOWN", 5: "UNKNOWN"}
    with gc() as conn:
        curated = {r["tour"]: dict(r) for r in conn.execute(
            "SELECT * FROM tournament_levels WHERE source_provider=?", (CONFIRMED_METADATA_PROVIDER,))}
    assert set(curated) == {"ATP", "WTA"}
    assert all(r["surface"] == "Hard" and r["level"] == "TEAM_EVENT" for r in curated.values())


def test_doubles_competition_name_untouched(tmp_path, monkeypatch):
    gc = _db(tmp_path, monkeypatch, [(1, "A One", "A Two", "ATP", "ATP")], name=NAME + " Doubles")
    backfill_confirmed_metadata_for_date(DAY)
    assert _tours(gc) == {1: "UNKNOWN"}


def test_other_events_untouched(tmp_path, monkeypatch):
    gc = _db(tmp_path, monkeypatch, [(1, "A One", "A Two", "ATP", "ATP")], name="Some Exhibition")
    backfill_confirmed_metadata_for_date(DAY)
    assert _tours(gc) == {1: "UNKNOWN"}


def _ml_inputs(gc, monkeypatch, match_id, names=("A One", "A Two")):
    from tennis_wc.model import ml_alone
    from tennis_wc.model.features import feature_builder as fb, ml_inputs
    seen = {}

    def fake_row(conn, a, b, day, surface, level, rnd, fmt, tour, **kw):
        seen.update(surface=surface, level=level, tour=tour)
        return {"tour": tour, "tier": level, "surface": surface}
    monkeypatch.setattr(ml_alone, "active", lambda: True)
    monkeypatch.setattr(ml_inputs, "table_row", fake_row)
    as_of = utc_now()  # curated 行喺 backfill 時寫入，as_of 要喺之後
    with gc() as conn:
        match = dict(conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone())
        level_row = conn.execute("""SELECT * FROM tournament_levels WHERE tournament_id=? AND tour=?
            AND source_provider != 'historical_challenger_surface'
            ORDER BY (source_provider='curated_tournament_metadata') DESC,
                     (level != 'UNKNOWN' AND level != '未確認') DESC, (surface IS NOT NULL) DESC, id DESC LIMIT 1""",
                                 (match["tournament_id"], match["tour"])).fetchone()
        context = fb._match_context(match, {"name": NAME}, dict(level_row), conn, as_of)
    snapshot = {"player_a": {"name": names[0]}, "player_b": {"name": names[1]}}
    got = fb._ml_alone_inputs(match, context, date.fromisoformat(match["match_date"]),
                              as_of=as_of, snapshot=snapshot)
    return got, seen


@pytest.mark.parametrize("mid,tour", [(1, "ATP"), (2, "WTA")])
def test_end_to_end_ml_inputs_have_surface(tmp_path, monkeypatch, mid, tour):
    gc = _db(tmp_path, monkeypatch, [(1, "A One", "A Two", "ATP", "ATP"), (2, "W One", "W Two", "WTA", "WTA")])
    backfill_confirmed_metadata_for_date(DAY)
    got, seen = _ml_inputs(gc, monkeypatch, mid)
    assert "missing" not in got and got["surface_source"] == "match_context"
    assert seen == {"surface": "Hard", "level": "TEAM_EVENT", "tour": tour}


def test_end_to_end_outside_dates_stays_missing(tmp_path, monkeypatch):
    gc = _db(tmp_path, monkeypatch, [(1, "A One", "A Two", "ATP", "ATP")])
    backfill_confirmed_metadata_for_date(DAY)
    for stamp in ("2027-01-11", "2028-01-02"):
        with gc() as conn:
            conn.execute("UPDATE matches SET match_date=? WHERE id=1", (stamp,))
        assert _ml_inputs(gc, monkeypatch, 1)[0] == {"missing": "缺場地"}


def test_doubles_never_use_new_model(tmp_path, monkeypatch):
    gc = _db(tmp_path, monkeypatch, [(1, "A One", "A Two", "ATP", "ATP")])
    backfill_confirmed_metadata_for_date(DAY)
    assert _ml_inputs(gc, monkeypatch, 1, names=("A/B", "C/D"))[0] == {"missing": "雙打唔用新模型"}


def test_table_row_encodes_team_event_like_training(monkeypatch):
    from tennis_wc.model.features import ml_inputs
    seen = []
    monkeypatch.setattr(ml_inputs, "v2_probabilities", lambda *a: (.6, .5))
    monkeypatch.setattr(ml_inputs, "edge_values",
                        lambda conn, a, b, day, surface, level, *r, **kw: seen.append(level) or [.1] * len(ml_inputs.EDGE_COLUMNS))
    assert ml_inputs.table_row(None, 1, 2, DAY, "Hard", "TEAM_EVENT", "RR", "BO3", "ATP")["tier"] == "UNKNOWN"
    assert ml_inputs.table_row(None, 1, 2, DAY, "Hard", "ATP_500", "R32", "BO3", "ATP")["tier"] == "ATP_500"
    assert seen == ["UNKNOWN", "ATP_500"]
