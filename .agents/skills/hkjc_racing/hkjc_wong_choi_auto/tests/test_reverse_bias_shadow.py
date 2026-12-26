import importlib.util
import json
import pytest
from datetime import datetime, timezone
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "hkjc_reverse_bias_shadow.py"
SPEC = importlib.util.spec_from_file_location("hkjc_reverse_bias_shadow", SCRIPT)
shadow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(shadow)


@pytest.fixture(autouse=True)
def future_starts(monkeypatch):
    monkeypatch.setattr(shadow, '_race_starts', lambda _: {
        n: datetime(2099, 1, 1, tzinfo=timezone.utc) for n in range(1, 5)
    })


def _logic(race_no: int) -> dict:
    horses = {}
    for horse_no in range(1, 9):
        horses[str(horse_no)] = {
            "horse_name": f"馬{horse_no}",
            "barrier": horse_no,
            "python_auto": {
                "rank": horse_no,
                "ability_score": 80.0 - horse_no,
            },
        }
    return {
        "race_analysis": {
            "race_number": race_no,
            "venue": "跑馬地",
            "track": "Turf",
        },
        "horses": horses,
    }


def _race(race_no: int, top3: tuple[int, int, int]) -> dict:
    finish_order = list(top3) + [horse for horse in range(1, 9) if horse not in top3]
    rows = []
    for position, horse_no in enumerate(finish_order, start=1):
        rows.append(
            {
                "pos": str(position),
                "horse_no": str(horse_no),
                "horse_name": f"馬{horse_no}(K{horse_no:03d})",
                "draw": str(horse_no),
                "running_positions": f"{horse_no} {horse_no} {position}",
                "win_odds": "99",
            }
        )
    return {"racedate": "2026-10-07", "race_no": race_no, "results": rows}


def _meeting(tmp_path: Path) -> Path:
    meeting = tmp_path / "2026-10-07_HappyValley"
    meeting.mkdir()
    for race_no in range(1, 5):
        (meeting / f"Race_{race_no}_Logic.json").write_text(
            json.dumps(_logic(race_no), ensure_ascii=False), encoding="utf-8"
        )
    return meeting


def test_reverse_bias_snapshot_is_immutable_and_mainline_noop(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path)
    results = tmp_path / "partial.json"
    results.write_text(
        json.dumps(
            {"1": _race(1, (8, 7, 6)), "2": _race(2, (8, 7, 6))},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    before = {
        path.name: path.read_bytes() for path in meeting.glob("Race_*_Logic.json")
    }

    snapshot = shadow.build_snapshot(meeting, results)
    assert snapshot["completed_prefix"] == [1, 2]
    assert [target["race_number"] for target in snapshot["targets"]] == [3, 4]
    for target in snapshot["targets"]:
        assert target["bias"]["status"] == "reverse_bias"
        assert target["baseline_top4"] == [1, 2, 3, 4]
        assert target["shadow_top4"] == [1, 2, 3, 6]
        assert target["alternate"]["horse_number"] == 6
        assert target["candidate_applied"] is True
        assert target["live_score_changed"] is False
        assert [
            row["race_number"] for row in target["bias"]["source_observations"]
        ] == [1, 2]
    assert snapshot["contract"]["draw_is_only_a_proxy_for_lane"] is True
    assert snapshot["contract"]["actual_lane_observed"] is False
    assert "odds" not in json.dumps(snapshot).lower()

    snapshot_dir = tmp_path / "snapshots"
    path, created = shadow.persist_snapshot(snapshot, snapshot_dir)
    assert created is True and path is not None
    reused, created_again = shadow.persist_snapshot(snapshot, snapshot_dir)
    assert reused == path and created_again is False
    assert before == {
        path.name: path.read_bytes() for path in meeting.glob("Race_*_Logic.json")
    }


def test_less_than_two_prior_races_cannot_create_candidate(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path)
    results = tmp_path / "partial.json"
    results.write_text(
        json.dumps({"1": _race(1, (8, 7, 6))}, ensure_ascii=False),
        encoding="utf-8",
    )
    snapshot = shadow.build_snapshot(meeting, results)
    assert snapshot["completed_prefix"] == [1]
    assert snapshot["targets"] == []
    path, created = shadow.persist_snapshot(snapshot, tmp_path / "snapshots")
    assert path is None and created is False


def test_settlement_uses_latest_pre_target_shadow_and_updates_ledger(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path)
    partial = tmp_path / "partial.json"
    partial.write_text(
        json.dumps(
            {"1": _race(1, (8, 7, 6)), "2": _race(2, (8, 7, 6))},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    snapshot = shadow.build_snapshot(meeting, partial)
    snapshot_dir = tmp_path / "snapshots"
    shadow.persist_snapshot(snapshot, snapshot_dir)

    full = tmp_path / "full.json"
    full.write_text(
        json.dumps(
            {
                "1": _race(1, (8, 7, 6)),
                "2": _race(2, (8, 7, 6)),
                "3": _race(3, (1, 2, 6)),
                "4": _race(4, (1, 2, 6)),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    report = shadow.settle(meeting, full, snapshot_dir)
    assert len(report["active_records"]) == 2
    for record in report["active_records"]:
        assert record["baseline"]["gold"] == 0.0
        assert record["candidate"]["gold"] == 1.0

    ledger_path = tmp_path / "ledger.json"
    ledger = shadow.update_ledger(ledger_path, report)
    assert ledger["summary"]["active_races"] == 2
    assert ledger["summary"]["baseline_gold_rate"] == 0.0
    assert ledger["summary"]["candidate_gold_rate"] == 1.0
    assert ledger["summary"]["status"] == "collecting"
    assert ledger["summary"]["auto_promotion"] is False


def test_cancelled_race_is_skipped_and_later_finished_races_are_not_targets():
    """2026-11-14 沙田 R6 取消：已跑完嘅 R7 唔可以變返「未跑目標」，取消場唔係終點。"""
    logic = {r: {} for r in range(1, 10)}
    results = {r: {} for r in (1, 2, 3, 4, 5, 7)}
    prefix = shadow.completed_prefix(results, logic)
    assert prefix == [1, 2, 3, 4, 5, 7] and shadow.last_completed(prefix) == 7


def test_find_results_matches_formal_resolver(tmp_path):
    import os
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'hkjc_daily_auto' / 'tests'))
    from verified_fixture import official_meeting
    meeting = tmp_path / '2026-12-26_ShaTin'
    correct = official_meeting(meeting, {1: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 2, 3)]},
                               name='2026-12-26_ShaTin_全日賽果.json')
    wrong = meeting / 'full_day_results.json'
    wrong.write_text('{"1":{"racedate":"2026-12-20"}}')
    os.utime(wrong, (correct.stat().st_mtime + 10, correct.stat().st_mtime + 10))
    assert shadow._find_results(meeting) == correct


def test_explicit_results_date_mismatch_rejected(tmp_path):
    import pytest
    meeting = _meeting(tmp_path)
    results = tmp_path / 'full.json'
    results.write_text(json.dumps({'1': {**_race(1, (1, 2, 3)), 'racedate': '2026-10-06'}}))
    with pytest.raises(RuntimeError, match='日期'):
        shadow.settle(meeting, results, tmp_path / 'snapshots')


def test_late_snapshot_not_settled(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    meeting = _meeting(tmp_path)
    results = tmp_path / 'full.json'
    results.write_text(json.dumps({'3': _race(3, (1, 2, 3))}))
    snapshots = tmp_path / 'snapshots'
    snapshots.mkdir()
    (snapshots / 'reverse_bias_after_R2_test.json').write_text(json.dumps({
        'contract_version': shadow.CONTRACT_VERSION, 'snapshot_id': 'late',
        'created_at': '2026-10-08T00:00:00+00:00', 'completed_prefix': [1, 2],
        'targets': [{'race_number': 3, 'candidate_applied': True}]}))
    monkeypatch.setattr(shadow, '_race_starts', lambda _: {3: datetime(2026, 10, 7, tzinfo=timezone.utc)}, raising=False)
    assert not shadow.settle(meeting, results, snapshots)['active_records']


def test_started_races_are_not_snapshot_targets(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    results = tmp_path / 'partial.json'
    results.write_text(json.dumps({'1': _race(1, (8, 7, 6)), '2': _race(2, (8, 7, 6))}))
    monkeypatch.setattr(shadow, '_race_starts', lambda _: {n: datetime(2000, 1, 1, tzinfo=timezone.utc) for n in range(1, 5)})
    assert shadow.build_snapshot(meeting, results)['targets'] == []


def test_snapshot_rejects_wrong_date(tmp_path):
    meeting = _meeting(tmp_path)
    results = tmp_path / 'partial.json'
    results.write_text(json.dumps({'1': {**_race(1, (1, 2, 3)), 'racedate': '2026-10-06'}}))
    with pytest.raises(RuntimeError, match='日期'):
        shadow.build_snapshot(meeting, results)


def test_settlement_missing_start_preserves_ledger(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    results = tmp_path / 'full.json'
    results.write_text(json.dumps({'3': _race(3, (1, 2, 3))}))
    snapshots = tmp_path / 'snapshots'
    snapshots.mkdir()
    (snapshots / 'reverse_bias_after_R2_test.json').write_text(json.dumps({
        'meeting': meeting.name, 'contract_version': shadow.CONTRACT_VERSION,
        'snapshot_id': 's', 'created_at': '2026-10-07T00:00:00+00:00',
        'completed_prefix': [1, 2], 'targets': [{'race_number': 3, 'candidate_applied': True}]}))
    monkeypatch.setattr(shadow, '_race_starts', lambda _: {})
    with pytest.raises(RuntimeError, match='時間'):
        shadow.settle(meeting, results, snapshots)


def test_settlement_rejects_snapshot_other_meeting(tmp_path):
    meeting = _meeting(tmp_path)
    results = tmp_path / 'full.json'
    results.write_text(json.dumps({'3': _race(3, (1, 2, 3))}))
    snapshots = tmp_path / 'snapshots'
    snapshots.mkdir()
    (snapshots / 'reverse_bias_after_R2_test.json').write_text(json.dumps({
        'meeting': '2026-10-04_ShaTin', 'contract_version': shadow.CONTRACT_VERSION,
        'snapshot_id': 's', 'created_at': '2026-10-07T00:00:00+00:00',
        'completed_prefix': [1, 2], 'targets': [{'race_number': 3, 'candidate_applied': True}]}))
    assert not shadow.settle(meeting, results, snapshots)['active_records']


def test_result_lookup_uses_official_database_when_local_missing(tmp_path):
    # 夾具改用官方格式（排位表＋自帶日期場地）；資料庫放喺統一入口預設搵嘅位置。
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'hkjc_daily_auto' / 'tests'))
    from verified_fixture import official_meeting
    meeting = tmp_path / '2026-12-23_ShaTin'
    source = official_meeting(meeting, {1: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 2, 3)]},
                              name='2026-12-23_ShaTin_全日賽果.json')
    raw = source.read_bytes()
    source.unlink()
    result = tmp_path / 'HKJC_Race_Results_Database' / 'hkjc results 2026 27' / '2026-12-23' / 'full_day_results.json'
    result.parent.mkdir(parents=True)
    result.write_bytes(raw)
    assert shadow._find_results(meeting) == result
    local = meeting / 'full_day_results.json'
    local.write_bytes(raw)
    assert shadow._find_results(meeting) == local
    local.unlink()
    result.unlink()
    assert shadow._find_results(meeting) is None
