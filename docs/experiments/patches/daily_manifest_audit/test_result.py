import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location('result_probe', Path(__file__).with_name('result_probe.py'))
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def fixture(tmp_path):
    day = '2026-12-19'
    slot = '18:00'
    key = 'wc:tennis:run:2026-12-19:daily:18%3A00'
    path = tmp_path / 'runs' / 'tennis' / day / 'daily' / '18%3A00' / 'attempt-1.json'
    path.parent.mkdir(parents=True)
    manifest = {'schema_version': 'wong-choi-run-manifest/v1', 'domain': 'tennis', 'mode': 'daily',
                'target_date': day, 'scheduled_slot': slot, 'attempt': 1, 'state': 'succeeded',
                'idempotency_key': key, 'run_id': key + ':attempt-1'}
    path.write_text(json.dumps(manifest))
    log = tmp_path / 'daily.stdout'
    result = {'schema_version': 'wong-choi-control-result/v1', 'domain': 'tennis', 'mode': 'daily',
              'target_date': day, 'scheduled_slot': slot, 'state': 'succeeded', 'artifacts': [str(path)]}
    return path, log, manifest, result


def call(path, log):
    return probe.probe(path, log, day='2026-12-19', slot='18:00')


def test_matching_result_does_not_prove_current_or_recovery(tmp_path, capsys):
    path, log, _, result = fixture(tmp_path)
    log.write_text(json.dumps(result) + '\n')
    out = call(path, log)
    assert out == {'code': 'latest_result_matches', 'source_recovery_proven': False, 'current_run_proven': False}
    assert str(tmp_path) not in repr(out)
    probe.main(['--manifest', str(path), '--stdout', str(log), '--day', '2026-12-19', '--slot', '18:00'])
    assert str(tmp_path) not in capsys.readouterr().out


def test_later_other_mode_or_date_masks_earlier_match(tmp_path):
    path, log, _, result = fixture(tmp_path)
    for change in ({'mode': 'card'}, {'target_date': '2026-12-20'}, {'scheduled_slot': '09:00'}):
        later = dict(result, **change)
        log.write_text(json.dumps(result) + '\n' + json.dumps(later) + '\n')
        assert call(path, log)['code'] == 'unverified'
    # Later non-control log text is ignored by the actual matcher.
    log.write_text(json.dumps(result) + '\nordinary unrelated text\n')
    assert call(path, log)['code'] == 'latest_result_matches'


def test_tail_limit_and_unfinished_or_wrong_artifact(tmp_path):
    path, log, _, result = fixture(tmp_path)
    log.write_text(json.dumps(result) + '\n' + 'x' * (256 * 1024 + 1))
    assert call(path, log)['code'] == 'unverified'
    result['artifacts'] = ['private-value']
    log.write_text(json.dumps(result) + '\n')
    assert call(path, log)['code'] == 'unverified'
    log.write_text('{"schema_version":"wong-choi-control-result/v1"')
    assert call(path, log)['code'] == 'unverified'


def test_identity_scope_and_symlinks_fail_closed(tmp_path):
    path, log, manifest, result = fixture(tmp_path)
    log.write_text(json.dumps(result) + '\n')
    manifest['run_id'] = 'different'
    path.write_text(json.dumps(manifest))
    assert call(path, log)['code'] == 'identity_mismatch'
    assert probe.probe(path, log, day='2026-12-19', slot='09:00')['code'] == 'invalid_selection'
    link = tmp_path / 'fake-log'
    link.symlink_to(log)
    assert call(path, link)['code'] == 'invalid_selection'


def test_incomplete_later_json_cannot_rule_out_a_newer_attempt(tmp_path):
    path, log, _, result = fixture(tmp_path)
    log.write_text(json.dumps(result) + '\n' + '{"schema_version":"wong-choi-control-result/v1"')
    # Production matcher skips malformed lines; this is not current-run proof.
    out = call(path, log)
    assert out['code'] == 'latest_result_matches' and out['current_run_proven'] is False
