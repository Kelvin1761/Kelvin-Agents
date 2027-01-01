"""Reproduce what the approved source retains, using its real importer and upload guard."""
import sqlite3
import sys
from contextlib import nullcontext
from datetime import date

import pytest

import preflight as pf
from tennis_wc.sources import ingest_sackmann as ingest

sys.path.insert(0, str(pf.HERE.parents[3] / ".agents/scripts"))
from colab_queue import validate_domain_csv


def import_pair(monkeypatch, score, *, games, breaks, service_wins, service_points):
    observations = []
    monkeypatch.setattr(ingest, "get_connection", lambda: nullcontext(None))
    monkeypatch.setattr(
        ingest, "upsert_history_observation",
        lambda conn, row, observed_at: observations.append(row),
    )
    row = dict(tourney_id="2023-123", match_num="1", tourney_level="500",
               best_of="3", surface="Hard", round="R16", score=score)
    for side, broken, wins in zip(("w", "l"), breaks, service_wins):
        row.update({f"{side}_SvGms": games, f"{side}_bpFaced": broken, f"{side}_bpSaved": 0,
                    f"{side}_svpt": service_points, f"{side}_1stIn": service_points // 2,
                    f"{side}_1stWon": wins // 2, f"{side}_2ndWon": wins - wins // 2})
    ingest._insert_history_pair("ATP", row, 10, 1, 2, "2023-05-01", "2026-06-02")
    return observations


def test_real_import_loses_point_exposure(monkeypatch):
    opts = dict(games=15, breaks=(7, 8))
    short = import_pair(monkeypatch, "6-4 4-6 6-4", service_points=80, service_wins=(40,40), **opts)
    long = import_pair(monkeypatch, "6-4 4-6 6-4", service_points=112, service_wins=(56,56), **opts)
    assert len(short) == 2 and short == long
    assert short[0]["return_points_won_pct"] == 0.5
    assert short[0]["service_games_played"] == 15


def test_real_import_indistinguishable_game_handicap(monkeypatch):
    # Both sets of regulation games admit A holding 11 of 13 and B holding 10 of 13.
    opts = dict(games=13, breaks=(2, 3), service_points=58, service_wins=(48, 43))
    left = import_pair(monkeypatch, "6-0 2-6 7-6(5)", **opts)
    right = import_pair(monkeypatch, "6-1 1-6 7-5", **opts)
    assert len(left) == 2 and left == right
    assert left[0]["hold_rate"] == 11 / 13 and left[1]["hold_rate"] == 10 / 13
    assert (15 - 12 > 2.5) != (14 - 12 > 2.5)


def test_real_import_indistinguishable_player_total(monkeypatch):
    # Here the subject is the eventual loser; its 12.5-game outcome changes.
    opts = dict(games=15, breaks=(1, 4), service_points=72, service_wins=(62, 50))
    left = import_pair(monkeypatch, "6-0 6-7(5) 7-6(5)", **opts)
    right = import_pair(monkeypatch, "6-0 5-7 7-5", **opts)
    assert len(left) == 2 and left == right
    assert (0 + 7 + 6 > 12.5) != (0 + 7 + 5 > 12.5)


def test_real_import_loses_retirement(monkeypatch):
    opts = dict(games=10, breaks=(1, 3), service_points=40, service_wins=(36,28))
    completed = import_pair(monkeypatch, "6-4 6-4", **opts)
    retired = import_pair(monkeypatch, "6-3 6-5 RET", **opts)
    assert len(completed) == 2 and completed == retired


def test_cutoff_identity_status_missing_and_rerun():
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE player_match_history(match_date,history_status,tour,format,player_id,opponent_id)")
        for day, status, players in (
            ("2023-04-09","ACTIVE",(1,2)), ("2023-04-10","ACTIVE",(1,2)),
            ("2023-12-31","ACTIVE",(1,2)), ("2024-01-01","ACTIVE",(1,2)),
            ("2023-07-06","SUPERSEDED",(1,2)), ("2023-07-07","ACTIVE",(1,1)),
        ):
            for a,b in (players, players[::-1]):
                db.execute("INSERT INTO player_match_history VALUES (?,?,'ATP','BO3',?,?)",
                           (day, status, a, b))
        db.execute("INSERT INTO player_match_history VALUES (NULL,'ACTIVE','WTA','BO3',1,2)")
        expected = {pf.week("2023-04-10"):1, pf.week("2023-12-31"):1}
        assert pf.opportunity(db) == pf.opportunity(db) == expected


@pytest.mark.parametrize("field", ["service_games_played", "serve_points_won", "serve_points_played",
                                   "score", "completed", "z_serve_points_played"])
def test_real_queue_schema(tmp_path, field):
    csv = tmp_path / "dev.csv"
    for column in ("z_serve_return", field):
        csv.write_text(f"match_id,date,tour,player_id,{column}\n1,2023-01-01,ATP,17,1\n")
        if column == field:
            with pytest.raises(ValueError, match="column not allowed: " + field):
                validate_domain_csv(csv, "tennis", date(2023,12,31), set())
        else:
            validate_domain_csv(csv, "tennis", date(2023,12,31), set())


def test_design_controls_and_reproducibility():
    weeks = {w: [0.003 * (w % 2), -0.002] for w in range(20)}
    report = pf.design(weeks, {i: 10 for i in range(20)})
    assert report == pf.design(weeks, {i: 10 for i in range(20)})
    assert report["necessary_power_pass"]
    loud = {w: [200 * x for x in v] for w, v in weeks.items()}
    assert not pf.design(loud, {i: 10 for i in range(20)})["necessary_power_pass"]
    with pytest.raises(ValueError):
        pf.design(weeks, {})
    with pytest.raises(ValueError):
        pf.design({0: [float("nan")], 1: [1.]}, {0: 1})
