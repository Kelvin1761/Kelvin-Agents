"""封存快照：校準、覆盤都只可以食核實過嘅 bytes；壞咗要獨立報錯，唔准靜靜用舊版。"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHARED / "scripts"))
sys.path.insert(0, str(SHARED / "race_reflector" / "scripts"))

sys.path.insert(0, str(SHARED.parent / "hkjc_racing" / "hkjc_daily_auto" / "tests"))
import model_probability as MP  # noqa: E402
import unified_reflector_core as core  # noqa: E402
from verified_fixture import official_meeting  # noqa: E402

SHA = lambda raw: hashlib.sha256(raw).hexdigest()  # noqa: E731


def _meeting(tmp_path):
    meeting = tmp_path / "2026-11-01_ShaTin"
    official_meeting(meeting, {1: [{"pos": str(i), "horse_no": i, "horse_name": f"馬{i}", "win_odds": 3.0}
                                   for i in range(1, 5)]}, name="11-01 全日賽果.json")
    card = meeting / "11-01 Race 1 排位表.md"
    card.write_text("時間: 13:00\n" + card.read_text(encoding="utf-8"), encoding="utf-8")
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


@pytest.mark.parametrize("entry", ["model_probability", "calibration_board"])
def test_offline_archive_keeps_previous_calibration(tmp_path, monkeypatch, capsys, entry):
    import calibration_board as CB
    meeting = _meeting(tmp_path)
    (meeting / "Prediction_Snapshots.offloaded.json").write_text('{"archive_relpath": "hkjc/x"}')
    monkeypatch.setattr("wongchoi_paths.SNAPSHOT_ARCHIVE_ROOT", tmp_path / "unplugged")
    params = tmp_path / MP.OUTPUT_NAMES["hkjc"]
    params.write_text('{"status": "ok", "a": 1.0}')
    if entry == "model_probability":
        rc = MP.main(["--platform", "hkjc", "--data-root", str(tmp_path), "--target-date", "2026-11-02"])
    else:
        monkeypatch.setattr(MP, "default_root", lambda platform: tmp_path)
        board = tmp_path / "board.json"
        rc = CB.main(["--domains", "hkjc", "--refit", "hkjc", "--output", str(board)])
        shown = json.loads(board.read_text())["domains"]["hkjc"]                 # 只讀板照出
        assert shown["sources"] == {"offline": 1} and shown["params"]["status"] == "offline"
    assert rc == 1
    assert "離線" in capsys.readouterr().err
    assert params.read_text() == '{"status": "ok", "a": 1.0}'


def test_deleted_sealed_scope_cannot_be_selected_as_full_day(tmp_path):
    meeting = _meeting(tmp_path)
    _snapshot(meeting, 'a', '2026-11-01T08:00:00+08:00')
    newest = _snapshot(meeting, 'b', '2026-11-01T09:00:00+08:00')
    scope = newest / 'Race_Snapshot_Scope.json'
    scope.write_text('{"scope":"per_race"}')
    manifest_path = newest / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files'].append({'name': scope.name, 'bytes': scope.stat().st_size, 'sha256': SHA(scope.read_bytes())})
    manifest_path.write_text(json.dumps(manifest))
    scope.unlink()
    with pytest.raises(core.SnapshotCorrupt):
        core.select_prerace_snapshot(meeting)


def test_empty_formal_manifest_is_corrupt(tmp_path):
    from sealed_snapshot import SealedSnapshot, SnapshotCorrupt
    (tmp_path / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True, 'files': []}))
    with pytest.raises(SnapshotCorrupt):
        SealedSnapshot(tmp_path)


@pytest.mark.parametrize('entry', ['model_probability', 'calibration_board'])
def test_corrupt_snapshot_keeps_previous_calibration(tmp_path, monkeypatch, entry):
    import calibration_board as CB
    meeting = _meeting(tmp_path)
    folder = _snapshot(meeting, 'a', '2026-11-01T09:00:00+08:00')
    _edit(folder / 'Race_1_Logic.json')
    params = tmp_path / MP.OUTPUT_NAMES['hkjc']
    params.write_text('{"status":"ok","a":1}')
    if entry == 'model_probability':
        rc = MP.main(['--platform', 'hkjc', '--data-root', str(tmp_path), '--target-date', '2026-11-02'])
    else:
        monkeypatch.setattr(MP, 'default_root', lambda platform: tmp_path)
        rc = CB.main(['--domains', 'hkjc', '--refit', 'hkjc', '--output', str(tmp_path / 'board.json')])
    assert rc == 1
    assert params.read_text() == '{"status":"ok","a":1}'


def test_strict_collection_rejects_corrupt_even_with_valid_meetings(tmp_path, monkeypatch):
    monkeypatch.setattr(MP, 'meeting_list', lambda *args: [tmp_path / 'good', tmp_path / 'bad'])
    monkeypatch.setattr(MP, 'collect_meeting', lambda platform, meeting, core: ([{'race': 1}], 'snapshot') if meeting.name == 'good' else ([], 'corrupt'))
    with pytest.raises(MP.SnapshotCorrupt):
        MP.collect('au', tmp_path, fail_offline=True)
    assert MP.collect('au', tmp_path)[1] == {'snapshot': 1, 'corrupt': 1}


@pytest.mark.parametrize('reason', ['corrupt', 'offline'])
@pytest.mark.parametrize('previous', [None, '{"status":"ok","a":1}', '{broken'])
def test_unusable_snapshot_reports_kept_previous_truthfully(tmp_path, monkeypatch, reason, previous):
    """覆核情境：首次安裝／舊參數遺失或壞咗，唔可以聲稱已保留上一份。"""
    import calibration_board as CB
    monkeypatch.setattr(MP, 'collect', lambda *args: ([], {reason: 1}))
    params = tmp_path / MP.OUTPUT_NAMES['hkjc']
    if previous is not None:
        params.write_text(previous)
    board = CB.build_board(['hkjc'], refit=('hkjc',), roots={'hkjc': tmp_path})
    domain = board['domains']['hkjc']
    assert domain['sources'] == {reason: 1}
    assert domain['params']['status'] == reason
    assert domain['params']['kept_previous'] is (previous == '{"status":"ok","a":1}')
    assert (params.read_text() if params.exists() else None) == previous


def test_model_probability_cli_does_not_claim_missing_previous(tmp_path, capsys):
    meeting = _meeting(tmp_path)
    folder = _snapshot(meeting, 'a', '2026-11-01T09:00:00+08:00')
    _edit(folder / 'Race_1_Logic.json')
    rc = MP.main(['--platform', 'hkjc', '--data-root', str(tmp_path), '--target-date', '2026-11-02'])
    assert rc == 1
    assert not (tmp_path / MP.OUTPUT_NAMES['hkjc']).exists()
    err = capsys.readouterr().err
    assert '保留上一份' not in err and '冇可用嘅上一份' in err


def test_au_calibration_uses_one_manifest_instance(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    snapshot = _snapshot(meeting, 'a', '2026-11-01T09:00:00+08:00')
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *args: meeting / '11-01 全日賽果.json')
    monkeypatch.setattr(core, 'select_prerace_snapshot', lambda *args: (snapshot, None, object()))
    monkeypatch.setattr(core, 'load_structured_results', lambda *args, **_: {1: {'results': [
        {'horse_no': i, 'placing': i} for i in range(1, 5)]}})
    original = core.load_prediction_rows
    seen = []
    def inspect(directory, platform, *, sealed=None):
        seen.append(sealed)
        return original(directory, platform, sealed=sealed)
    monkeypatch.setattr(core, 'load_prediction_rows', inspect)
    races, source = MP.collect_meeting('au', meeting, core)
    assert source == 'snapshot' and races and seen[0] is not None
    assert races[0]['snapshot_manifest_sha256'] == seen[0].manifest_sha256


def test_hkjc_calibration_rejects_missing_sealed_csv(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    snapshot = _snapshot(meeting, 'a', '2026-11-01T09:00:00+08:00')
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *args: meeting / '11-01 全日賽果.json')
    monkeypatch.setattr(core, 'select_prerace_snapshot', lambda *args: (snapshot, None, object()))
    monkeypatch.setattr(core, 'load_structured_results', lambda *args, **_: {1: {'results': [
        {'horse_no': i, 'placing': i} for i in range(1, 5)]}})
    next(snapshot.glob('*Auto_Scoring.csv')).unlink()
    assert MP.collect_meeting('hkjc', meeting, core)[1] == 'corrupt'

@pytest.mark.parametrize('damage', ['deleted', 'edited'])
def test_au_calibration_rejects_damaged_per_race_csv_even_with_full_day(tmp_path, monkeypatch, damage):
    meeting = _meeting(tmp_path)
    snapshot = _snapshot(meeting, 'a', '2026-11-01T09:00:00+08:00')
    full = snapshot / 'Meeting_Auto_Scoring.csv'
    full.write_bytes((snapshot / 'Race_1_Auto_Scoring.csv').read_bytes())
    manifest_path = snapshot / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files'].append({'name': full.name, 'bytes': full.stat().st_size, 'sha256': SHA(full.read_bytes())})
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *args: meeting / '11-01 全日賽果.json')
    monkeypatch.setattr(core, 'select_prerace_snapshot', lambda *args: (snapshot, None, object()))
    monkeypatch.setattr(core, 'load_structured_results', lambda *args, **_: {1: {'results': [{'horse_no': i, 'placing': i} for i in range(1, 5)]}})
    assert MP.collect_meeting('au', meeting, core)[1] == 'snapshot'
    path = snapshot / 'Race_1_Auto_Scoring.csv'
    path.unlink() if damage == 'deleted' else _edit(path)
    assert MP.collect_meeting('au', meeting, core)[1] == 'corrupt'


def test_selector_rejects_missing_required_logic_in_latest_snapshot(tmp_path):
    meeting = _meeting(tmp_path)
    _snapshot(meeting, 'a', '2026-11-01T08:00:00+08:00')
    newest = _snapshot(meeting, 'b', '2026-11-01T09:00:00+08:00')
    (newest / 'Race_1_Logic.json').unlink()
    with pytest.raises(core.SnapshotCorrupt):
        core.select_prerace_snapshot(meeting, required_glob='Race_*_Logic.json')
