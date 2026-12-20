import json
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_production_context as ctx

DAY = '2026-12-15'
NOW = datetime(2026, 12, 15, 6, tzinfo=timezone.utc)
START = '2026-12-14T21:00:00+11:00'
END = '2026-12-14T22:00:00+11:00'


def make(tmp_path, *, count=1, role='production', snap=True):
    control = tmp_path / 'control'
    logdir = tmp_path / 'logs'
    analysis = tmp_path / (DAY + ' NBA Analysis')
    snapdir = analysis / '_prediction_snapshots' / 'seal'
    snapdir.mkdir(parents=True)
    (snapdir / 'manifest.json').write_text(json.dumps({'domain': 'nba', 'target_date': DAY,
        'snapshot_role': role, 'created_at': '2026-12-14T21:30:00+11:00'}))
    path = control / 'runs' / 'nba' / DAY / 'pregame' / '21%3A00' / 'attempt-1.json'
    path.parent.mkdir(parents=True)
    attempt = {'schema_version': 'wong-choi-run-manifest/v1', 'domain': 'nba', 'mode': 'pregame',
        'target_date': DAY, 'scheduled_slot': '21:00', 'attempt': 1, 'state': 'succeeded',
        'started_at': START, 'completed_at': END, 'operations': [{'operation': 'predict', 'status': 'complete',
        'detail': {'source_payload': {'target_date': DAY, 'status': 'complete'}}}]}
    path.write_text(json.dumps(attempt))
    logdir.mkdir()
    steps = [{'step': 'schedule', 'status': 'ok', 'games': count,
              'freshness_role': 'production', 'at': '2026-12-14T21:10:00+11:00'}]
    if snap:
        steps.append({'step': 'prediction_snapshot', 'status': 'ok', 'snapshot': str(snapdir),
                      'at': '2026-12-14T21:31:00+11:00'})
    log = {'mode': 'pregame', 'target_date': DAY, 'started_at': '2026-12-14T21:00:01+11:00',
           'completed_at': '2026-12-14T21:59:59+11:00', 'status': 'complete', 'steps': steps}
    lp = logdir / 'run-20261214-210001-pregame.json'
    lp.write_text(json.dumps(log))
    return control, logdir, analysis, path, lp, snapdir


def test_sealed_run_and_redacted_fact(tmp_path):
    control, logs, analysis, _, _, snap = make(tmp_path)
    out = ctx.collect(DAY, control, logs, analysis, NOW)
    assert out['status'] == 'context_available'
    assert out['facts'] == {'production_manifests': 1, 'bound_runs': 1, 'unmatched_runs': 0}
    assert out['run_context'][0]['snapshot_paths'] == [str(snap)]
    assert out['run_context'][0]['scheduled_games'] == 1


def test_ambiguous_logs_or_absent_seal_are_not_guessed(tmp_path):
    control, logs, analysis, _, lp, _ = make(tmp_path, snap=False)
    result = ctx.collect(DAY, control, logs, analysis, NOW)
    assert result['status'] == 'unverified' and result['reason'] == 'attempt_or_log_unmatched'
    assert result['facts']['production_manifests'] == 1 and not result['run_context']
    other = logs / 'run-20261214-210002-pregame.json'
    other.write_text(lp.read_text())
    assert ctx.collect(DAY, control, logs, analysis, NOW)['status'] == 'unverified'


def test_no_schedule_or_wrong_role_cannot_become_context(tmp_path):
    control, logs, analysis, attempt, lp, _ = make(tmp_path)
    log = json.loads(lp.read_text())
    log['steps'][0]['freshness_role'] = 'final_refresh'
    lp.write_text(json.dumps(log))
    assert ctx.collect(DAY, control, logs, analysis, NOW)['status'] == 'unverified'
    data = json.loads(attempt.read_text())
    data['target_date'] = '2026-12-16'
    attempt.write_text(json.dumps(data))
    assert ctx.collect(DAY, control, logs, analysis, NOW)['status'] == 'unverified'


def test_verified_zero_games(tmp_path):
    control, logs, analysis, _, lp, snapdir = make(tmp_path, count=0, snap=False)
    log = json.loads(lp.read_text())
    log['steps'].append({'step': 'pregame', 'status': 'dormant', 'reason': 'no_nba_games',
                         'at': '2026-12-14T21:12:00+11:00'})
    lp.write_text(json.dumps(log))
    assert ctx.collect(DAY, control, logs, analysis, NOW)['reason'] == 'unbound_or_unreadable_snapshot'
    (snapdir / 'manifest.json').unlink()
    out = ctx.collect(DAY, control, logs, analysis, NOW)
    assert out['status'] == 'context_available' and out['run_context'][0]['snapshot_paths'] == []


def test_wrong_order_or_duplicate_fields_are_not_verified(tmp_path):
    control, logs, analysis, _, lp, snap = make(tmp_path)
    manifest = snap / 'manifest.json'
    text = manifest.read_text()
    for raw in [text.replace('21:30:00', '21:01:00'), text.replace('21:30:00', '21:34:00'),
                '{"target_date":"other",' + text[1:]]:
        manifest.write_text(raw)
        assert ctx.collect(DAY, control, logs, analysis, NOW)['status'] == 'unverified'
    manifest.write_text(text)
    (analysis / '_prediction_snapshots' / 'other').mkdir()
    (analysis / '_prediction_snapshots' / 'other' / 'manifest.json').write_text(text)
    assert ctx.collect(DAY, control, logs, analysis, NOW)['reason'] == 'unbound_or_unreadable_snapshot'
    other = analysis / '_prediction_snapshots' / 'other' / 'manifest.json'
    other.write_text(text.replace('production', 'final_refresh'))
    assert ctx.collect(DAY, control, logs, analysis, NOW)['status'] == 'context_available'
