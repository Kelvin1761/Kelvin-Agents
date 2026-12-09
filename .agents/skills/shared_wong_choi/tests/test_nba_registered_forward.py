import json

import pytest

import nba_registered_arm
import nba_registered_forward as forward


def arm():
    return {'manifest': {'arm_id': 'nba-test', 'dsl': {'N': 2, 'min_days': 2,
                       'end_date': '2027-01-01'}}, 'manifest_sha256': 'a' * 64}


def leg(day, player='A'):
    return {'date': day, 'game': 'A_B', 'player': player, 'market': 'PTS',
            'line': 10.5, 'side': 'over'}


def test_counts_full_cutoff_day_and_deduplication():
    rows = [leg('2026-12-10'), leg('2026-12-10'), leg('2026-12-11'),
            leg('2026-12-11', 'B'), leg('2026-12-12')]
    counts = forward.forward_counts(arm(), rows, {'unavailable': 1})
    assert (counts['legs'], counts['games'], counts['days']) == (4, 3, 3)
    assert (counts['cutoff'], counts['legs_at_cutoff'], counts['days_at_cutoff']) == ('2026-12-11', 3, 2)
    assert counts['excluded'] == {'unavailable': 1}


def test_conflicting_duplicate_is_rejected():
    with pytest.raises(ValueError, match='conflicting duplicate'):
        forward.forward_counts(arm(), [leg('2026-12-10'), {**leg('2026-12-10'), 'a': 0.5}])


def test_offline_pauses_even_when_ready():
    state = forward.status(arm(), [leg('2026-12-10'), leg('2026-12-11')],
                           {'offline': ['witness'], 'excluded': {}})
    assert state['state'] == 'paused' and not state['ready']
    assert state['outcomes_visible'] is False


def test_pairing_and_immutable_seal(tmp_path):
    frozen = nba_registered_arm.fixed_offset('nba-test', 'hyp_gap', 0.1)
    rows = [{'group': True, 'p_final': 0.5, 'probability_model_id': 'model:1'},
            {'group': False, 'p_final': 0.5, 'probability_model_id': 'model:1'}]
    paired = forward.paired_probabilities(rows, frozen)
    assert paired[0]['b'] == pytest.approx(0.5249791875)
    assert paired[1]['b'] == 0.5
    path = tmp_path / 'sample.json'
    forward.seal_once(path, {'samples': paired})
    forward.seal_once(path, {'samples': paired})
    with pytest.raises(ValueError, match='immutable seal differs'):
        forward.seal_once(path, {'samples': []})
    assert json.loads(path.read_text())['samples'] == paired


def test_resolve_seals_complete_cutoff_day_once_without_results(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from datetime import date
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    rows = [leg('2026-12-10'), leg('2026-12-11'), leg('2026-12-11', 'B'), leg('2026-12-12')]
    calls = []
    def collect(_arm, roots):
        calls.append(roots)
        return (rows if roots else []), {'offline': [], 'excluded': {}}
    monkeypatch.setattr(forward, 'collect', collect)
    assert not forward.resolve_arm(arm(), tmp_path, ('fake-snapshots',), today=date(2026, 12, 11))['ready']
    assert not (tmp_path / 'nba-test.sample.json').exists()
    first = forward.resolve_arm(arm(), tmp_path, ('fake-snapshots',), today=date(2026, 12, 13))
    assert first['ready']
    payload = json.loads((tmp_path / 'nba-test.sample.json').read_text())
    assert len(payload['samples']) == 3 and payload['cutoff_date'] == '2026-12-11'
    before = (tmp_path / 'nba-test.sample.json').read_bytes()
    assert forward.resolve_arm(arm(), tmp_path, ('fake-snapshots',), today=date(2026, 12, 13))['ready']
    assert (tmp_path / 'nba-test.sample.json').read_bytes() == before
    assert len(calls) == 5


def test_resolve_offline_does_not_seal(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(forward, 'collect', lambda *a, **kw: ([], {'offline': ['witness'], 'excluded': {}}))
    assert forward.resolve_arm(arm(), tmp_path, ('offline',))['state'] == 'paused'
    assert not (tmp_path / 'nba-test.sample.json').exists()


def test_registered_loads_verified_nba_arm(tmp_path, monkeypatch):
    import hashlib
    from contextlib import nullcontext
    import learning_arm_dsl as dsl
    import learning_chain
    import learning_quota
    import learning_registry
    template = dsl.TEMPLATES['hyp_gap']
    obj = {key: None for key in dsl.V2_FIELDS}
    obj.update({key: template[key] for key in ('domain', 'direction', 'ruler', 'N', 'min_days', 'params')})
    obj['ruler'] = 'paired_log_loss'
    obj.update(version=2, template_id='hyp_gap', cohort=[template['atom']], family='nba-L4-2027Q1',
               end_date='2027-06-30', sample_unit='leg')
    member = json.loads(json.dumps(dsl.mechanism_key('nba', obj['cohort'], obj['direction'])))
    manifest = {'arm_id': 'nba-test', 'registered_at': '2027-01-01T00:00:00+00:00', 'dsl': obj,
                'family_id': obj['family'], 'family_digest': 'digest',
                'power_report': {'frozen': {'sha256': 'f' * 64, 'delta_logit': 0.1}}}
    raw = json.dumps(manifest).encode()
    sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / 'learning' / 'arms' / 'nba-test'
    folder.mkdir(parents=True)
    (folder / (sha + '.json')).write_bytes(raw)
    class FakeChain:
        def __init__(self, *args): pass
        def locked(self): return nullcontext()
        def verify(self): return [{'event': 'register', 'arm_id': 'nba-test', 'manifest_sha256': sha,
                                   'at': manifest['registered_at']}]
    monkeypatch.setattr(learning_chain, 'Chain', FakeChain)
    monkeypatch.setattr(learning_quota, 'validate_manifest_unit', lambda *a: None)
    monkeypatch.setattr(learning_registry, 'verify_registered_frozen', lambda *a: None)
    monkeypatch.setattr(dsl, 'read_family', lambda *a, **kw: {'sha256': 'digest', 'members': [member]})
    monkeypatch.setattr(nba_registered_arm, 'load_fixed', lambda *a: {'treatment': 'verified'})
    arms, rejected, error = forward.registered(tmp_path)
    assert error is None and not rejected and arms['nba-test']['treatment'] == {'treatment': 'verified'}


def test_status_cli_writes_blind_state_to_control_root(tmp_path, monkeypatch):
    import hypothesis_judge
    import learning_snapshot_observer as observer
    import wongchoi_paths
    monkeypatch.setattr(hypothesis_judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'NBA_ANALYSIS', tmp_path / 'archive')
    monkeypatch.setattr(observer, 'SCHEDULER_ROOT', tmp_path / 'live')
    monkeypatch.setattr(forward, 'registered', lambda root: ({'nba-test': arm()}, [], None))
    monkeypatch.setattr(forward, 'resolve_arm', lambda *a, **kw: forward.status(
        arm(), [], {'offline': [], 'excluded': {}}))
    state = forward.main(['status', '--arm', 'nba-test'])
    saved = json.loads((tmp_path / 'learning' / 'forward' / 'nba' / 'nba-test.json').read_text())
    assert saved == state and saved['outcomes_visible'] is False


def test_snapshot_without_tipoff_seal_is_excluded_not_offline(tmp_path, monkeypatch):
    import hashlib
    import learning_snapshot_observer as observer
    import learning_sealed_extract as sealed
    control = tmp_path / 'control'
    monkeypatch.setattr(observer, 'WITNESS_ROOT', control)
    status = control / 'learning'; status.mkdir(parents=True)
    (status / 'snapshot_observer_status.json').write_text(json.dumps({'nba_live': {'state': 'succeeded'}, 'rows': 0}))
    version = tmp_path / 'live' / '2026-12-20 NBA Analysis' / '_prediction_snapshots' / 'old'
    version.mkdir(parents=True)
    body = b'{}'
    (version / 'Sportsbet_Odds_A_B.json').write_bytes(body)
    (version / 'manifest.json').write_text(json.dumps({'files': [{'name': 'Sportsbet_Odds_A_B.json', 'sha256': hashlib.sha256(body).hexdigest()}]}))
    monkeypatch.setattr(sealed, 'extract_nba_forward', lambda *a, **k: {'samples': [], 'excluded': {}})
    a = arm(); a['manifest']['registered_at'] = '2026-12-10T00:00:00Z'; a['manifest']['dsl']['cohort'] = ['x']; a['treatment'] = {}
    token = observer._FIXED_ROWS.set([])
    try:
        rows, witness = forward._collect_fixed(a, (tmp_path / 'live',))
    finally:
        observer._FIXED_ROWS.reset(token)
    assert witness['offline'] == [] and witness['excluded'].get('no_tipoff_seal') == 1
