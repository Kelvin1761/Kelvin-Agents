"""Synthetic production-seal boundary checks; no real source data."""
import importlib.util
import json
from datetime import timedelta
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import nba_production_context as context
import nba_production_health as health


def _fixture_module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


h = _fixture_module('test_nba_production_health')
c = _fixture_module('test_nba_production_context')


def test_duplicate_run_identity_and_count_conflict_fail_closed(tmp_path):
    path = h.seal(tmp_path, 'production', schedule=True)
    duplicate = [h.run(path), h.run(path)]
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=duplicate)['status'] == 'unverified'
    other = h.run(path, count=2, attempt=2)
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=[h.run(path), other])['reason'] == 'run_schedule_count_conflict'


def test_manifest_duplicate_file_and_wrong_date_fail_closed(tmp_path):
    path = h.seal(tmp_path, 'production', schedule=True)
    manifest_path = path / 'manifest.json'
    data = json.loads(manifest_path.read_text())
    duplicate = dict(data, files=data['files'] + [data['files'][0]])
    manifest_path.write_text(json.dumps(duplicate))
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=[h.run(path)])['status'] == 'unverified'
    data['target_date'] = '2026-12-16'
    manifest_path.write_text(json.dumps(data))
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=[h.run(path)])['status'] == 'unverified'


def test_seal_at_start_is_late_and_clock_boundary(tmp_path):
    def clocks(delta):
        def change(tip):
            value = ('2026-12-15T01:45:00+00:00' if delta == 900 else '2026-12-15T01:45:01+00:00')
            tip['games']['BOS_LAL']['schedule_start_utc'] = value
            tip['candidates']['BOS_LAL']['times']['schedule'] = value
        return change
    good = h.seal(tmp_path, 'good', schedule=True, alter=clocks(900))
    bad = h.seal(tmp_path, 'bad', schedule=True, alter=clocks(901))
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=[h.run(good)])['status'] == 'covered'
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=[h.run(bad)])['status'] == 'unverified'
    now = h.NOW - timedelta(hours=13, minutes=1)
    assert health.inspect(tmp_path, h.DAY, now, run_context=[h.run(good)])['status'] == 'unverified'
    at_tip = h.seal(tmp_path, 'at_tip', schedule=True, at='2026-12-15T12:30:00+11:00')
    receipt = h.run(at_tip, completed_at='2026-12-15T14:00:00+11:00')
    assert health.inspect(tmp_path, h.DAY, h.NOW, run_context=[receipt])['status'] == 'unverified'


def test_bad_step_clock_and_ambiguous_receipt(tmp_path):
    control, logs, analysis, _, lp, _ = c.make(tmp_path)
    log = json.loads(lp.read_text())
    log['steps'][0]['at'] = '2026-12-14T22:00:01+11:00'
    lp.write_text(json.dumps(log))
    assert context.collect(c.DAY, control, logs, analysis, c.NOW)['status'] == 'unverified'


def test_current_role_only_even_if_final_refresh_is_newer(tmp_path):
    control, logs, analysis, _, _, _ = c.make(tmp_path)
    other = analysis / '_prediction_snapshots' / 'later'
    other.mkdir()
    (other / 'manifest.json').write_text(json.dumps({'domain': 'nba', 'target_date': c.DAY,
        'snapshot_role': 'final_refresh', 'created_at': '2026-12-15T08:00:00+11:00'}))
    assert context.collect(c.DAY, control, logs, analysis, c.NOW)['status'] == 'context_available'


def test_one_log_must_not_witness_two_distinct_attempts(tmp_path):
    control, logs, analysis, attempt, _, _ = c.make(tmp_path)
    second = json.loads(attempt.read_text())
    second['attempt'] = 2
    (attempt.parent / 'attempt-2.json').write_text(json.dumps(second))
    assert context.collect(c.DAY, control, logs, analysis, c.NOW)['status'] == 'unverified'
