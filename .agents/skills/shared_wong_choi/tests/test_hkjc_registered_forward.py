import json
import math

import pytest

from shared_wong_choi import hkjc_registered_forward as forward


def test_paired_probabilities_uses_one_frozen_logit_offset():
    rows = [{'horse_no': 1, 'raw': 70, 'group': True},
            {'horse_no': 2, 'raw': 65, 'group': False},
            {'horse_no': 3, 'raw': 60, 'group': False}]
    result = forward.paired_probabilities(rows, 0.15, -0.1)
    assert sum(row['a'] for row in result) == pytest.approx(1)
    assert sum(row['b'] for row in result) == pytest.approx(1)
    assert result[0]['b'] / result[1]['b'] == pytest.approx(
        result[0]['a'] / result[1]['a'] * math.exp(-0.1))
    assert result[1]['b'] / result[2]['b'] == pytest.approx(result[1]['a'] / result[2]['a'])


@pytest.mark.parametrize('rows', [
    [{'horse_no': 1, 'raw': 1, 'group': True}, {'horse_no': 1, 'raw': 2, 'group': False}],
    [{'horse_no': 1, 'raw': 1, 'group': None}, {'horse_no': 2, 'raw': 2, 'group': False}],
    [{'horse_no': 1, 'raw': float('nan'), 'group': True}, {'horse_no': 2, 'raw': 2, 'group': False}],
])
def test_invalid_field_is_rejected(rows):
    with pytest.raises(ValueError):
        forward.paired_probabilities(rows, 0.15, -0.1)


def test_registered_quarantines_missing_probability_mapping(tmp_path, monkeypatch):
    import hashlib
    import json
    from contextlib import nullcontext
    import learning_chain

    manifest = {'arm_id': 'hkjc-test', 'registered_at': '2026-12-10T00:00:00+00:00',
                'born': '2026-12-09T00:00:00+00:00',
                'dsl': {'domain': 'hkjc', 'version': 2}}
    raw = json.dumps(manifest).encode()
    sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / 'learning' / 'arms' / 'hkjc-test'
    folder.mkdir(parents=True)
    (folder / (sha + '.json')).write_bytes(raw)
    class FakeChain:
        def __init__(self, *args): pass
        def locked(self): return nullcontext()
        def verify(self):
            return [{'event': 'register', 'arm_id': 'hkjc-test',
                     'manifest_sha256': sha, 'at': manifest['registered_at']}]
    monkeypatch.setattr(learning_chain, 'Chain', FakeChain)
    arms, rejected, error = forward.registered(tmp_path)
    assert not arms and error is None
    assert rejected[0]['arm_id'] == 'hkjc-test'
    assert 'needs_resign' in rejected[0]['reason']


def test_registered_chain_failure_stops_source(tmp_path, monkeypatch):
    import learning_chain
    class BrokenChain:
        def __init__(self, *args): raise ValueError('broken chain')
    monkeypatch.setattr(learning_chain, 'Chain', BrokenChain)
    arms, rejected, error = forward.registered(tmp_path)
    assert not arms and not rejected and 'broken chain' in error


def test_registered_accepts_verified_v2_arm(tmp_path, monkeypatch):
    import hashlib
    import json
    from contextlib import nullcontext
    import learning_arm_dsl as dsl
    import learning_chain
    import learning_proposer
    import learning_quota
    import learning_registry

    template = dsl.TEMPLATES['hkjc_draw_one']
    obj = {key: None for key in dsl.V2_FIELDS}
    obj.update({key: template[key] for key in ('domain', 'direction', 'ruler', 'N', 'min_days', 'params')})
    obj.update(version=2, template_id='hkjc_draw_one', cohort=[template['atom']],
               family='hkjc-2027Q1', end_date='2027-06-30', sample_unit='race: meeting|race')
    member = json.loads(json.dumps(dsl.mechanism_key('hkjc', obj['cohort'], obj['direction'])))
    manifest = {'arm_id': 'hkjc-test', 'registered_at': '2027-01-01T00:00:00+00:00',
                'born': '2026-12-31', 'dsl': obj,
                'family_id': obj['family'], 'family_digest': 'digest',
                'prob_mapping': {'source': 'model_probability.v1', 'beta_win': .15,
                                 'beta_source': 'current_model', 'calibration_sha256': 'a' * 64,
                                 'fit_until': '2026-12-30'}}
    raw = json.dumps(manifest).encode(); sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / 'learning' / 'arms' / 'hkjc-test'; folder.mkdir(parents=True)
    (folder / (sha + '.json')).write_bytes(raw)
    class FakeChain:
        def __init__(self, *args): pass
        def locked(self): return nullcontext()
        def verify(self): return [{'event': 'register', 'arm_id': 'hkjc-test',
                                   'manifest_sha256': sha, 'at': manifest['registered_at']}]
    monkeypatch.setattr(learning_chain, 'Chain', FakeChain)
    monkeypatch.setattr(learning_quota, 'validate_manifest_unit', lambda *a: None)
    monkeypatch.setattr(learning_registry, 'verify_registered_frozen', lambda *a: None)
    monkeypatch.setattr(dsl, 'read_family', lambda *a, **kw: {'sha256': 'digest', 'members': [member]})
    arms, rejected, error = forward.registered(tmp_path)
    assert error is None and not rejected and arms['hkjc-test']['manifest_sha256'] == sha


def test_collect_meeting_missing_raw_is_excluded(tmp_path, monkeypatch):
    import json
    import learning_sealed_extract as sealed
    meeting = tmp_path / '2026-12-10 ShaTin'; meeting.mkdir()
    snapshot = meeting / 'snapshot'; snapshot.mkdir()
    logic = {'horses': {'1': {'horse_number': 1, 'python_auto': {}}, '2': {}}}
    (snapshot / 'Race_1_Logic.json').write_text(json.dumps(logic))
    (snapshot / 'manifest.json').write_text(json.dumps({'files': [{'name': 'Race_1_Logic.json'}]}))
    class Core:
        def select_prerace_snapshot(self, *args):
            from datetime import datetime, timezone
            return snapshot, datetime(2026, 12, 10, 0, tzinfo=timezone.utc), datetime(2026, 12, 10, 3, tzinfo=timezone.utc)
        def load_structured_results(self, *args): raise AssertionError('results read')
    monkeypatch.setattr(sealed, 'validate_sealed_extract', lambda *a, **kw: (True, [], {
        'observed_at': '2026-12-10T01:00:00+00:00', 'decision_at': '2026-12-10T00:00:00+00:00',
        'cutoff': '2026-12-10T03:00:00+00:00', 'manifest_sha256': 'a'*64}))
    arm = {'manifest': {'registered_at': '2026-12-09T00:00:00+00:00'}}
    rows, info = forward.collect_meeting(arm, meeting, Core())
    assert rows == [] and info['excluded'] == {'missing_raw': 1}


def test_collect_offline_and_status_paused(monkeypatch):
    from learning_snapshot_observer import WitnessOffline
    monkeypatch.setattr(forward, 'collect_meeting', lambda *args: (_ for _ in ()).throw(WitnessOffline('offline')))
    arm = {'manifest': {'arm_id': 'hk', 'dsl': {'N': 400, 'min_days': 30, 'end_date': '2020-01-01'}}, 'manifest_sha256': 'a'}
    races, sources = forward.collect(arm, ['/tmp/meeting'])
    assert forward.status(arm, races, sources)['state'] == 'paused'
    assert not forward.status(arm, races, sources)['expired']


def test_counts_uses_hong_kong_days():
    arm = {'manifest': {'dsl': {'N': 2, 'min_days': 2}}}
    races = [{'date': day, 'rows': [{'group': True}]} for day in ('2026-12-10', '2026-12-11')]
    counts = forward.forward_counts(arm, races)
    assert counts['cutoff'] == '2026-12-11' and counts['matched_horses'] == 2


def test_seal_once_is_immutable_and_idempotent(tmp_path):
    path = tmp_path / 'sample.json'
    forward.seal_once(path, {'a': 1})
    forward.seal_once(path, {'a': 1})
    with pytest.raises(ValueError, match='immutable'):
        forward.seal_once(path, {'a': 2})
    assert '1' in path.read_text()


def test_main_writes_status(tmp_path, monkeypatch):
    import hypothesis_judge
    import wongchoi_paths
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00',
                        'dsl': {'N': 400, 'min_days': 30, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'verified_observations', lambda **kw: [])
    assert forward.main(['status', '--arm', 'hk'])['state'] == 'collecting'
    assert (tmp_path / 'learning/forward/hkjc/hk.json').is_file()


def test_collect_verified_field_crosses_utc_midnight(tmp_path, monkeypatch):
    import hashlib
    import json
    import learning_snapshot_observer as observer
    import test_learning_time_join as fixture
    atom, key, manifest, sources = fixture._fixture('hkjc')
    doc = json.loads(sources['Race_1_Logic.json'])
    doc['horses']['1'].update(barrier=1, python_auto={'ability_score_raw': 70})
    doc['horses']['2'] = {'horse_number': 2, 'barrier': 2, 'python_auto': {'ability_score_raw': 60}}
    sources['Race_1_Logic.json'] = json.dumps(doc).encode()
    manifest['files'] = [{'name': n, 'sha256': hashlib.sha256(b).hexdigest()} for n, b in sources.items()]
    meeting = tmp_path / key['meeting']; meeting.mkdir()
    snap = meeting / 'snap'; snap.mkdir()
    for name, raw in sources.items(): (snap / name).write_bytes(raw)
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    from datetime import datetime, timezone
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 1, tzinfo=timezone.utc))
    class Core:
        def select_prerace_snapshot(self, *args):
            return snap, datetime(2026, 12, 8, 2, tzinfo=timezone.utc), datetime(2026, 12, 8, 6, tzinfo=timezone.utc)
        def load_structured_results(self, *args): raise AssertionError('results read')
    arm = {'manifest': {'registered_at': '2026-12-07T23:00:00+00:00', 'dsl': {'cohort': ['draw:1檔']},
                        'prob_mapping': {'beta_win': .15}, 'power_report': {'frozen': {'delta_logit': -.1}}}}
    races, info = forward.collect_meeting(arm, meeting, Core())
    assert not info['excluded'] and races[0]['date'] == '2026-12-08'
    assert [r['group'] for r in races[0]['rows']] == [True, False]


def test_main_seals_at_threshold_idempotently(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    import hypothesis_judge
    import wongchoi_paths
    from datetime import date, timedelta
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00',
                        'dsl': {'N': 400, 'min_days': 30, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    races = [{'date': (date(2026, 1, 1) + timedelta(days=i // 14)).isoformat(),
              'meeting': (date(2026, 1, 1) + timedelta(days=i // 14)).isoformat() + ' ShaTin', 'race': i % 14 + 1, 'snapshot_sha256': 'b'*64,
              'rows': [{'group': True}]} for i in range(420)]
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(forward, 'collect', lambda *args: (races, {'offline': [], 'excluded': {}, 'meetings': {}}))
    assert forward.main(['status', '--arm', 'hk'])['state'] == 'ready'
    seal = tmp_path / 'learning/forward/hkjc/hk.sample.json'
    first = seal.read_bytes()
    forward.main(['status', '--arm', 'hk'])
    assert seal.read_bytes() == first


def test_earliest_meeting_cutoff_excludes_late_witness(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    import learning_sealed_extract as sealed
    meeting = tmp_path / 'meeting'; meeting.mkdir()
    snapshot = meeting / 'snapshot'; snapshot.mkdir()
    (snapshot / 'Race_1_Logic.json').write_text('{}')
    (snapshot / 'manifest.json').write_text(json.dumps({'files': [{'name': 'Race_1_Logic.json'}]}))
    class Core:
        def select_prerace_snapshot(self, *args):
            return snapshot, datetime(2026, 12, 10, 1, tzinfo=timezone.utc), datetime(2026, 12, 10, 2, tzinfo=timezone.utc)
    monkeypatch.setattr(sealed, 'validate_sealed_extract', lambda *a, **kw: (True, [], {
        'observed_at': '2026-12-10T02:30:00+00:00', 'decision_at': '2026-12-10T01:00:00+00:00',
        'cutoff': '2026-12-10T03:00:00+00:00'}))
    arm = {'manifest': {'registered_at': '2026-12-09T00:00:00+00:00'}}
    rows, info = forward.collect_meeting(arm, meeting, Core())
    assert not rows and info['excluded'] == {'order': 1}


def test_snapshot_built_before_registration_is_excluded_even_if_witnessed_after(tmp_path, monkeypatch):
    # Sol r2: registered < decision <= witnessed < cutoff.
    import json
    from datetime import datetime, timezone
    import learning_sealed_extract as sealed
    meeting = tmp_path / 'meeting'; meeting.mkdir()
    snapshot = meeting / 'snapshot'; snapshot.mkdir()
    (snapshot / 'Race_1_Logic.json').write_text('{}')
    (snapshot / 'manifest.json').write_text(json.dumps({'files': [{'name': 'Race_1_Logic.json'}]}))
    class Core:
        def select_prerace_snapshot(self, *args):
            return snapshot, datetime(2026, 12, 10, 0, tzinfo=timezone.utc), datetime(2026, 12, 10, 6, tzinfo=timezone.utc)
    monkeypatch.setattr(sealed, 'validate_sealed_extract', lambda *a, **kw: (True, [], {
        'observed_at': '2026-12-10T02:00:00+00:00', 'decision_at': '2026-12-10T00:00:00+00:00',
        'cutoff': '2026-12-10T06:00:00+00:00'}))
    arm = {'manifest': {'registered_at': '2026-12-10T01:00:00+00:00'}}
    rows, info = forward.collect_meeting(arm, meeting, Core())
    assert not rows and info['excluded'] == {'order': 1}


def test_first_seal_and_rerun_report_same_counts(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    # Sol r2: first sealing run must report from the seal, same as reruns.
    import hypothesis_judge
    import wongchoi_paths
    from datetime import date, timedelta
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00',
                        'dsl': {'N': 2, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    races = [{'date': d, 'meeting': d + ' ShaTin', 'race': 1, 'snapshot_sha256': 'b'*64, 'rows': [{'group': True}]}
             for d in ('2026-01-01', '2026-01-01', '2026-01-02')]
    races[1] = dict(races[1], race=2)
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'HK_RACING', tmp_path, raising=False)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(forward, 'collect', lambda *args: (races, {'offline': [], 'excluded': {}, 'meetings': {}}))
    first = forward.main(['status', '--arm', 'hk'])
    again = forward.main(['status', '--arm', 'hk'])
    assert first['state'] == again['state'] == 'ready'
    assert first['counts'] == again['counts']


def test_empty_inventory_pauses_when_witness_offline(monkeypatch):
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'verified_observations', lambda **kw: (_ for _ in ()).throw(observer.WitnessOffline('offline')))
    arm = {'manifest': {'arm_id': 'hk', 'dsl': {'N': 2, 'min_days': 1, 'end_date': '2020-01-01'}}, 'manifest_sha256': 'a'}
    races, sources = forward.collect(arm, [])
    assert forward.status(arm, races, sources)['state'] == 'paused'


def test_expiry_and_sealed_reruns_respect_sample_size(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from datetime import date
    import hypothesis_judge, wongchoi_paths
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-12-01T00:00:00Z',
                        'dsl': {'N': 2, 'min_days': 2, 'end_date': '2026-12-31'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(forward, 'collect', lambda *args: ([], {'offline': []}))
    folder = tmp_path / 'learning/forward/hkjc'
    assert forward.resolve_arm(arm, folder, tmp_path, today=date(2026, 12, 31))['state'] == 'collecting'
    assert forward.resolve_arm(arm, folder, tmp_path, today=date(2027, 1, 1))['state'] == 'expired'
    def read():
        return forward.main(['status', '--arm', 'hk'])
    first = read()
    assert first['state'] == 'expired' and not first['counts_known'] and not read()['ready']

    sample = {'meeting': '2026-12-31 ShaTin', 'race': 1, 'snapshot_sha256': 'b' * 64}
    path = folder / 'hk.sample.json'
    def seal(samples, **fields):
        path.write_text(json.dumps({'arm_id': 'hk', 'manifest_sha256': 'a', 'samples': samples,
                                    'cutoff_date': '2026-12-31', **fields}))
    seal([sample])
    with pytest.raises(ValueError, match='到期標記'):
        read()
    (folder / 'hk.expired.json').unlink()
    for samples in ([sample], [sample, dict(sample, race=2)]):
        seal(samples, counts={'races': 2, 'days': 2})
        with pytest.raises(ValueError, match='樣本封印未達'):
            read()
    valid = [dict(sample, meeting='2026-12-30 HV'), sample]
    seal(valid + [sample])
    with pytest.raises(ValueError, match='race keys'):
        read()
    seal([sample, dict(sample, meeting='2027-01-01 ST')], cutoff_date='2027-01-01')
    with pytest.raises(ValueError, match='sample cutoff'):
        read()
    seal(valid, counts={'days': 1})
    with pytest.raises(ValueError, match='計數.*矛盾'):
        read()
    seal(valid)
    for _ in range(2):
        result = read()
        assert result['ready'] and result['counts']['races'] == result['counts']['days'] == 2


def test_sealed_status_does_not_rescan(tmp_path, monkeypatch):
    import json
    import hypothesis_judge
    import wongchoi_paths
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00',
                        'dsl': {'N': 1, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    folder = tmp_path / 'learning/forward/hkjc'; folder.mkdir(parents=True)
    (folder / 'hk.sample.json').write_text(json.dumps({'arm_id': 'hk', 'manifest_sha256': 'a',
        'cutoff_date': '2026-01-02', 'samples': [{'meeting': '2026-01-02 ShaTin', 'race': 1, 'snapshot_sha256': 'b' * 64}]}))
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path / 'missing')
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(forward, 'collect', lambda *a: (_ for _ in ()).throw(AssertionError('rescanned')))
    result = forward.main(['status', '--arm', 'hk'])
    assert result['state'] == 'ready' and result['counts']['races'] == 1


import pytest


@pytest.mark.parametrize('short', [
    {'state': 'paused', 'reason': 'arm_lock_timeout'},
    {'state': 'expired'},
    {'state': 'paused', 'reason': 'witness offline'},
])
def test_short_states_keep_full_schema_for_tracker(tmp_path, monkeypatch, short):
    # Sol r2: lock timeout / expiry rerun / offline used to drop identity and
    # counts, so the tracker rejected them as `unknown` and lost the reason.
    import hypothesis_judge
    import wongchoi_paths
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00',
                        'dsl': {'N': 400, 'min_days': 30, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a' * 64}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(forward, 'resolve_arm', lambda *a, **k: dict(short))
    result = forward.main(['status', '--arm', 'hk'])
    # Same acceptance rule as hkjc_forward_tracker._registered_tests.
    assert result['arm_id'] == 'hk' and result['manifest_sha256'] == 'a' * 64
    assert result['outcomes_visible'] is False
    assert result['state'] in {'ready', 'collecting', 'paused', 'expired'}
    assert all(type(result['counts'][k]) is int and result['counts'][k] >= 0 for k in ('races', 'days'))
    assert result['state'] == short['state']
    if short.get('reason'):
        assert short['reason'] in result['sources']['offline']


def test_seal_late_writer_and_directory_fsync(tmp_path, monkeypatch):
    import json
    import os
    import stat
    calls = []
    real_fsync = os.fsync
    def record(fd):
        calls.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        return real_fsync(fd)
    monkeypatch.setattr(os, 'fsync', record)
    path = tmp_path / 'unit.json'
    forward.seal_once(path, {'value': 1})
    forward.seal_once(path, {'value': 1})
    with pytest.raises(ValueError, match='immutable seal differs'):
        forward.seal_once(path, {'value': 2})
    assert calls.count(True) == 2
    assert json.loads(path.read_text()) == {'value': 1}


def test_resolve_arm_real_process_lock_timeout(tmp_path):
    import subprocess
    import sys
    folder = tmp_path / 'arms'
    folder.mkdir()
    script = "import fcntl,sys; f=open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); print('locked', flush=True); sys.stdin.readline()"
    proc = subprocess.Popen([sys.executable, '-c', script, str(folder / 'hk.arm.lock')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == 'locked'
        result = forward._resolve_arm({'manifest': {'arm_id': 'hk'}}, folder, tmp_path, timeout=.1)
        assert result == {'state': 'paused', 'reason': 'arm_lock_timeout'}
    finally:
        proc.stdin.write('\n')
        proc.stdin.flush()
        proc.wait(timeout=5)


def test_runner_competing_seal_different_content_errors(tmp_path, monkeypatch):
    import fcntl
    import hypothesis_judge
    import wongchoi_paths
    import learning_snapshot_observer as observer
    from contextlib import nullcontext
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    races = [{'date':'2026-01-02', 'meeting':'2026-01-02 ShaTin', 'race':1, 'snapshot_sha256':'b'*64, 'rows':[{'group':True}]}]
    monkeypatch.setattr(forward, 'collect', lambda *args: (races, {'offline': [], 'excluded': {}, 'meetings': {}}))
    real_flock = fcntl.flock
    def compete(fd, flags):
        real_flock(fd, flags)
        (tmp_path / 'learning/forward/hkjc/hk.sample.json').write_text('{"different":true}')
    monkeypatch.setattr(fcntl, 'flock', compete)
    with pytest.raises(ValueError, match='immutable seal differs'):
        forward.main(['status', '--arm', 'hk'])


def test_runner_directory_fsync_failure_is_error(tmp_path, monkeypatch):
    import os, stat
    import hypothesis_judge, wongchoi_paths
    import learning_snapshot_observer as observer
    from contextlib import nullcontext
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    monkeypatch.setattr(forward, 'collect', lambda *args: ([{'date':'2026-01-02','meeting':'2026-01-02 ShaTin','race':1,'snapshot_sha256':'b'*64,'rows':[{'group':True}]}], {'offline': [], 'excluded': {}, 'meetings': {}}))
    real = os.fsync
    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('disk error')
        return real(fd)
    monkeypatch.setattr(os, 'fsync', fsync)
    with pytest.raises(RuntimeError, match='directory fsync'):
        forward.main(['status', '--arm', 'hk'])


def test_rerun_after_fsync_failure_still_refuses_ready(tmp_path, monkeypatch):
    # Sol r2：上次 link 咗但目錄 fsync 失敗，下次唔可以未確認落盤就報 ready
    import os, stat
    import hypothesis_judge, wongchoi_paths
    import learning_snapshot_observer as observer
    from contextlib import nullcontext
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    monkeypatch.setattr(forward, 'collect', lambda *args: ([{'date':'2026-01-02','meeting':'2026-01-02 ShaTin','race':1,'snapshot_sha256':'b'*64,'rows':[{'group':True}]}], {'offline': [], 'excluded': {}, 'meetings': {}}))
    real = os.fsync
    broken = {'on': True}
    def fsync(fd):
        if broken['on'] and stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('disk error')
        return real(fd)
    monkeypatch.setattr(os, 'fsync', fsync)
    with pytest.raises(RuntimeError, match='directory fsync'):
        forward.main(['status', '--arm', 'hk'])
    assert (tmp_path / 'learning/forward/hkjc/hk.sample.json').exists()
    with pytest.raises(RuntimeError, match='directory fsync'):
        forward.main(['status', '--arm', 'hk'])
    broken['on'] = False
    assert forward.main(['status', '--arm', 'hk'])['state'] == 'ready'


def test_paused_resolve_not_overwritten_by_existing_seal(tmp_path, monkeypatch):
    # Sol r2：等鎖逾時／見證失效 = 今次 paused，唔可以因為封印已存在就蓋成 ready
    import hypothesis_judge, wongchoi_paths
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    folder = tmp_path / 'learning/forward/hkjc'
    folder.mkdir(parents=True)
    def resolve(*a, **k):
        # 另一個 process 喺我哋等鎖期間封咗
        (folder / 'hk.sample.json').write_text(json.dumps({'arm_id': 'hk', 'manifest_sha256': 'a', 'cutoff_date': '2026-01-02',
            'samples': [{'meeting': '2026-01-02 ShaTin', 'race': 1}]}))
        return {'state': 'paused', 'reason': 'arm_lock_timeout'}
    monkeypatch.setattr(forward, 'resolve_arm', resolve)
    assert forward.main(['status', '--arm', 'hk'])['state'] == 'paused'
    # 下一輪：封印已預先存在 → 照封印報 ready
    monkeypatch.setattr(forward, 'resolve_arm', lambda *a, **k: {'state': 'paused', 'reason': 'witness offline'})
    assert forward.main(['status', '--arm', 'hk'])['state'] == 'ready'



def test_collecting_resolve_not_overwritten_by_concurrent_seal(tmp_path, monkeypatch):
    # Sol r3：A 回 collecting 期間 B link 咗封印（未確認落盤），A 唔可以改報 ready
    import hypothesis_judge, wongchoi_paths
    arm = {'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2099-01-01'}}, 'manifest_sha256': 'a'}
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    monkeypatch.setattr(forward, 'registered', lambda root: ({'hk': arm}, [], None))
    folder = tmp_path / 'learning/forward/hkjc'
    folder.mkdir(parents=True)
    def resolve(*a, **k):
        (folder / 'hk.sample.json').write_text(json.dumps({'arm_id': 'hk', 'manifest_sha256': 'a', 'cutoff_date': '2026-01-02',
            'samples': [{'meeting': '2026-01-02 ShaTin', 'race': 1}]}))
        return {'state': 'collecting'}
    monkeypatch.setattr(forward, 'resolve_arm', resolve)
    assert forward.main(['status', '--arm', 'hk'])['state'] != 'ready'
