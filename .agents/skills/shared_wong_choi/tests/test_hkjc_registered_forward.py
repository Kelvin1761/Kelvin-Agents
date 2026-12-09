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
                'born': '2026-12-31T00:00:00+00:00', 'dsl': obj,
                'family_id': obj['family'], 'family_digest': 'digest', 'prob_mapping': {}}
    raw = json.dumps(manifest).encode(); sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / 'learning' / 'arms' / 'hkjc-test'; folder.mkdir(parents=True)
    (folder / (sha + '.json')).write_bytes(raw)
    class FakeChain:
        def __init__(self, *args): pass
        def locked(self): return nullcontext()
        def verify(self): return [{'event': 'register', 'arm_id': 'hkjc-test',
                                   'manifest_sha256': sha, 'at': manifest['registered_at']}]
    monkeypatch.setattr(learning_chain, 'Chain', FakeChain)
    monkeypatch.setattr(learning_proposer, 'validate_hkjc_prob_mapping', lambda *a: None)
    monkeypatch.setattr(learning_quota, 'validate_manifest_unit', lambda *a: None)
    monkeypatch.setattr(learning_registry, 'verify_registered_frozen', lambda *a: None)
    monkeypatch.setattr(dsl, 'read_family', lambda *a, **kw: {'sha256': 'digest', 'members': [member]})
    arms, rejected, error = forward.registered(tmp_path)
    assert error is None and not rejected and arms['hkjc-test']['manifest_sha256'] == sha
