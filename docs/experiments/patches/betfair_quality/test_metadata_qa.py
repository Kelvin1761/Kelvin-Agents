import importlib.util
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location('metadata_qa', Path(__file__).with_name('metadata_qa.py'))
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)

DAY = '2026-11-07'
START = '2026-11-07T05:00:00Z'
T0 = int(datetime(2026, 11, 7, 5, tzinfo=timezone.utc).timestamp() * 1000)


def payload():
    return {'date': DAY, 'catalogue': [{'market': 'synthetic-secret', 'type': 'WIN', 'start': START}],
        'snapshots': [{'market': 'synthetic-secret', 'start': START, 'ts': T0 - mins * 60000,
                       'status': 'OPEN', 'inplay': False, 'delayed': True} for mins in (65, 16, 6)]}


def test_explicit_dev_required_before_payload_read():
    class Bomb(dict):
        def __iter__(self): raise AssertionError('unapproved payload touched')
    assert qa.audit(DAY, [], Bomb())['reason'] == 'dev_allowlist_required'
    assert qa.audit(DAY, ['2026-11-06'], Bomb())['reason'] == 'dev_allowlist_required'
    assert qa.audit(DAY, ['not-a-date'], Bomb())['reason'] == 'dev_allowlist_required'


def test_canonical_windows_and_no_identity_leakage():
    out = qa.audit(DAY, [DAY], payload())
    assert out['status'] == 'metadata_only'
    assert out['counts']['all_three_windows'] == 1
    assert [out['counts']['window_' + k] for k in ('t60', 't15', 't5')] == [1, 1, 1]
    assert out['counts']['delayed'] == 3 and out['no_outcomes_read']
    assert 'synthetic-secret' not in repr(out) and 'protocol_quality_gates' in out['not_verified']


def test_missing_inplay_cannot_pass_and_timestamp_bounds():
    data = payload()
    data['snapshots'][1]['inplay'] = None
    data['snapshots'][2]['ts'] = True
    out = qa.audit(DAY, [DAY], data)['counts']
    assert out['inplay_unknown'] == 1 and out['invalid_snapshot_time'] == 1
    assert out['all_three_windows'] == 0


def test_duplicate_other_day_bad_status_and_timing():
    data = payload()
    data['catalogue'].append(dict(data['catalogue'][0]))
    out = qa.audit(DAY, [DAY], data)['counts']
    assert out['duplicate_market'] == 1 and out['win_markets'] == 0 and out['all_three_windows'] == 0
    data = payload()
    data['catalogue'][0]['start'] = '2026-11-08T05:00:00Z'
    assert qa.audit(DAY, [DAY], data)['counts']['start_other_day'] == 1
    data = payload()
    data['snapshots'][0]['status'] = 'CLOSED'
    data['snapshots'][1]['start'] = '2026-11-07T05:01:00Z'
    data['snapshots'][2]['inplay'] = True
    counts = qa.audit(DAY, [DAY], data)['counts']
    assert (counts['not_open'], counts['start_mismatch'], counts['inplay_true']) == (1, 1, 1)


def test_price_outcome_names_any_extra_fields_fail_closed():
    for key in ('bsp', 'back', 'win_lose', 'runner_name'):
        data = payload()
        data['snapshots'][0][key] = 'private'
        assert qa.audit(DAY, [DAY], data) == {'status': 'blocked', 'reason': 'projection_fields_invalid'}
    data = payload()
    data['date'] = '2026-11-08'
    assert qa.audit(DAY, [DAY], data)['reason'] == 'projection_scope_invalid'


def test_window_edges_and_no_invented_time():
    data = payload()
    data['snapshots'] = [dict(data['snapshots'][0], ts=T0 - m * 60000) for m in (70, 18, 5)]
    assert qa.audit(DAY, [DAY], data)['counts']['all_three_windows'] == 1
    data['catalogue'][0]['start'] = '2026-11-07T05:00:00'
    assert qa.audit(DAY, [DAY], data)['counts']['invalid_start'] == 1


def test_cli_checks_sealed_allowlist_before_opening_input(tmp_path, monkeypatch, capsys):
    import sys
    import types
    fake = types.ModuleType('learning_split')
    fake.read_split = lambda root, domain: {'keys': ['2026-11-06']}
    monkeypatch.setitem(sys.modules, 'learning_split', fake)
    assert qa.main(['--control-root', str(tmp_path), '--day', DAY,
                    '--metadata', str(tmp_path / 'must-not-open')]) == 2
    out = capsys.readouterr().out
    assert 'dev_allowlist_required' in out and str(tmp_path) not in out


def test_cli_uses_dev_seal_api_and_only_metadata(tmp_path, monkeypatch, capsys):
    import json
    import sys
    import types
    fake = types.ModuleType('learning_split')
    fake.read_split = lambda root, domain: {'keys': [DAY]}
    monkeypatch.setitem(sys.modules, 'learning_split', fake)
    metadata = tmp_path / 'projection.json'
    metadata.write_text(json.dumps(payload()))
    assert qa.main(['--control-root', str(tmp_path), '--day', DAY, '--metadata', str(metadata)]) == 0
    output = capsys.readouterr().out
    assert 'metadata_only' in output and 'synthetic-secret' not in output and str(tmp_path) not in output
