"""封存快照：校準、覆盤都只可以食核實過嘅 bytes；壞咗要獨立報錯，唔准靜靜用舊版。"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHARED / "scripts"))
sys.path.insert(0, str(SHARED / "race_reflector" / "scripts"))

import model_probability as MP  # noqa: E402
import unified_reflector_core as core  # noqa: E402

SHA = lambda raw: hashlib.sha256(raw).hexdigest()  # noqa: E731


def _meeting(tmp_path):
    meeting = tmp_path / "2026-11-01_ShaTin"
    meeting.mkdir()
    (meeting / "11-01 Race 1 排位表.md").write_text("時間: 13:00\n", encoding="utf-8")
    (meeting / "11-01 全日賽果.json").write_text(json.dumps({"1": {"venue": "ST", "results": [
        {"pos": str(i), "horse_no": i, "horse_name": f"馬{i}", "win_odds": 3.0} for i in range(1, 5)]}}), encoding="utf-8")
    return meeting


def _snapshot(meeting, name, created, *, sealed=True, ability=80.0):
    folder = meeting / "Prediction_Snapshots" / name
    folder.mkdir(parents=True)
    (folder / "Race_1_Logic.json").write_text(json.dumps({"horses": {str(i): {
        "horse_name": f"馬{i}", "python_auto": {"ability_score_raw": ability - i, "scoring_contract_id": "M"}}
        for i in range(1, 5)}}), encoding="utf-8")
    (folder / "Race_1_Auto_Scoring.csv").write_text(
        "race_number,horse_number,horse_name,rank,ability_score\n"
        + "".join(f"1,{i},馬{i},{i},{ability - i}\n" for i in range(1, 5)), encoding="utf-8")
    manifest = {"created_at": created}
    if sealed:
        manifest["files"] = [{"name": p.name, "bytes": p.stat().st_size, "sha256": SHA(p.read_bytes())}
                             for p in sorted(folder.iterdir())]
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


def _edit(path):
    path.write_text(path.read_text(encoding="utf-8").replace("79.0", "30.0"), encoding="utf-8")


@pytest.mark.parametrize("sealed", [True, False])
def test_good_and_unsealed_snapshots_still_feed_calibration(tmp_path, sealed):
    meeting = _meeting(tmp_path)
    folder = _snapshot(meeting, "a", "2026-11-01T09:00:00+08:00", sealed=sealed)
    races, source = MP.collect_meeting("hkjc", meeting)
    assert source == "snapshot"
    assert [r["ability"] for r in races[0]["rows"]] == [79.0, 78.0, 77.0, 76.0]
    assert races[0]["snapshot_verified"] is sealed
    assert races[0]["snapshot_manifest_sha256"] == SHA((folder / "manifest.json").read_bytes())
    assert core.load_prediction_rows(folder, "hkjc")[1][0]["composite_score"] == 79.0


@pytest.mark.parametrize("damage", ["edited", "deleted", "manifest"])
def test_corrupt_latest_snapshot_is_reported_not_replaced_by_older(tmp_path, capsys, damage):
    meeting = _meeting(tmp_path)
    _snapshot(meeting, "a", "2026-11-01T08:00:00+08:00", ability=60.0)
    newest = _snapshot(meeting, "b", "2026-11-01T09:00:00+08:00")
    if damage == "edited":
        _edit(newest / "Race_1_Logic.json")
    elif damage == "deleted":
        (newest / "Race_1_Logic.json").unlink()
    else:
        (newest / "manifest.json").write_text("{")
    assert MP.collect_meeting("hkjc", meeting) == ([], "corrupt")
    assert "壞咗" in capsys.readouterr().err


@pytest.mark.parametrize("damage", ["edited", "deleted"])
def test_scoring_csv_parsing_uses_verified_bytes(tmp_path, damage):
    folder = _snapshot(_meeting(tmp_path), "a", "2026-11-01T09:00:00+08:00")
    path = folder / "Race_1_Auto_Scoring.csv"
    _edit(path) if damage == "edited" else path.unlink()
    with pytest.raises(RuntimeError, match="Race_1_Auto_Scoring.csv"):
        core.load_prediction_rows(folder, "hkjc")
