from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared_racing" / "scripts"))

import hkjc_shadow_monitor as monitor  # noqa: E402


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(tmp_path: Path) -> Path:
    meeting = tmp_path / "2026-10-01_HappyValley"
    snapshot = meeting / "Prediction_Snapshots" / "20261001T120000+1000"
    snapshot.mkdir(parents=True)
    ranking = [1, 2, 3, 4, 5, 6]
    candidate = [1, 2, 5, 3, 4, 6]

    def rows(values: list[int], *, applied: bool) -> list[dict]:
        return [
            {"horse_number": str(number), "ability_score": 90 - index, "applied": applied}
            for index, number in enumerate(values)
        ]

    logic = {
        "race_analysis": {"race_number": 1, "venue": "跑馬地"},
        "python_auto_verdict": {"ranking": rows(ranking, applied=False)},
        "python_auto_shadow_verdicts": {
            profile: {"profile": profile, "ranking": rows(candidate, applied=True)}
            for profile in monitor.PROFILE_MINIMUMS
        },
    }
    logic_path = snapshot / "Race_1_Logic.json"
    logic_path.write_text(json.dumps(logic), encoding="utf-8")
    manifest = {
        "immutable_prediction_snapshot": True,
        "created_at": "2026-10-01T12:00:00+10:00",
        "signature": "fixture-signature",
        "files": [
            {
                "name": logic_path.name,
                "size": logic_path.stat().st_size,
                "sha256": _digest(logic_path),
            }
        ],
    }
    (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    results = {
        "1": {
            "results": [
                {"pos": 1, "horse_no": 1},
                {"pos": 2, "horse_no": 2},
                {"pos": 3, "horse_no": 5},
                {"pos": 4, "horse_no": 3},
                {"pos": 5, "horse_no": 4},
                {"pos": 6, "horse_no": 6},
            ]
        }
    }
    (meeting / "2026-10-01_HV_全日賽果.json").write_text(json.dumps(results), encoding="utf-8")
    (meeting / "10-01 Race 1 排位表.md").write_text("時間: 18:40\n", encoding="utf-8")
    return meeting


def test_monitor_uses_immutable_snapshot_and_upserts_idempotently(tmp_path: Path) -> None:
    meeting = _fixture(tmp_path)
    ledger = tmp_path / "ledger.json"

    first = monitor.update_ledger(meeting, ledger)
    second = monitor.update_ledger(meeting, ledger)

    assert len(first["rows"]) == len(monitor.PROFILE_MINIMUMS) - len(monitor.STOPPED_PROFILES)
    assert len(second["rows"]) == len(monitor.PROFILE_MINIMUMS) - len(monitor.STOPPED_PROFILES)
    assert all(row["delta"]["gold"] == 1.0 for row in second["rows"])
    assert second["summary"]["weight_refit_t02"]["active_races"] == 1
    assert second["summary"]["weight_refit_t02"]["status"] == "collecting"
    assert second["summary"]["weight_refit_t02"]["promotion_blocked"] is True
    assert second["summary"]["race_shape_v2_legacy_hv"]["decision_role"] == "rollback_comparator"
    assert second["summary"]["race_shape_legacy_unbounded"]["decision_role"] == "whole_field_robustness_rollback_comparator"
    assert second["summary"]["pre_race_draw_context_v2"]["decision_role"] == "all_turf_pre_race_draw_candidate"
    assert second["summary"]["pre_race_draw_context_v1_generic"]["decision_role"] == "rail_draw_v1_rollback_comparator"


def test_stopped_profile_keeps_old_rows_but_takes_no_new_race(tmp_path: Path) -> None:
    """D24（Kelvin 2026-12-29）：停收之後舊紀錄照留，唔再加新場次。"""
    meeting, ledger = _fixture(tmp_path), tmp_path / "ledger.json"
    rows = [row for row in monitor.update_ledger(meeting, ledger)["rows"] if row["profile"] == "weight_refit_t02"]
    old = {**rows[0], "profile": "incident_reliability", "key": "2026-09-09_ShaTin::1::incident_reliability"}
    ledger.write_text(json.dumps({"rows": [old]}), encoding="utf-8")
    output = monitor.update_ledger(meeting, ledger)
    assert [row for row in output["rows"] if row["profile"] == "incident_reliability"] == [old]
    assert output["summary"]["incident_reliability"]["status"] == "stopped"


def test_monitor_rejects_snapshot_tampering(tmp_path: Path) -> None:
    meeting = _fixture(tmp_path)
    logic = next((meeting / "Prediction_Snapshots").glob("*/Race_1_Logic.json"))
    logic.write_text(logic.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    from sealed_snapshot import SnapshotCorrupt
    with pytest.raises(SnapshotCorrupt, match="Race_1_Logic.json"):
        monitor.update_ledger(meeting, tmp_path / "ledger.json")


def test_whole_field_rollback_gate_requires_80_races_and_two_primary_wins() -> None:
    def row(*, gold: float, good: float) -> dict:
        return {
            "profile": "race_shape_legacy_unbounded",
            "mainline_picks": [1, 2], "candidate_picks": [2, 1],
            "profile_applied": True,
            "venue": "沙田",
            "surface": "草地",
            "baseline": {metric: 0.0 for metric in monitor.METRICS},
            "candidate": {metric: 0.0 for metric in monitor.METRICS},
            "delta": {
                **{metric: 0.0 for metric in monitor.METRICS},
                "gold": gold,
                "good": good,
            },
        }

    collecting = monitor.summarize([row(gold=1.0, good=0.0) for _ in range(79)])
    assert collecting["race_shape_legacy_unbounded"]["rollback_gate"]["status"] == "retain_experimental_live"

    ready = monitor.summarize(
        [row(gold=1.0, good=0.0), row(gold=1.0, good=0.0)]
        + [row(gold=0.0, good=0.0) for _ in range(78)]
    )
    profile = ready["race_shape_legacy_unbounded"]
    assert profile["status"] == "ready_for_locked_review"
    assert profile["rollback_gate"]["status"] == "recommend_rollback"
    assert profile["rollback_gate"]["automatic_activation"] is False


def _add_snapshot(meeting: Path, name: str, created_at: str) -> Path:
    """Copy the fixture snapshot under a new name / created_at."""
    source = next((meeting / "Prediction_Snapshots").glob("*/manifest.json")).parent
    target = meeting / "Prediction_Snapshots" / name
    target.mkdir()
    for path in source.iterdir():
        (target / path.name).write_bytes(path.read_bytes())
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    manifest["created_at"] = created_at
    (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return target


def _racecard(meeting: Path, hhmm: str) -> None:
    (meeting / "10-01 Race 1 排位表.md").write_text(f"# R1\n時間: {hhmm}\n", encoding="utf-8")


def test_monitor_grades_the_last_snapshot_before_first_post(tmp_path: Path) -> None:
    # Fixture snapshot 12:00 AEST = 10:00 HKT.  First post 18:40 HKT = 20:40 AEST.
    meeting = _fixture(tmp_path)
    _racecard(meeting, "18:40")
    evening = _add_snapshot(meeting, "20261001T203000+1000", "2026-10-01T20:30:00+10:00")
    _add_snapshot(meeting, "20261001T234800+1000", "2026-10-01T23:48:00+10:00")  # mid-card

    folder, manifest = monitor._prerace_snapshot(meeting)
    assert folder == evening
    rows = monitor.settle_meeting(meeting)
    assert {row["snapshot"] for row in rows} == {evening.name}


def test_monitor_refuses_when_every_snapshot_is_after_first_post(tmp_path: Path) -> None:
    meeting = _fixture(tmp_path)
    _racecard(meeting, "09:00")   # 09:00 HKT = 11:00 AEST, before the 12:00 snapshot
    with pytest.raises(RuntimeError, match="before first post"):
        monitor._prerace_snapshot(meeting)


def test_monitor_without_racecard_time_is_unverifiable(tmp_path: Path) -> None:
    meeting = _fixture(tmp_path)
    (meeting / "10-01 Race 1 排位表.md").unlink()
    _add_snapshot(meeting, "20261001T234800+1000", "2026-10-01T23:48:00+10:00")
    with pytest.raises(RuntimeError, match="無法核實"):
        monitor._prerace_snapshot(meeting)


def test_distance_v2_legacy_ledger_uses_the_same_paired_field_on_rerun(tmp_path):
    meeting = _fixture(tmp_path)
    path = tmp_path / "ledger.json"
    profile = "distance_suitability_v2"
    good = next(row for row in monitor.settle_meeting(meeting) if row["profile"] == profile)
    other = {**good, "meeting": "2026-09-09_ShaTin"}
    rows = [good]
    for i, picks in enumerate((good["candidate_picks"], good["candidate_picks"][:-1],
                               None, good["candidate_picks"] + [1]), 1):
        rows.append({**other, "key": f"{other['meeting']}::{i}::{profile}", "race_number": i,
                     "candidate_picks": picks})
    ledger = {"schema_version": 2, "rows": rows, "summary": {profile: {"active_races": 5}}}
    path.write_text(json.dumps(ledger))
    sys.path.insert(0, str(SCRIPTS.parents[1] / "hkjc_daily_auto"))
    import hkjc_forward_tracker as tracker
    assert tracker._ledger_summary(path)[profile]["active_races"] == 2
    for _ in range(2):
        out = monitor.update_ledger(meeting, path)
        assert out["summary"][profile]["active_races"] == 2
        assert tracker._ledger_summary(path)[profile]["races"] == 2


def test_rerun_drops_previous_distance_row_when_current_snapshot_cannot_pair(tmp_path):
    meeting, path = _fixture(tmp_path), tmp_path / "ledger.json"
    profile = "distance_suitability_v2"
    assert monitor.update_ledger(meeting, path)["summary"][profile]["active_races"] == 1
    later = _add_snapshot(meeting, "evening", "2026-10-01T17:30:00+08:00")
    logic_file = later / "Race_1_Logic.json"
    logic = json.loads(logic_file.read_bytes())
    logic["python_auto_shadow_verdicts"][profile]["ranking"].pop()
    logic_file.write_text(json.dumps(logic))
    manifest = json.loads((later / "manifest.json").read_bytes())
    manifest["files"][0].update(size=logic_file.stat().st_size, sha256=_digest(logic_file))
    (later / "manifest.json").write_text(json.dumps(manifest))
    for _ in range(2):
        out = monitor.update_ledger(meeting, path)
        assert out["summary"][profile]["active_races"] == 0
        assert out["summary"]["weight_refit_t02"]["active_races"] == 1


def test_partial_result_retry_keeps_pairs_from_same_snapshot(tmp_path):
    meeting, path = _fixture(tmp_path), tmp_path / "ledger.json"
    before = monitor.update_ledger(meeting, path)
    next(meeting.glob("*全日賽果.json")).write_text("{}")
    assert monitor.update_ledger(meeting, path) == before
