"""混合收據（K187 §2、§8 收據單元測試）：原子寫、逐項核對、套用、名次同 grade。"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import blend_fixture as X  # noqa: E402
from blend_fixture import R  # noqa: E402

NOW = dt.datetime(2026, 12, 27, 0, 10, tzinfo=dt.timezone.utc)
START = dt.datetime(2026, 12, 27, 3, 0, tzinfo=dt.timezone.utc)
MEETING = "2026-12-27 Randwick Race 1-8"


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / MEETING
    X.blended_meeting(path, now=NOW, start=START)
    return path


def _receipt(folder):
    return json.loads((folder / R.receipt_name(1)).read_text(encoding="utf-8"))


def _put(folder, receipt):
    (folder / R.receipt_name(1)).write_text(json.dumps(receipt), encoding="utf-8")


def _logic(folder):
    return json.loads((folder / "Race_1_Logic.json").read_text(encoding="utf-8"))


def test_valid_receipt_gives_official_ranks_and_grades(folder):
    got, reason = R.check(folder, 1, meeting=MEETING)
    assert reason == "" and got is not None
    assert got.ranks == {"4": 1, "3": 2, "2": 3, "1": 4}          # 4 號 p=0.70 升上首選
    assert abs(sum(got.delta.values())) <= R.SUM_TOLERANCE
    assert got.engine == {"1": 66.0, "2": 62.5, "3": 58.0, "4": 50.0}
    for n in got.score:
        assert got.grade(n) == R.compute_grade(got.score[n])


def test_missing_receipt_is_reported_as_missing(tmp_path):
    folder = tmp_path / MEETING
    folder.mkdir()
    X.write_race(folder, X.logic())
    assert R.check(folder, 1) == (None, "missing")
    assert R.officials(folder) == {} and not R.has_receipts(folder)


def test_interrupt_between_tmp_and_replace_leaves_no_receipt(tmp_path, monkeypatch):
    folder = tmp_path / MEETING
    folder.mkdir()
    lg = X.logic()
    X.write_race(folder, lg)
    pred = X.prediction(MEETING, {1: lg}, generated=NOW - dt.timedelta(minutes=1), start=START)
    receipt = R.build(lg, pred, 1, NOW, meeting=MEETING)

    def boom(*_a, **_k):
        raise OSError("killed")
    monkeypatch.setattr(R.os, "replace", boom)
    with pytest.raises(OSError):
        R.write_atomic(folder, receipt)
    assert not (folder / R.receipt_name(1)).exists()
    assert not list(folder.glob(".*tmp"))                       # tmp 都清走，唔會俾 glob 中
    assert R.check(folder, 1) == (None, "missing")


@pytest.mark.parametrize("case,reason", [
    ("garbage", "unreadable"),
    ("seal", "seal"),
    ("lost_horse", "runners"),
    ("p_range", "p_range"),
    ("delta", "delta"),
    ("frozen", "frozen"),
    ("late", "late"),
    ("race", "race"),
])
def test_every_broken_receipt_falls_back_with_its_reason(folder, case, reason):
    receipt = _receipt(folder)
    if case == "garbage":
        (folder / R.receipt_name(1)).write_text("{not json", encoding="utf-8")
    else:
        if case == "seal":
            receipt["horses"]["4"]["delta"] += 0.5                       # 改咗但冇重封
        elif case == "lost_horse":
            receipt["horses"].pop("2")
        elif case == "p_range":
            receipt["horses"]["4"]["p"] = 1.5
        elif case == "delta":
            receipt["horses"]["4"]["delta"] += 0.5
            receipt["horses"]["1"]["delta"] -= 0.5                       # 總和仍然係零，但重算唔夾
        elif case == "frozen":
            receipt["weights"]["frozen_sha256"] = "0" * 64
        elif case == "late":
            receipt["created_at"] = receipt["start_utc"]
        elif case == "race":
            receipt["race"] = "2"
        _put(folder, receipt if case == "seal" else X.reseal(receipt))
    assert R.check(folder, 1) == (None, reason)
    assert R.official(folder, 1) is None


def test_going_audit_only_keeps_receipt_valid(folder):
    lg = _logic(folder)
    lg["race_analysis"]["going_refresh"] = {"previous": "Good 4", "applied": "Good 4", "changed": False}
    lg["race_analysis"]["going"] = "Good 4"
    (folder / "Race_1_Logic.json").write_text(json.dumps(lg), encoding="utf-8")
    assert R.official(folder, 1) is not None


@pytest.mark.parametrize("change", ["score", "jockey", "scratch"])
def test_changed_engine_input_makes_receipt_stale(folder, change):
    lg = _logic(folder)
    if change == "score":
        lg["horses"]["2"]["python_auto"]["ability_score"] = 62.6
    elif change == "jockey":
        lg["horses"]["2"]["jockey"] = "New"
    else:
        lg["horses"]["3"]["scratched"] = True
    (folder / "Race_1_Logic.json").write_text(json.dumps(lg), encoding="utf-8")
    assert R.check(folder, 1) == (None, "stale_engine")


def test_engine_files_with_blend_fields_are_refused(folder):
    lg = _logic(folder)
    lg["horses"]["1"]["python_auto"]["model_blend_delta"] = 0.0
    (folder / "Race_1_Logic.json").write_text(json.dumps(lg), encoding="utf-8")
    assert R.check(folder, 1) == (None, "invalid")
    with pytest.raises(ValueError):
        R.build(lg, {}, 1, NOW)


@pytest.mark.parametrize("bad", ["fingerprint", "engine_drift", "after_start", "before_prediction", "naive_now", "no_model"])
def test_build_refuses_stale_or_unsafe_predictions(bad):
    lg = X.logic()
    start, now = START, NOW
    pred = X.prediction(MEETING, {1: lg}, generated=NOW - dt.timedelta(minutes=1), start=START)
    if bad == "fingerprint":
        lg["horses"]["2"]["barrier"] = 9
    elif bad == "engine_drift":
        lg["horses"]["2"]["python_auto"]["ability_score"] = 62.5 + 5e-4
    elif bad == "after_start":
        now = start
    elif bad == "before_prediction":
        now = NOW - dt.timedelta(minutes=2)
    elif bad == "naive_now":
        now = NOW.replace(tzinfo=None)
    else:
        body = {k: v for k, v in pred.items() if k not in ("seal", "model")}
        pred = {**body, "seal": R.seal(body)}
    with pytest.raises((ValueError, TypeError)):
        R.build(lg, pred, 1, now, meeting=MEETING)


def test_build_accepts_the_real_frozen_model_shape():
    """凍結檔 model／training_sha256 係 object。"""
    lg = X.logic()
    pred = X.prediction(MEETING, {1: lg}, generated=NOW - dt.timedelta(minutes=1), start=START)
    body = {k: v for k, v in pred.items() if k != "seal"}
    body["model"] = {"model": {"name": "TabICLv2"}, "script_sha256": "d" * 64, "training_sha256": {"a.csv.gz": "e" * 64}}
    receipt = R.build(lg, {**body, "seal": R.seal(body)}, 1, NOW, meeting=MEETING)
    assert receipt["prediction"]["model"] == {"name": "TabICLv2"}
    assert R.verify(receipt, lg, 1)[1] == ""


def test_ties_rank_like_engine_ranks():
    from engine_score import engine_ranks
    scores = {"3": 60.0, "1": 60.0, "2": 61.0}
    assert R._ranks(scores) == engine_ranks({n: {"ability_score": s} for n, s in scores.items()}) == {"2": 1, "1": 2, "3": 3}


def test_overlay_without_receipt_is_the_same_object():
    rows = [{"horse_no": 1, "ability_score": 1.0}]
    assert R.overlay(rows, None) is rows


def test_overlay_switches_scores_ranks_grades_and_keeps_engine_columns(folder):
    import csv
    with (folder / "Race_1_Auto_Scoring.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    got = R.overlay(rows, R.official(folder, 1))
    first = got[0]
    assert first["horse_number"] == "4" and first["rank"] == 1
    assert first["engine_ability_score"] == 50.0 and first["engine_rank"] == 4
    assert first["grade"] == R.compute_grade(first["ability_score"])
    assert first["ability_score"] == first["final_rank_score"]
    assert "model_blend_delta" in first and "model_blend_p" in first
    assert not any("model_blend_delta" in r for r in rows)             # 原 rows 冇被改


def test_overlay_refuses_rows_from_a_different_engine_version(folder):
    import csv
    with (folder / "Race_1_Auto_Scoring.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows[1]["ability_score"] = "70.0"
    with pytest.raises(ValueError):
        R.overlay(rows, R.official(folder, 1))


def test_scratched_horse_keeps_engine_score_and_is_ranked_like_the_engine(tmp_path):
    folder = tmp_path / MEETING
    folder.mkdir()
    lg = X.logic(scratched=(2,))
    X.write_race(folder, lg)
    pred = X.prediction(MEETING, {1: lg}, generated=NOW - dt.timedelta(minutes=1), start=START)
    R.write_atomic(folder, R.build(lg, pred, 1, NOW, meeting=MEETING))
    board = R.board(folder, 1)
    assert board["2"]["score"] == 62.5 and set(R.official(folder, 1).score) == {"1", "3", "4"}
    assert sorted(v["rank"] for v in board.values()) == [1, 2, 3, 4]


def test_official_recommendations_match_receipt_and_fall_back_without_it(folder, tmp_path):
    recs = R.scoring_recommendations(folder)
    assert [(r["rank"], r["selection_id"]) for r in sorted(recs, key=lambda r: r["rank"])][:2] == [(1, "4"), (2, "3")]
    plain = tmp_path / "plain" / MEETING
    plain.mkdir(parents=True)
    X.write_race(plain, X.logic())
    from shared_wong_choi.domain_evidence import scoring_recommendations as base
    assert R.scoring_recommendations(plain) == base(plain)


def test_withdraw_removes_only_the_receipt(folder):
    before = {p.name for p in folder.iterdir()}
    assert R.withdraw(folder, 1) is True and R.withdraw(folder, 1) is False
    assert {p.name for p in folder.iterdir()} == before - {R.receipt_name(1)}
    assert R.official(folder, 1) is None


def test_undeclared_jockey_is_allowed_and_naming_one_expires_the_receipt(tmp_path):
    """前一晚騎師未定好常見（2026-12-26/27：88 場有 37 場）：照寫收據；落實之後即時回落純引擎。"""
    folder = tmp_path / MEETING
    folder.mkdir()
    lg = X.logic()
    lg["horses"]["2"]["jockey"] = ""
    X.write_race(folder, lg)
    pred = X.prediction(MEETING, {1: lg}, generated=NOW - dt.timedelta(minutes=5), start=START)
    R.write_atomic(folder, R.build(lg, pred, 1, NOW, meeting=MEETING))
    assert R.official(folder, 1) is not None
    lg["horses"]["2"]["jockey"] = "New Rider"
    X.write_race(folder, lg)
    assert R.check(folder, 1) == (None, "stale_engine")
    with pytest.raises(ValueError, match="過期"):
        R.build(lg, pred, 1, NOW, meeting=MEETING)
    lg["horses"]["2"]["trainer"] = ""
    with pytest.raises(ValueError, match="未齊"):
        R.fingerprint(lg["horses"]["2"])
