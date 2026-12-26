import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import hkjc_scratched_shadow as shadow


def _logic(count, score=10):
    return {'horses': {'1': {'horse_name': '甲', '_data': {'hk_starts': count},
                              'python_auto': {'ability_score_raw': score, 'scoring_contract_id': 'v1'}},
                       '2': {'horse_name': '乙', '_data': {'hk_starts': 2},
                              'python_auto': {'ability_score_raw': 5, 'scoring_contract_id': 'v1'}}}}


def test_end_to_end_mock_rerun_isolated(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-17_ShaTin'
    meeting.mkdir()
    original = json.dumps(_logic(3))
    (meeting / 'Race_1_Logic.json').write_text(original)
    (meeting / 'Race_2_Logic.json').write_text(original)
    (meeting / 'Race 1 Facts.md').write_text('production facts')
    calibration = tmp_path / 'cal.json'
    calibration.write_text(json.dumps({'status': 'ok', 'fit_until': '2026-12-16',
                                       'beta_win': .1, 'model_id': 'v1', 'calibration': 'effective_model'}))
    copied = []
    def rerun(folder, timeout, legacy):
        copied.append(folder)
        assert folder != meeting and not (folder / 'Race_1_Logic.json').exists()
        (folder / 'Race 1 Facts.md').write_text('legacy facts')
        (folder / 'Race_1_Logic.json').write_text(json.dumps(_logic(4, 12) if legacy else _logic(3)))
        (folder / 'Race_2_Logic.json').write_text(original)
    monkeypatch.setattr(shadow, '_run_copy', rerun)
    result = shadow.run(meeting, calibration)
    assert list(result['races']) == ['1']
    assert len(result['races']['1']) == 2
    first = result['races']['1'][0]
    assert (first['new_starts'], first['legacy_starts']) == (3, 4)
    assert first['new_win_probability'] != first['legacy_win_probability']
    assert (meeting / 'Race_1_Logic.json').read_text() == original
    assert (meeting / 'Race 1 Facts.md').read_text() == 'production facts'
    assert len(copied) == 2 and all(not path.exists() for path in copied)
    assert json.loads((meeting / shadow.OUTPUT).read_text()) == result


def test_failure_cleans_copy_without_writing_output(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-17_ShaTin'
    meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(_logic(3)))
    calibration = tmp_path / 'cal.json'
    calibration.write_text(json.dumps({'status': 'ok', 'fit_until': '2026-12-16',
                                       'beta_win': .1, 'model_id': 'v1', 'calibration': 'effective_model'}))
    copied = []
    def fail(folder, timeout, legacy):
        copied.append(folder)
        raise RuntimeError('failed')
    monkeypatch.setattr(shadow, '_run_copy', fail)
    with pytest.raises(RuntimeError):
        shadow.run(meeting, calibration)
    assert not copied[0].exists()
    assert not (meeting / shadow.OUTPUT).exists()


def test_scheduler_shadow_error_does_not_fail_prerace(tmp_path, monkeypatch):
    from datetime import date, datetime, timezone
    import hkjc_daily_schedule as schedule

    meeting = {'date': '2026-09-06', 'venue': 'ShaTin', 'url': 'fixture'}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a: {})
    calls = []
    def run_cmd(cmd, **kwargs):
        if 'hkjc_scratched_shadow.py' in str(cmd):
            calls.append(kwargs['timeout'])
            raise RuntimeError('shadow failed')
        Path(kwargs['env_overlay']['WC_HKJC_FREEZE_STATS_TO'], '.complete').touch()
        return 0, 'ok'
    monkeypatch.setattr(schedule, 'run_cmd', run_cmd)
    monkeypatch.setattr(schedule, '_shadow_deadline', lambda *a: 900)
    monkeypatch.setattr(schedule, '_run_shadow', lambda cmd, timeout, env: run_cmd(cmd, timeout=timeout))
    (tmp_path / shadow.OUTPUT).write_text('stale')
    def snapshot(*args, **kwargs):
        assert kwargs['include_scratched_shadow'] is False
        assert not (tmp_path / shadow.OUTPUT).exists()
        return tmp_path
    monkeypatch.setattr(schedule, 'create_prediction_snapshot', snapshot)
    monkeypatch.setattr(schedule, 'write_l200c_shadow', lambda *a: None)
    monkeypatch.setattr(schedule, 'record_prediction_decision_if_configured', lambda **k: {})
    monkeypatch.setattr(schedule, 'check_data_contract', lambda *a: [])
    monkeypatch.setattr(schedule, 'publish_dashboard_meetings', lambda *a: (0, 'ok'))
    monkeypatch.setattr(schedule, 'mirror_meeting', lambda *a: {'status': 'ok', 'copied': 0})
    monkeypatch.setattr(schedule, 'notify', lambda *a, **k: None)
    logs = []
    monkeypatch.setattr(schedule, 'log', logs.append)
    state = {}
    assert schedule.run_prerace(state, tmp_path / 'state.json', meeting=meeting,
                                collect_speedpro=False) == schedule.EXIT_OK
    assert calls == [900]
    assert any('shadow failed' in message for message in logs)


def test_shadow_is_in_immutable_snapshot_with_hash(tmp_path):
    import hashlib
    from datetime import datetime, timezone
    import hkjc_daily_schedule as schedule

    (tmp_path / 'Race_1_Logic.json').write_text('{}')
    raw = b'{"races": {}}'
    (tmp_path / shadow.OUTPUT).write_bytes(raw)
    snapshot = schedule.create_prediction_snapshot(tmp_path, at=datetime(2026, 12, 16, tzinfo=timezone.utc))
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    assert (snapshot / shadow.OUTPUT).read_bytes() == raw
    assert next(row['sha256'] for row in manifest['files'] if row['name'] == shadow.OUTPUT) == hashlib.sha256(raw).hexdigest()
    missing = schedule.create_prediction_snapshot(tmp_path, at=datetime(2026, 12, 16, 1, tzinfo=timezone.utc), include_scratched_shadow=False)
    assert not (missing / shadow.OUTPUT).exists()


def test_control_mismatch_warns_even_without_changed_counts(tmp_path, monkeypatch, capsys):
    meeting = tmp_path / '2026-12-17_ShaTin'
    meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(_logic(3)))
    calibration = tmp_path / 'cal.json'
    calibration.write_text(json.dumps({'status': 'ok', 'fit_until': '2026-12-16',
                                       'beta_win': .1, 'model_id': 'v1', 'calibration': 'effective_model'}))
    def rerun(folder, timeout, legacy):
        (folder / 'Race_1_Logic.json').write_text(json.dumps(_logic(3, 11)))
    monkeypatch.setattr(shadow, '_run_copy', rerun)
    result = shadow.run(meeting, calibration)
    assert result['races'] == {}
    assert result['control_mismatch']
    assert 'control_mismatch' in capsys.readouterr().out
    assert json.loads((meeting / shadow.OUTPUT).read_text()) == result


def test_both_runs_use_same_live_environment(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(shadow.shadow_timer, 'stop_owned_group', lambda process: None)
    class Process:
        def __init__(self, cmd, **kwargs):
            calls.append((cmd, kwargs['env']))
        def wait(self, timeout):
            return 0
    monkeypatch.setenv('WC_HKJC_GATE', 'field_change')
    monkeypatch.setattr(shadow.subprocess, 'Popen', Process)
    for legacy in (False, True):
        shadow._run_copy(tmp_path, 10, legacy)
    new, old = (env for _, env in calls)
    assert new['WC_HKJC_LEGACY_SCRATCH_COUNT'] == '0'
    assert old['WC_HKJC_LEGACY_SCRATCH_COUNT'] == '1'
    assert {k: v for k, v in new.items() if k != 'WC_HKJC_LEGACY_SCRATCH_COUNT'} == {
        k: v for k, v in old.items() if k != 'WC_HKJC_LEGACY_SCRATCH_COUNT'}
    assert new['WC_HKJC_LIVE_CARD'] == '1'
    assert new['WC_HKJC_GATE'] == 'field_change'
    assert new['WC_DISABLE_POST_SUCCESS_DEPLOY'] == '1'
    assert all('--skip-cloudflare-deploy' in cmd for cmd, _ in calls)


def test_deadline_and_missing_timetable(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    import hkjc_daily_schedule as schedule
    now = datetime(2026, 12, 17, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(schedule, '_sealed_race_start_times', lambda *a: json.dumps({'races': {'1': '2026-12-17T01:40:00+00:00'}, 'missing': []}).encode())
    assert schedule._shadow_deadline(tmp_path, now) == 600
    assert schedule._shadow_deadline(tmp_path, now.replace(hour=2)) == 0
    monkeypatch.setattr(schedule, '_sealed_race_start_times', lambda *a: b'{}')
    assert schedule._shadow_deadline(tmp_path, now) == 0


def test_timeout_kills_entire_shadow_group(tmp_path):
    import hkjc_daily_schedule as schedule
    code, output = schedule._run_shadow([sys.executable, '-c', 'import time; time.sleep(10)'], .1, {})
    assert code == 124 and output == 'shadow_timeout'


def test_frozen_stats_do_not_modify_production(tmp_path):
    import importlib.util
    source = tmp_path / 'production'
    stats = source / '26_27' / 'jockey_master_stats.csv'
    stats.parent.mkdir(parents=True)
    stats.write_bytes(b'name,starts\nA,5\n')
    before = (stats.read_bytes(), stats.stat().st_mtime_ns)
    path = shadow.ORCHESTRATOR
    spec = importlib.util.spec_from_file_location('hkjc_orchestrator_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    frozen = tmp_path / 'frozen'
    frozen.mkdir()
    module._freeze_stats(source, frozen)
    assert (frozen / '26_27' / stats.name).read_bytes() == before[0]
    assert (stats.read_bytes(), stats.stat().st_mtime_ns) == before
    assert (frozen / '.complete').is_file()


def test_calibration_from_before_the_engine_blend_split_is_refused(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-17_ShaTin'
    meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(_logic(3)))
    calibration = tmp_path / 'cal.json'
    calibration.write_text(json.dumps({'status': 'ok', 'fit_until': '2026-12-16', 'beta_win': .1, 'model_id': 'v1'}))
    monkeypatch.setattr(shadow, '_run_copy', lambda *a: pytest.fail('should stop before any rerun'))
    with pytest.raises(ValueError, match='refit'):
        shadow.run(meeting, calibration)
