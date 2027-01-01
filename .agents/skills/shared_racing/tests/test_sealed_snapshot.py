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
@pytest.mark.parametrize('previous', [None, '{"status":"ok","a":1,"alpha":2,"gamma":3}', '{"status":"insufficient","alpha":null}', '{broken'])
def test_unusable_snapshot_reports_kept_previous_truthfully(tmp_path, monkeypatch, reason, previous):
    """覆核情境：首次安裝／舊參數遺失或壞咗，唔可以聲稱已保留上一份。"""
    import calibration_board as CB
    monkeypatch.setattr(MP, 'collect', lambda *args, **kwargs: ([], {reason: 1}))
    params = tmp_path / MP.OUTPUT_NAMES['hkjc']
    if previous is not None:
        params.write_text(previous)
    board = CB.build_board(['hkjc'], refit=('hkjc',), roots={'hkjc': tmp_path})
    domain = board['domains']['hkjc']
    assert domain['sources'] == {reason: 1}
    assert domain['params']['status'] == reason
    assert domain['params']['kept_previous'] is (previous == '{"status":"ok","a":1,"alpha":2,"gamma":3}')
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


def test_hkjc_selects_by_successful_deployment_before_first_post(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    early = _snapshot(meeting, "early", "2026-10-31T23:00:00+08:00")
    later = _snapshot(meeting, "later", "2026-11-01T12:30:00+08:00")
    attempts = tmp_path / "runs/hkjc/2026-11-01/prerace/slot"
    attempts.mkdir(parents=True)

    def attempt(number, snapshot, deployed, *, status="succeeded", venue="ShaTin", steps=True):
        source = {"status": status, "mode": "prerace", "exit_code": 0,
                  "meeting": "2026-11-01|" + venue, "snapshot": str(snapshot)}
        if steps:
            source["steps"] = [{"name": "deploy", "finished_at": deployed}]
        op = {"status": "succeeded", "at": "2026-11-01T13:05:00+08:00" if steps else deployed,
              "detail": {"exit_code": 0, "source_payload": source}}
        (attempts / f"attempt-{number}.json").write_text(json.dumps({
            "domain": "hkjc", "mode": "prerace", "state": "succeeded", "operations": [op]}))

    assert core.select_prerace_snapshot(meeting)[0] == later  # legacy fallback
    attempt(1, early, "2026-11-01T00:05:00Z", steps=False)
    attempt(2, later, "2026-11-01T12:50:00+08:00", status="partial")
    attempt(3, later, "2026-11-01T13:00:00+08:00")  # exact cutoff
    attempt(4, later, "2026-11-01T12:59:00+08:00", venue="HappyValley")
    attempt(5, later, "2026-11-01T12:58:00")  # no timezone
    assert core.select_prerace_snapshot(meeting)[0] == early
    assert core.select_prerace_snapshot(meeting, prefer_deployed=False)[0] == later
    attempt(6, later, "2026-11-01T12:59:45+08:00")  # successful retry
    assert core.select_prerace_snapshot(meeting)[0] == later
    attempt(7, early, "2026-11-01T04:59:55Z")  # redeployed the older snapshot last
    for _ in range(2):
        assert core.select_prerace_snapshot(meeting)[0] == early


def test_deployment_receipt_and_fallback_are_visible_in_the_reflector(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    results = next(meeting.glob("*全日賽果.json"))
    first = _snapshot(meeting, "first", "2026-11-01T09:00:00+08:00")
    latest = _snapshot(meeting, "latest", "2026-11-01T11:00:00+08:00")
    receipts = meeting / "Prediction_Deployments"
    receipts.mkdir()
    report = tmp_path / "report.md"
    monkeypatch.setattr(core, "_hkjc_record_rail_bias", lambda *_: None)
    monkeypatch.setattr(core, "_hkjc_dimension_attribution", lambda *a, **kw: [])

    def reflect():
        core.run_unified_reflector("hkjc", meeting_dir=meeting, results_file=results,
                                   report_path=report, skip_backtest=True)
        evaluated = json.loads((meeting / "evaluation_summary.json").read_bytes())["evaluated_version"]
        assert evaluated in report.read_text()
        return evaluated

    def receipt(name, snapshot, at):
        (receipts / name).write_text(json.dumps({
            "meeting": meeting.name, "snapshot": snapshot, "deployed_at": at}))

    (receipts / "damaged.json").write_text("{")
    v = reflect()
    assert latest.name in v and "未能核實賽前部署" in v
    receipt("one.json", str(first.relative_to(meeting)), "2026-11-01T12:05:00+08:00")
    v = reflect()
    assert first.name in v and "已核實賽前部署" in v and "12:05:00 HKT" in v
    receipt("direct.json", None, "2026-11-01T12:10:00+08:00")
    v = reflect()
    assert latest.name in v and "未能核實賽前部署" in v
    # No pre-post snapshot at all: preserve the existing current-directory report.
    (meeting / "11-01 Race 1 排位表.md").write_text("時間: 08:00\n")
    for p in first.glob("*.csv"):
        (meeting / p.name).write_bytes(p.read_bytes())
    assert "評緊目錄現行版本" in reflect()


@pytest.fixture
def au_history(tmp_path, monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    root = tmp_path / "races"
    m = root / "Archive" / "2026-11-01 Track"
    m.mkdir(parents=True)
    result = m / "Race_Results_Reflector.md"
    result.write_text("## Race 1\n" + "".join(f"第{i}名：#{i} 馬{i}\n" for i in range(1, 5)))
    snap = _snapshot(m, "a", "2026-11-01T09:00:00+11:00")
    calls = Mock(wraps=MP.collect_meeting)
    monkeypatch.setattr(MP, "collect_meeting", calls)
    return root, m, snap, result, calls


def test_au_history_reuse_cutoff_and_versions(au_history, monkeypatch):
    root, m, snap, result, calls = au_history
    want = MP.collect("au", root)
    calls.reset_mock()
    got = MP.collect("au", root, shared_au=True)
    assert got == want and got[0][0]["model_ids"] == {None}
    got[0][0]["rows"].clear()
    assert MP.collect("au", root, until=m.name[:10], shared_au=True) == ([], {})
    assert MP.collect("au", root, until="2026-11-02", shared_au=True, cache={}) == want
    assert calls.call_count == 1
    # Changing the reader's source, then crossing Sydney midnight, each
    # requires a fresh verification even with an unchanged race directory.
    reader = root / "reader.py"
    reader.write_text(Path(core.__file__).read_text())
    monkeypatch.setattr(core, "__file__", str(reader))
    assert MP.collect("au", root, shared_au=True) == want
    reader.write_text(reader.read_text() + "\n# new reader version")
    assert MP.collect("au", root, shared_au=True) == want
    monkeypatch.setattr(MP, "default_target", lambda platform: "2100-01-02")
    assert MP.collect("au", root, shared_au=True) == want
    assert calls.call_count == 4


def test_au_history_rechecks_result_path_size_and_time(au_history):
    import os
    root, m, snap, result, calls = au_history
    def collect():
        return MP.collect("au", root, shared_au=True)
    want = collect()
    st = result.stat()
    os.utime(result, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
    assert collect() == want and calls.call_count == 2
    result.write_text(result.read_text() + "\n")
    os.utime(result, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
    assert collect() == want and calls.call_count == 3
    preferred = m / "Race_Results_new.json"
    preferred.write_text("{}")
    assert collect() == ([], {"snapshot": 1})
    preferred.unlink()
    result.unlink()
    assert collect() == ([], {"no_results": 1})
    result.write_text("## Race 1\n第1名：#1 馬1\n第2名：#2 馬2\n")
    assert len(collect()[0][0]["rows"]) == 2


def test_au_history_snapshot_candidates_and_corruption(au_history, capsys):
    root, m, snap, result, calls = au_history
    want = MP.collect("au", root, shared_au=True)
    # Exactly at the cutoff never displaces the eligible snapshot.
    newer = _snapshot(m, "b", "2026-11-01T11:30:00+11:00", ability=100)
    assert MP.collect("au", root, shared_au=True) == want and calls.call_count == 2
    manifest = newer / "manifest.json"
    manifest.write_text(manifest.read_text().replace("11:30:00", "11:29:59"))
    assert MP.collect("au", root, shared_au=True)[0][0]["rows"][0]["ability"] == 99
    _edit(snap / "Race_1_Logic.json")
    (newer / "Race_1_Logic.json").unlink()
    assert MP.collect("au", root, shared_au=True) == ([], {"corrupt": 1})
    assert "Race_1_Logic.json" in capsys.readouterr().err
    with pytest.raises(MP.SnapshotCorrupt):
        MP.collect("au", root, shared_au=True, cache={}, fail_offline=True)


def test_au_history_warns_and_recovers_bad_cache(au_history, tmp_path, capsys):
    root, m, snap, result, calls = au_history
    want = MP.collect("au", root, shared_au=True)
    path, = (tmp_path / "control").rglob("*.cache")
    data = path.read_bytes()
    assert b"79.0" in data
    for damage in (data.replace(b"79.0", b"19.0"), b"{"):
        path.write_bytes(damage)
        assert MP.collect("au", root, shared_au=True) == want
        assert str(path) in capsys.readouterr().err
        assert MP.collect("au", root, shared_au=True) == want
    assert calls.call_count == 3


def test_au_history_offload_move_loss_and_recovery(au_history, tmp_path, monkeypatch):
    import wongchoi_paths
    root, m, snap, result, calls = au_history
    want = MP.collect("au", root, shared_au=True)
    archive = tmp_path / "archive"
    moved = archive / "au" / m.name
    moved.parent.mkdir(parents=True)
    snap.parent.rename(moved)
    monkeypatch.setattr(wongchoi_paths, "SNAPSHOT_ARCHIVE_ROOT", archive)
    (m / "Prediction_Snapshots.offloaded.json").write_text(json.dumps({"archive_relpath": "au/" + m.name}))
    restored = MP.collect("au", root, shared_au=True)
    assert restored[0][0]["rows"] == want[0][0]["rows"]
    assert restored[0][0]["snapshot_path"] == str((moved / "a").resolve())
    moved.rename(archive / "unmounted")
    with pytest.raises(MP.SnapshotArchiveOffline):
        MP.collect("au", root, shared_au=True, fail_offline=True)
    (archive / "unmounted").rename(moved)
    assert MP.collect("au", root, shared_au=True, fail_offline=True) == restored


def test_au_history_changes_during_collection_are_retried(au_history, monkeypatch):
    root, m, snap, result, calls = au_history
    def replace_once(*args):
        got = calls(*args)
        if calls.call_count == 1:
            result.write_text("## Race 1\n第1名：#1 馬1\n第2名：#2 馬2\n")
        return got
    monkeypatch.setattr(MP, "collect_meeting", replace_once)
    fresh = MP.collect("au", root, shared_au=True)
    assert len(fresh[0][0]["rows"]) == 2
    assert MP.collect("au", root, shared_au=True) == fresh and calls.call_count == 2


def test_au_history_excluded_meeting_does_not_probe_bad_marker(au_history, monkeypatch):
    import live_record_exclusions as exclusions
    root, m, snap, result, calls = au_history
    MP.collect("au", root, shared_au=True)
    monkeypatch.setattr(exclusions, "is_excluded", lambda platform, name: name == m.name)
    (m / "Prediction_Snapshots.offloaded.json").symlink_to(result)
    assert MP.collect("au", root, shared_au=True, fail_offline=True) == ([], {"excluded": 1})


def test_au_history_cache_storage_failure_uses_fresh_read_once(au_history, monkeypatch, capsys):
    import ledger_io
    root, m, snap, result, calls = au_history
    want = MP.collect("au", root)
    calls.reset_mock()
    def disk_full(path, text):
        raise OSError("disk full")
    monkeypatch.setattr(ledger_io, "atomic_write_text", disk_full)
    assert MP.collect("au", root, shared_au=True) == want
    assert calls.call_count == 1 and "disk full" in capsys.readouterr().err


def test_au_history_concurrent_readers_share_first_collection(au_history):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    root, m, snap, result, calls = au_history
    start = Barrier(2)
    def collect(_):
        start.wait(timeout=10)
        return MP.collect("au", root, shared_au=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(collect, (1, 2))
    assert a == b and a[0] and calls.call_count == 1


def test_three_nightly_entry_points_share_verified_au_rows(au_history, tmp_path):
    import au_benter_stage2
    import calibration_board
    import post_review

    root, m, snap, result, calls = au_history
    board = calibration_board.build_board(["au"], roots={"au": root})
    assert board["domains"]["au"]["sources"] == {"snapshot": 1}
    review = post_review.build("au", m.name[:10], root)
    assert review["sources"] == {"snapshot": 1}
    stage = au_benter_stage2.run_day("2026-11-02", data_root=root, output_root=tmp_path / "paper",
                                     log_root=tmp_path, history_cache={})
    assert stage["status"] == "ok"
    assert calls.call_count == 1


def test_au_backfill_memory_uses_same_strong_key(au_history):
    root, m, snap, result, calls = au_history
    memory = {}
    rows, _ = MP.collect("au", root, cache=memory, shared_au=True)
    assert str(m) in memory
    rows[0]["rows"].clear()
    assert MP.collect("au", root, cache=memory, shared_au=True)[0][0]["rows"]
    _edit(snap / "Race_1_Logic.json")
    with pytest.raises(MP.SnapshotCorrupt):
        MP.collect("au", root, cache=memory, shared_au=True, fail_offline=True)
    assert calls.call_count == 2
