from datetime import date
from pathlib import Path
import sys

PATCHES = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PATCHES / "tennis_elo_dedupe_20261224"))
import run as elo


def row(day, event, w, l, src="jeff_sackmann"):
    return dict(day=day, d=date.fromisoformat(day).toordinal(), ev=event, w=w, l=l, src=src)


def test_cutoffs_reuse_and_cross_source_propagation():
    rows = [row("2026-01-26", "2971", 11, 12),
            row("2026-09-21", "2971", 1, 2), row("2026-09-21", "2971", 3, 4),
            row("2026-09-22", "other", 1, 2, "tennismylife_history"),
            row("2026-09-22", "other", 3, 4, "tennismylife_history")]
    expected = [None, None, None, rows[3]["d"], rows[3]["d"]]
    assert elo.cutoffs(rows)[0] == expected
    assert elo.cutoffs(rows[::-1])[0] == expected[::-1]


def test_cutoffs_missing_event_and_boundary():
    first = row("2025-01-01", "one", 1, 2)
    rows = [first, row("2025-01-14", "one", 3, 4), row("2026-01-15", "one", 5, 6),
            row("2025-01-01", None, 7, 8)]
    assert elo.cutoffs(rows)[0] == [first["d"], first["d"], rows[2]["d"], None]
    rows[1] = row("2025-01-15", "one", 3, 4)
    assert elo.cutoffs(rows)[0][:2] == [None, None]


def test_target_exclusion_preserves_valid_ratings_and_predictions():
    import numpy as np
    rows = [row("2026-01-26", "reused", 1, 2), row("2026-09-21", "reused", 3, 4),
            row("2026-09-22", "verified", 1, 2)]
    for r, cut in zip(rows, elo.cutoffs(rows)[0]):
        r.update(surface="hard", cut=cut)
    log = elo.ratings(rows)
    assert log[(3, "")][0][0] == rows[1]["d"]
    probs = elo.predict(log, rows, {})
    assert np.isnan(probs[:2]).all() and np.isfinite(probs[2]).all()
    assert elo.target_sets(rows, {}, set(), {})["主要"] == [rows[2]]


def test_preserved_cross_source_date_confirmation():
    rows = [row("2026-02-01", "first", 1, 2), row("2026-02-01", "first", 3, 4),
            row("2026-02-05", "second", 1, 2, "tennismylife_history"),
            row("2026-02-08", "second", 3, 4, "tennismylife_history")]
    assert elo.cutoffs(rows)[0] == [rows[0]["d"]] * 4


def test_sealed_comparison_refuses_missing_conflicting_and_repeated_rows(tmp_path):
    import pytest
    from incumbent import audited_mask
    rows = {2: dict(date="2024-01-02", y="1", z_rating_model="0.2")}
    header = "match_id,date,y,has_v2\n"
    p = tmp_path / "mask.csv"
    for body in ["", "2,2024-01-01,1,1\n", "2,2024-01-02,0,1\n", "2,2024-01-02,1,\n",
                 "2,2024-01-02,1,1\n" * 2]:
        p.write_text(header + body)
        with pytest.raises(ValueError):
            audited_mask(rows, {2: 1}, p)
    p.write_text(header + "2,2024-01-02,1,1\n")
    assert audited_mask(rows, {2: 1}, p) == audited_mask(rows, {2: 1}, p) == {2: .2}


def test_production_rebuild_uses_the_two_source_dates(tmp_path, monkeypatch):
    import runpy
    from tennis_wc.model.elo_builder import build_sackmann_elo
    from tennis_wc.model.elo_history import start_of_day_rating
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    helpers = PATCHES.parents[2] / "tennis-wong-choi/tests/conftest.py"
    runpy.run_path(str(helpers))["configure_test_db"](tmp_path, monkeypatch)
    init_db()
    c = get_connection()
    c.executemany("INSERT INTO players(id,name,tour,source_provider,created_at,updated_at)"
                  " VALUES(?,?,'ATP','mock','now','now')", [(i, str(i)) for i in range(1, 5)])
    for d, w, l in [("2026-01-26", 1, 2), ("2026-09-21", 3, 4)]:
        for won, me, them in [(1, w, l), (0, l, w)]:
            c.execute("""INSERT INTO player_match_history
                (provider_match_id, player_id, opponent_id, tour, match_date, tournament_external_id,
                tournament_level,round,format,won,source_provider,raw_response_id,created_at,surface)
                VALUES(?,?,?,'ATP',?,'2026-2971','ATP250','QF','BO3',?,'jeff_sackmann',0,'now','hard')""",
                      (d + ("-winner" if won else "-loser"), me, them, d, won))
    c.commit()
    for _ in range(2):
        build_sackmann_elo()
        assert start_of_day_rating(c, 1, "2026-01-27") > 1500
        assert start_of_day_rating(c, 3, "2026-01-27") is None
        assert start_of_day_rating(c, 3, "2026-09-21") is None
        assert start_of_day_rating(c, 3, "2026-09-22") > 1500
    c.close()


def test_refreeze_worker_receipt_requires_the_sealed_dates(tmp_path, monkeypatch):
    import json
    import pytest
    import audit

    monkeypatch.setattr(audit, "REFREEZE", tmp_path)
    monkeypatch.setattr(audit, "RESULTS", tmp_path)
    job, after = tmp_path / "job-b", tmp_path / "after"
    output = tmp_path / "tennis-refreeze-202612b/attempt-1"
    for path in (job, after, output):
        path.mkdir(parents=True)
    table = after / "table.csv"
    table.write_text("match_id,date,y\n1,2025-01-01,0\n2,2026-11-30,1\n")
    pred = output / "predictions.csv"
    spec = dict(dev_end=audit.END, rows=2, inputs={})
    seal = dict(table_sha256=audit.sha(table), spec=spec, script_sha256="worker")
    (job / "seal.json").write_text(json.dumps(seal))
    good = "match_id,date,y,z_daily,z_annual\n1,2025-01-01,0,,\n2,2026-11-30,1,1,1\n"
    for text in (good, good.replace("11-30", "11-29"), good.replace(",1,1,1", ",1,,1")):
        pred.write_text(text)
        receipt = dict(spec=spec, script_sha256="worker", pred_sha256=audit.sha(pred))
        (output / "receipt.json").write_text(json.dumps(receipt))
        if text == good:
            assert audit.verify_refreeze_archive() == audit.verify_refreeze_archive()
        else:
            with pytest.raises(ValueError):
                audit.verify_refreeze_archive()
