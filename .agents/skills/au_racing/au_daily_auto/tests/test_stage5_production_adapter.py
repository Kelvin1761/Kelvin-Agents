from __future__ import annotations
from zoneinfo import ZoneInfo

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import au_daily_schedule as schedule  # noqa: E402
import au_race_versions  # noqa: E402


EVENT = "2026-09-19 Test Race 1-1"


@pytest.fixture(autouse=True)
def isolate_shadow_index(tmp_path, monkeypatch):
    monkeypatch.setattr(au_race_versions, "INDEX_PATH", tmp_path / "versions.sqlite")


def _runlog(tmp_path: Path) -> schedule.RunLog:
    return schedule.RunLog("test", date(2026, 9, 19), tmp_path / "run.json", notify=False)


def _prediction_meeting(tmp_path: Path, *, with_analysis_odds: bool = True) -> Path:
    folder = tmp_path / EVENT
    folder.mkdir()
    for kind in ("Racecard", "Formguide", "Facts"):
        (folder / f"09-19 Race 1 {kind}.md").write_text(
            f"# Race 1 {kind}\nHorse 7 Fast Horse\n", encoding="utf-8"
        )
    (folder / "Race_1_Logic.json").write_text(
        json.dumps({
            "race_analysis": {"race_number": 1},
            "horses": {"7": {"horse_name": "Fast Horse", "python_auto": {
                "score_provenance": {"form_score": "recent_form+class_weighted"},
            }}},
        }) + "\n",
        encoding="utf-8",
    )
    (folder / "Race_1_Auto_Analysis.md").write_text("# Analysis\n", encoding="utf-8")
    (folder / "Race_1_Auto_Scoring.csv").write_text(
        "race_number,rank,horse_number,horse_name,grade\n1,1,7,Fast Horse,B+\n",
        encoding="utf-8",
    )
    (folder / "Meeting_Auto_Scoring.csv").write_text(
        "race_number,rank,horse_number,horse_name,grade\n1,1,7,Fast Horse,B+\n",
        encoding="utf-8",
    )
    odds = {
        "1": {
            "2026-09-18T23:50:00+10:00|morning-refresh": {"7": ["3.0", "1.5"]},
        }
    }
    if with_analysis_odds:
        odds["1"]["2026-09-18T22:00:00+10:00|analysis"] = {"7": ["4.2", "1.9"]}
    (folder / "odds_history.json").write_text(json.dumps(odds) + "\n", encoding="utf-8")
    return folder


def test_prediction_adapter_hash_pins_inputs_projection_and_analysis_odds(
    tmp_path: Path, monkeypatch,
) -> None:
    folder = _prediction_meeting(tmp_path)
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    with (
        mock.patch.object(
            schedule,
            "record_prediction_decision_if_configured",
            return_value={"status": "appended", "prediction_id": "prediction"},
        ),
    ):
        assert schedule.step_prediction_evidence(_runlog(tmp_path), [folder]) is True

    snapshots = list((folder / "_prediction_snapshots").glob("*/manifest.json"))
    assert len(snapshots) == 1
    manifest = json.loads(snapshots[0].read_text(encoding="utf-8"))
    names = {item["name"] for item in manifest["files"]}
    assert {
        "09-19 Race 1 Racecard.md",
        "09-19 Race 1 Formguide.md",
        "09-19 Race 1 Facts.md",
        "Race_1_Logic.json",
        "odds_history.json",
        "AU_Research_Feature_Provenance.json",
    }.issubset(names)
    projection = json.loads(
        (snapshots[0].parent / "AU_Research_Feature_Provenance.json").read_text(
            encoding="utf-8"
        )
    )
    assert projection["market"]["status"] == "complete"
    assert projection["market"]["earliest_analysis"]["1"]["prices"] == {
        "7": ["4.2", "1.9"]
    }
    assert datetime.fromisoformat(projection["captured_at"]).astimezone(timezone.utc) == (
        datetime.fromisoformat(manifest["created_at"]).astimezone(timezone.utc)
    )


def test_prediction_adapter_records_missing_analysis_without_substituting_morning_odds(
    tmp_path: Path, monkeypatch,
) -> None:
    folder = _prediction_meeting(tmp_path, with_analysis_odds=False)
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    with (
        mock.patch.object(
            schedule,
            "record_prediction_decision_if_configured",
            return_value={"status": "appended", "prediction_id": "prediction"},
        ) as record,
    ):
        assert schedule.step_prediction_evidence(_runlog(tmp_path), [folder]) is True
    manifest_path = next((folder / "_prediction_snapshots").glob("*/manifest.json"))
    projection = json.loads(
        (manifest_path.parent / "AU_Research_Feature_Provenance.json").read_text(
            encoding="utf-8"
        )
    )
    assert projection["market"] == {
        "status": "missing_analysis",
        "artifact": "odds_history.json",
        "sha256": next(
            item["sha256"]
            for item in json.loads(manifest_path.read_text(encoding="utf-8"))["files"]
            if item["name"] == "odds_history.json"
        ),
        "earliest_analysis": {},
    }
    assert projection["model_promotion_allowed"] is False
    record.assert_called_once()


def test_settlement_adapter_pins_canonical_result_and_reflector(
    tmp_path: Path, monkeypatch,
) -> None:
    archive = tmp_path / "Archive"
    folder = archive / EVENT
    folder.mkdir(parents=True)
    result = folder / "Race_Results_Reflector.md"
    report = folder / f"{EVENT}_Reflector_Report.md"
    result.write_text("# canonical results\n", encoding="utf-8")
    report.write_text("# reflector\n", encoding="utf-8")
    monkeypatch.setattr(schedule, "ARCHIVE_ROOT", archive)
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    warm = tmp_path / "warm"
    warm.mkdir()
    monkeypatch.setenv("WC_WARM_ARCHIVE_ROOT", str(warm))
    monkeypatch.setattr("os.path.ismount", lambda path: Path(path) == warm)
    with mock.patch.object(
        schedule,
        "record_settlement_for_event",
        return_value={"status": "appended", "settlement_id": "settlement"},
    ) as record:
        assert schedule.step_settlement_evidence(_runlog(tmp_path), [EVENT]) is True
    captured = record.call_args.kwargs["artifacts"]
    assert [path.name for path in captured] == [result.name, report.name]
    assert all(warm in path.parents and path.parent.name == EVENT for path in captured)
    result.write_text("changed after append", encoding="utf-8")
    assert captured[0].read_text(encoding="utf-8") == "# canonical results\n"


def test_settlement_adapter_blocks_missing_canonical_result(
    tmp_path: Path, monkeypatch,
) -> None:
    archive = tmp_path / "Archive"
    folder = archive / EVENT
    folder.mkdir(parents=True)
    (folder / f"{EVENT}_Reflector_Report.md").write_text("# reflector\n", encoding="utf-8")
    monkeypatch.setattr(schedule, "ARCHIVE_ROOT", archive)
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    with mock.patch.object(schedule, "record_settlement_for_event") as record:
        assert schedule.step_settlement_evidence(_runlog(tmp_path), [EVENT]) is False
    record.assert_not_called()


def test_settlement_adapter_blocks_unmounted_warm_before_append(tmp_path, monkeypatch):
    archive = tmp_path / "Archive"
    folder = archive / EVENT
    folder.mkdir(parents=True)
    (folder / "Race_Results_Reflector.md").write_text("results", encoding="utf-8")
    (folder / f"{EVENT}_Reflector_Report.md").write_text("report", encoding="utf-8")
    warm = tmp_path / "warm"
    warm.mkdir()
    monkeypatch.setattr(schedule, "ARCHIVE_ROOT", archive)
    monkeypatch.setenv("WC_WARM_ARCHIVE_ROOT", str(warm))
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr("os.path.ismount", lambda path: False)
    with mock.patch.object(schedule, "record_settlement_for_event") as record:
        assert schedule.step_settlement_evidence(_runlog(tmp_path), [EVENT]) is False
    record.assert_not_called()
    assert not (warm / "settlement-artifacts").exists()


def test_morning_review_records_settlement_and_propagates_evidence_failure(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    args = SimpleNamespace(
        skip_review=False,
        skip_refresh=False,
        skip_analysis=True,
        max_meetings=0,
        rounds=1,
        round_gap=0,
        skip_deploy=True,
    )
    with (
        mock.patch.object(schedule, "step_review_archive", return_value=[EVENT]),
        mock.patch.object(schedule, "push_reflection"),
        mock.patch.object(schedule, "step_settlement_evidence", return_value=False) as settle,
        mock.patch.object(schedule, "step_refresh_active", return_value=[]),
        mock.patch.object(schedule, "step_prediction_evidence", return_value=True),
        mock.patch.object(schedule, "step_dashboard", return_value=True),
        mock.patch.object(schedule, "step_mirror_reports"),
        mock.patch.object(schedule, "push_run_summary"),
        mock.patch.object(schedule, "finish_run", return_value=schedule.EXIT_TEMPORARY) as finish,
    ):
        result = schedule.run_morning(_runlog(tmp_path), args, date(2026, 9, 19))
    assert result == schedule.EXIT_TEMPORARY
    settle.assert_called_once_with(mock.ANY, [EVENT])
    assert finish.call_args.args[2] is True


def test_candidate_validation_failure_does_not_change_legacy_publication_gate(tmp_path):
    folder = _prediction_meeting(tmp_path)
    log = _runlog(tmp_path)
    with (
        mock.patch.object(schedule, "validate_snapshot_projection", side_effect=ValueError("mismatch")),
        mock.patch.object(schedule, "record_prediction_decision_if_configured",
                          return_value={"status": "appended", "prediction_id": "p"}) as record,
    ):
        assert schedule.step_prediction_evidence(log, [folder]) is True
    record.assert_called_once()
    entry = log.data["steps"][-1]
    assert entry["meetings"][0]["prediction_id"] == "p"
    assert log.data["au_race_versions_shadow"]["errors"] == 1


@pytest.mark.parametrize('mode', ['normal', 'progressive'])
@pytest.mark.parametrize('failure', ['manifest', 'sqlite', 'receipt'])
def test_shadow_faults_preserve_evidence_and_queued_inputs(tmp_path, monkeypatch, mode, failure):
    import au_progressive_publish as progressive
    folder = _prediction_meeting(tmp_path)
    (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': 2000000000}}))
    monkeypatch.setattr(schedule, 'WORK_DIR', tmp_path / 'work')
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    log = _runlog(tmp_path)
    recorded = False
    real_read = Path.read_bytes
    failed_once = False
    def record(**kwargs):
        nonlocal recorded
        recorded = True
        return {'status': 'appended', 'prediction_id': 'p'}
    def read(path):
        nonlocal failed_once
        if recorded and not failed_once and path.name == 'manifest.json' and failure == 'manifest':
            failed_once = True
            raise OSError('shadow manifest')
        return real_read(path)
    monkeypatch.setattr(schedule, 'record_prediction_decision_if_configured', record)
    if failure == 'manifest':
        monkeypatch.setattr(Path, 'read_bytes', read)
    elif failure == 'sqlite':
        monkeypatch.setattr(au_race_versions, 'RaceVersions', mock.Mock(side_effect=OSError('sqlite')))
    else:
        monkeypatch.setattr(schedule, '_shadow_receipt', mock.Mock(side_effect=OSError('receipt')))
    if mode == 'normal':
        assert schedule.step_prediction_evidence(log, [folder]) is True
    else:
        publisher = progressive.ProgressivePublisher(schedule, log, [])
        monkeypatch.setattr(publisher, '_start', lambda: None)
        publisher.submit(folder)
        assert len(publisher.queue['jobs']) == 1
        queued = Path(publisher.queue['jobs'][0]['folder'])
        assert (queued / 'Race_1_Logic.json').read_text() == (folder / 'Race_1_Logic.json').read_text()
        assert (queued / schedule.RACE_START_TIMES_FILE).read_text() == (folder / schedule.RACE_START_TIMES_FILE).read_text()
    entry = next(step for step in log.data['steps'] if step.get('step') == 'prediction-evidence')
    assert entry['status'] == 'ok'
    assert entry['meetings'][0]['prediction_id'] == 'p'
    assert not log.data['errors']
    assert log.data['au_race_versions_shadow']['errors'] >= 1


def test_prediction_snapshot_seals_timetable_and_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "venue_state_exact", lambda venue: "NSW")
    import hashlib

    folder = _prediction_meeting(tmp_path)
    start = datetime(2026, 9, 19, 12, tzinfo=ZoneInfo('Australia/Sydney'))
    raw = json.dumps({'venue': 'Test', 'races': {'1': start.timestamp()}}).encode()
    (folder / 'Race_Start_Times.json').write_bytes(raw)
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    with mock.patch.object(schedule, 'record_prediction_decision_if_configured',
                           return_value={'status': 'appended', 'prediction_id': 'p'}):
        assert schedule.step_prediction_evidence(_runlog(tmp_path), [folder])
    manifest_path = next((folder / '_prediction_snapshots').glob('*/manifest.json'))
    manifest = json.loads(manifest_path.read_text())
    sealed_bytes = (manifest_path.parent / 'Race_Start_Times.sealed.json').read_bytes()
    sealed = json.loads(sealed_bytes)
    entry = next(e for e in manifest['files'] if e['name'] == 'Race_Start_Times.sealed.json')
    assert entry['sha256'] == hashlib.sha256(sealed_bytes).hexdigest()
    assert sealed['source'] == {'name': 'Race_Start_Times.json', 'sha256': hashlib.sha256(raw).hexdigest()}
    assert sealed['decision_at'] == datetime.fromisoformat(manifest['created_at']).astimezone(timezone.utc).isoformat()
    assert sealed['races']['1'] == start.astimezone(timezone.utc).isoformat()
    assert sealed['missing'] == []


def test_prediction_snapshot_missing_timetable_is_unavailable(tmp_path, monkeypatch):
    folder = _prediction_meeting(tmp_path)
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    with mock.patch.object(schedule, 'record_prediction_decision_if_configured',
                           return_value={'status': 'appended', 'prediction_id': 'p'}):
        assert schedule.step_prediction_evidence(_runlog(tmp_path), [folder])
    sealed = next((folder / '_prediction_snapshots').glob('*/Race_Start_Times.sealed.json'))
    assert json.loads(sealed.read_text())['status'] == 'unavailable'


def test_sealed_naive_sydney_times_cross_daylight_saving(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "venue_state_exact", lambda venue: "NSW")
    folder = tmp_path / '2026-10-04 Test Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'venue': 'Test', 'races': {
        '1': '2026-10-04T01:30:00', '2': '2026-10-04T03:30:00'}}))
    result = json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))
    assert result['races'] == {'1': '2026-10-03T15:30:00+00:00',
                               '2': '2026-10-03T16:30:00+00:00'}


def test_sealed_timetable_rejects_wrong_day_and_abandoned_and_infers_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "venue_state_exact", lambda venue: "NSW")
    folder = tmp_path / '2026-10-04 Test Race 1-4'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'venue': 'Test', 'races': {
        '1': '2026-10-04T12:00:00+11:00', '2': '2026-10-05T12:00:00+11:00',
        '3': '2026-10-04T14:00:00+11:00'}, 'abandoned': [3]}))
    result = json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))
    assert set(result['races']) == {'1'}
    assert result['missing'] == ['2', '4']


def test_sealed_timetable_rejects_wrong_venue_and_race_number(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "venue_state_exact", lambda venue: "NSW")
    folder = tmp_path / '2026-10-04 Test Race 1-2'; folder.mkdir()
    path = folder / 'Race_Start_Times.json'
    path.write_text(json.dumps({'venue': 'Other', 'races': {'1': '2026-10-04T12:00:00+11:00'}}))
    assert json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))['status'] == 'unavailable'
    path.write_text(json.dumps({'venue': 'Test', 'races': {'3': '2026-10-04T12:00:00+11:00'}}))
    assert json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))['status'] == 'unavailable'


def test_sealed_perth_night_race_uses_venue_local_date(tmp_path):
    folder = tmp_path / '2026-12-08 Ascot Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'venue': 'Ascot', 'races': {
        '1': '2026-12-08T21:30:00+08:00', '2': '2026-12-09T00:30:00+08:00'}}))
    result = json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))
    assert result['races'] == {'1': '2026-12-08T13:30:00+00:00'}
    assert result['missing'] == ['2']
    assert result['tz_basis'] == {'timezone': 'Australia/Perth', 'state': 'WA', 'source': 'venue_state_exact'}


def test_sealed_unknown_venue_is_unavailable(tmp_path):
    folder = tmp_path / '2026-12-08 Unknown Ascot Circuit Race 1-1'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'venue': 'Unknown Ascot Circuit', 'races': {'1': '2026-12-08T12:00:00'}}))
    result = json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))
    assert result == {'status': 'unavailable', 'reason': 'unknown_venue'}


def test_sealed_rejects_excessive_legacy_folder_count(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "venue_state_exact", lambda venue: "NSW")
    folder = tmp_path / '2026-10-04 Test Race 1-1000000000'; folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps(
        {'venue': 'Test', 'races': {'1': '2026-10-04T12:00:00+11:00'}}))
    assert json.loads(schedule._sealed_race_start_times(folder, datetime.now(timezone.utc)))['status'] == 'unavailable'


def test_whole_meeting_seal_rejects_race_crossing_start(tmp_path, monkeypatch):
    from datetime import timedelta

    folder = _prediction_meeting(tmp_path)
    monkeypatch.setattr(schedule, '_sealed_race_start_times', lambda folder, captured, raw: json.dumps({
        'races': {'1': (captured + timedelta(hours=1)).isoformat()},
    }).encode())
    monkeypatch.setattr(schedule, '_race_start_status', lambda *a, **kw: 'future')
    def snapshot(*args, **kwargs):
        kwargs['validate_seal'](kwargs['at'] + timedelta(hours=1, seconds=1))
        raise AssertionError('crossed start was accepted')
    monkeypatch.setattr(schedule, 'create_immutable_snapshot', snapshot)
    record = mock.Mock()
    monkeypatch.setattr(schedule, 'record_prediction_decision_if_configured', record)
    assert not schedule.step_prediction_evidence(_runlog(tmp_path), [folder])
    record.assert_not_called()


def _early_fixture(tmp_path, monkeypatch):
    folder = _prediction_meeting(tmp_path)
    (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps({"races": {"1": 2100000000}}))
    log = _runlog(tmp_path)
    log.data["per_race_refreshed"] = {folder.name: [1]}
    record = mock.Mock(return_value={"status": "appended", "prediction_id": "p"})
    monkeypatch.setattr(schedule, "record_prediction_decision_if_configured", record)
    return folder, log, record


def test_refresh_first_venue_is_sealed_before_second_venue(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    later = tmp_path / "2026-09-19 Later Race 1-1"
    later.mkdir()
    monkeypatch.setattr(schedule, "dashboard_au_meetings", lambda _: [
        {"date": "2026-09-19", "venue": v, "key": v} for v in ("Test", "Later")])
    monkeypatch.setattr(schedule, "find_meeting_dir", lambda _, v: folder if v == "Test" else later)
    monkeypatch.setattr(schedule, "api_next_events", lambda _: [])
    monkeypatch.setattr(schedule, "events_by_day", lambda _: {})
    seen = []

    def refresh(_log, path, _api):
        if path == later:
            seen.append(record.call_count)
            (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps({"races": {"1": 1000000000}}))
            return False
        return True

    monkeypatch.setattr(schedule, "refresh_one_meeting", refresh)
    assert schedule.step_refresh_active(log, date(2026, 9, 19)) == [folder]
    assert seen == [1]
    assert schedule.step_prediction_evidence(log, [folder])
    record.assert_called_once()
    assert not log.data["errors"]


@pytest.mark.parametrize("mutation", ["same", "new_score", "time_change", "tamper", "missing"])
def test_morning_rechecks_early_bound_receipt(tmp_path, monkeypatch, mutation):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    assert schedule.step_prediction_evidence(log, [folder], early=True)
    record.assert_called_once()
    snapshot = record.call_args.kwargs["snapshot"]
    if mutation == "new_score":
        scoring = folder / "Race_1_Auto_Scoring.csv"
        scoring.write_text(scoring.read_text().replace("B+", "A+"))
    elif mutation == "time_change":
        (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps({"races": {"1": 2100000050}}))
    elif mutation in ("tamper", "missing"):
        target = snapshot / ("manifest.json" if mutation == "tamper" else "Race_1_Logic.json")
        if mutation == "tamper":
            target.write_text("{}")
        else:
            target.unlink()
    ok = schedule.step_prediction_evidence(log, [folder])
    assert ok == (mutation not in ("tamper", "missing"))
    assert record.call_count == (2 if mutation in ("new_score", "time_change") else 1)


def test_refresh_early_failure_retried_only_while_future(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    record.side_effect = [OSError("fail"), {"status": "appended", "prediction_id": "q"}]
    schedule.step_prediction_evidence(log, [folder], early=True)
    assert not log._refresh_seals and log.data["warnings"]
    assert schedule.step_prediction_evidence(log, [folder])
    assert record.call_count == 2
    assert record.call_args_list[0].kwargs["snapshot"] == record.call_args_list[1].kwargs["snapshot"]
    assert schedule._check_refresh_cutoffs(log)


def test_morning_final_receipt_reuses_original_after_unrelated_market_tick(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    assert schedule.step_prediction_evidence(log, [folder], early=True)
    receipt = log._refresh_seals[(folder, 1)]
    odds = folder / "odds_history.json"
    history = json.loads(odds.read_text())
    history["2"] = {"2026-09-19T01:00:00+10:00|morning-refresh": {"1": ["4.1", "1.5"]}}
    odds.write_text(json.dumps(history))
    assert schedule.step_prediction_evidence(log, [folder])
    record.assert_called_once()
    assert log.data["steps"][-1]["meetings"] == [{**receipt, "reused": True}]
    assert schedule._check_refresh_cutoffs(log)
    history["1"]["2026-09-18T22:00:00+10:00|analysis"]["7"] = ["9.5", "2.5"]
    odds.write_text(json.dumps(history))
    assert schedule.step_prediction_evidence(log, [folder])
    assert record.call_count == 2


def test_morning_original_seal_cannot_authorize_retimed_to_past_race(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    assert schedule.step_prediction_evidence(log, [folder], early=True)
    (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps({"races": {"1": 1000000000}}))
    assert not schedule._check_refresh_cutoffs(log)
    assert log.data["errors"]
    assert record.call_count == 1


@pytest.mark.parametrize("change", ["tamper", "drift", "missing", "failed", "ok"])
def test_finalization_rechecks_a_race_omitted_from_future_only_list(tmp_path, monkeypatch, change):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    if change == "failed":
        record.side_effect = OSError("no receipt")
    assert schedule.step_prediction_evidence(log, [folder], early=True)
    snapshot = record.call_args.kwargs["snapshot"]
    if change == "tamper":
        (snapshot / "manifest.json").write_text("{}")
    elif change == "drift":
        path = folder / "Race_1_Auto_Scoring.csv"
        path.write_text(path.read_text().replace("B+", "A+"))
    elif change == "missing":
        (snapshot / "Race_1_Logic.json").unlink()
    monkeypatch.setattr(schedule, "_race_is_future", lambda *_: False)
    assert schedule.step_prediction_evidence(log, [])
    assert schedule._check_refresh_cutoffs(log) is (change == "ok")
    record.assert_called_once()


def test_retry_refuses_modification_after_failed_registration(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    record.side_effect = [OSError("transient"), {"status": "appended", "prediction_id": "q"}]
    assert schedule.step_prediction_evidence(log, [folder], early=True)
    (record.call_args.kwargs["snapshot"] / "Race_1_Logic.json").write_text("{}")
    assert not schedule.step_prediction_evidence(log, [folder])
    record.assert_called_once()


@pytest.mark.parametrize("mode", ["morning", "evening"])
def test_failed_prediction_blocks_mirror_and_betting_in_both_batches(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("WC_AU_PROGRESSIVE_PUBLISH", "0")
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=mode == "morning",
                           skip_results_ingest=True, skip_speed_shadow=True, skip_deploy=False,
                           max_meetings=0, rounds=1, round_gap=0)
    folder = _prediction_meeting(tmp_path)
    log = _runlog(tmp_path)
    log.data["races_added"] = [{"meeting": folder.name}]
    for name in ("step_exotic_settlement", "step_exotic_shadow", "step_trainer_residual_table",
                 "step_trainer_residual_shadow", "step_race_start_times", "push_run_summary"):
        monkeypatch.setattr(schedule, name, mock.Mock())
    for name in ("step_refresh_active", "step_analyse_next_day"):
        monkeypatch.setattr(schedule, name, mock.Mock(return_value=[folder]))
    with (
        mock.patch.object(schedule, "step_prediction_evidence", return_value=False),
        mock.patch.object(schedule, "step_dashboard", return_value=True) as dashboard,
        mock.patch.object(schedule, "step_mirror_reports") as mirror,
        mock.patch.object(schedule, "push_betting") as bets,
        mock.patch.object(schedule, "finish_run", return_value=schedule.EXIT_TEMPORARY) as finish,
    ):
        run = schedule.run_morning if mode == "morning" else schedule.run_evening
        assert run(log, args, date(2026, 9, 19)) == schedule.EXIT_TEMPORARY
    assert finish.call_args.args[2] and dashboard.call_args.kwargs["skip_deploy"]
    mirror.assert_not_called()
    bets.assert_not_called()


def test_partial_rescore_reuses_existing_receipt_and_seals_new_race(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    for number in (2, 3):
        for path in list(folder.glob('*Race*1*')):
            if path.is_file():
                (folder / path.name.replace('Race_1', f'Race_{number}').replace('Race 1', f'Race {number}')).write_bytes(path.read_bytes())
    (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': 2100000000, '2': 2100000001, '3': 2100000002}}))
    log.data['per_race_refreshed'][folder.name] = [2]
    assert schedule.step_prediction_evidence(log, [folder], early=True)
    original = log._refresh_seals[(folder, 2)]
    log.data['per_race_refreshed'][folder.name] = [2, 3]
    assert schedule.step_prediction_evidence(log, [folder])
    receipts = log.data['steps'][-1]['meetings']
    assert receipts[0] == {**original, 'reused': True}
    assert len(receipts) == 2 and record.call_count == 2
    snapshots = [call.kwargs['snapshot'] for call in record.call_args_list]
    assert all(not (snapshot / 'Race_1_Auto_Scoring.csv').exists() for snapshot in snapshots)
    assert (snapshots[0] / 'Race_2_Auto_Scoring.csv').exists()
    assert (snapshots[1] / 'Race_3_Auto_Scoring.csv').exists()


def _morning_fill(folder, log, monkeypatch, *, analysed=True):
    """早更補出單：場次未喺 dashboard，由 `step_analyse_next_day` 交返嚟。"""
    monkeypatch.setattr(schedule, "step_refresh_active", lambda *a, **k: [])

    def analyse(runlog, *a, **k):
        runlog.meeting(folder.name, "analysed" if analysed else "skipped_already_analysed")
        runlog._first_card_expected = {folder: set(schedule.race_numbers(folder))}
        return [folder]

    monkeypatch.setattr(schedule, "step_analyse_next_day", analyse)
    monkeypatch.setattr(schedule, "refresh_fill_today_odds", lambda *a: True)
    monkeypatch.setattr(schedule, "step_dashboard", lambda *a, **k: True)
    for name in ("step_au_tabicl_paper_health", "step_race_start_times", "step_exotic_shadow",
                 "step_mirror_reports", "push_run_summary", "push_betting"):
        monkeypatch.setattr(schedule, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    schedule.run_morning(log, args, date(2026, 9, 19))
    return sorted((folder / "_prediction_snapshots").glob("*/manifest.json"))


@pytest.mark.parametrize("analysed", [True, False])
def test_morning_first_card_gets_a_meeting_snapshot(tmp_path, monkeypatch, analysed):
    """2026-12-21 Tamworth：晚更死咗、早更先補分析，淨係有逐場快照 → 覆盤 9 場 no_snapshot。"""
    monkeypatch.syspath_prepend(str(schedule.SHARED_WC / "shared_racing/race_reflector/scripts"))
    from unified_reflector_core import select_prerace_snapshot
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    log.data["per_race_refreshed"] = {}
    monkeypatch.setattr(schedule, "_sealed_race_start_times", lambda *a: json.dumps({"races": {"1": "2099-01-01T00:00:00+00:00"}}).encode())
    monkeypatch.setattr(schedule, "_race_start_status", lambda *a, **k: "future")
    manifests = _morning_fill(folder, log, monkeypatch, analysed=analysed)
    assert len(manifests) == 1 and not log.data["errors"]
    record.assert_called_once()
    assert not (manifests[0].parent / "Race_Snapshot_Scope.json").exists()
    body = json.loads(manifests[0].read_text())
    body["created_at"] = "2026-09-19T03:20:00+10:00"
    manifests[0].write_text(json.dumps(body))
    assert select_prerace_snapshot(folder, "au")[0] == manifests[0].parent


def test_morning_card_with_meeting_snapshot_still_seals_per_race(tmp_path, monkeypatch):
    folder, log, _record = _early_fixture(tmp_path, monkeypatch)
    log.data["per_race_refreshed"] = {}
    assert schedule.step_prediction_evidence(log, [folder])
    manifests = _morning_fill(folder, log, monkeypatch)
    assert sorted((m.parent / "Race_Snapshot_Scope.json").exists() for m in manifests) == [False, True]


def test_morning_first_card_with_started_race_keeps_per_race_guard(tmp_path, monkeypatch):
    folder, log, _record = _early_fixture(tmp_path, monkeypatch)
    log.data["per_race_refreshed"] = {}
    monkeypatch.setattr(schedule, "race_numbers", lambda _f: [1, 2])
    monkeypatch.setattr(schedule, "_race_is_future", lambda _f, race: race == 1)
    manifests = _morning_fill(folder, log, monkeypatch)
    assert [(m.parent / "Race_Snapshot_Scope.json").exists() for m in manifests] == [True]


def test_first_card_requires_complete_matching_index(tmp_path, monkeypatch):
    folder, log, _ = _early_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(schedule, 'race_numbers', lambda f: [1])
    log._first_card_expected = {folder: {1, 2}}
    assert not schedule._first_card_complete(log, folder)
    log._first_card_expected[folder] = {1}
    assert schedule._first_card_complete(log, folder)
    log._first_card_expected[folder] = {2}
    assert not schedule._first_card_complete(log, folder)
    log._first_card_expected.clear()
    assert not schedule._first_card_complete(log, folder)


def test_first_card_falls_back_if_race_started_before_capture(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    log.data['per_race_refreshed'][folder.name] = [1, 2]
    log._first_cards = {folder}
    monkeypatch.setattr(schedule, '_race_is_future', lambda f, r: r == 1)
    monkeypatch.setattr(schedule, '_race_start_status', lambda f, r, **kw: 'past' if r == 2 else 'future')
    assert schedule.step_prediction_evidence(log, [folder])
    assert record.call_count == 1
    assert (record.call_args.kwargs['snapshot'] / 'Race_Snapshot_Scope.json').exists()


def test_first_card_crossing_start_falls_back_and_reruns(tmp_path, monkeypatch):
    folder, log, record = _early_fixture(tmp_path, monkeypatch)
    log._first_cards = {folder}
    monkeypatch.setattr(schedule, '_sealed_race_start_times', lambda *a: json.dumps(
        {'races': {'1': '2099-01-01T00:00:00+00:00'}}).encode())
    monkeypatch.setattr(schedule, '_race_start_status', lambda *a, **k: 'future')
    original = schedule.create_immutable_snapshot
    calls = []

    def cross_start(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            kwargs['validate_seal'](datetime(2099, 1, 1, tzinfo=timezone.utc))
        return original(*args, **kwargs)

    monkeypatch.setattr(schedule, 'create_immutable_snapshot', cross_start)
    assert schedule.step_prediction_evidence(log, [folder])
    assert (record.call_args.kwargs['snapshot'] / 'Race_Snapshot_Scope.json').exists()
    assert folder not in log._first_cards


def test_first_card_conflicting_scoring_falls_back_for_every_future_race(tmp_path, monkeypatch):
    folder, log, _ = _early_fixture(tmp_path, monkeypatch)
    (folder / 'Meeting_Auto_Scoring.csv').write_text(
        'race_number,rank,horse_number,horse_name,grade\n1,1,7,Fast Horse,A+\n')
    log.data['per_race_refreshed'][folder.name] = [1, 2]
    log._first_cards = {folder}
    monkeypatch.setattr(schedule, '_race_is_future', lambda *a: True)
    seal = mock.Mock(side_effect=lambda _log, _folder, race, _root: {'race': race})
    monkeypatch.setattr(schedule, '_seal_one_race_evidence', seal)
    assert schedule.step_prediction_evidence(log, [folder])
    assert [call.args[2] for call in seal.call_args_list] == [1, 2]
    assert log.data['warnings'] and not log.data['errors']
    assert folder not in log._first_cards
