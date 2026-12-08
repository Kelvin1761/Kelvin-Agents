"""Document the current source/validator interface gap using synthetic bytes.

Real source files are not the normalized evidence envelope. A caller cannot
derive an envelope and reuse the source seal as if it sealed that envelope.
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl


@pytest.mark.parametrize(('domain', 'template', 'key', 'source'), [
    ('au', 'days_ind', {'meeting': '2026-12-08 Test', 'race': 1, 'horse_no': 1},
     {'horses': [{'horse_no': 1, 'days_since_last': 40}]}),
    ('nba', 'hyp_gap', {'date': '2026-12-08', 'game': 'A-B', 'player': 'Lee',
                        'market': 'pts', 'line': 20, 'side': 'over'},
     {'row_type': 'model_obs', 'snapshot_id': 's1', 'p_final': 0.4}),
    ('tennis', 'exclude_game_hcp', {'match_id': 1, 'prop_id': 2},
     {'id': 2, 'match_id': 1, 'market_key': 'player_game_handicap_2.5'}),
])
def test_original_seal_does_not_authenticate_derived_metadata(domain, template, key, source):
    raw = json.dumps(source).encode()
    digest = hashlib.sha256(raw).hexdigest()
    atom = dsl.TEMPLATES[template]['atom']
    version = {'version': 'v1', 'entity_key': key, 'source_field': atom.split(':')[0],
               'source_bytes': raw, 'source_sha256': digest}
    accepted, reasons, _ = dsl.validate_time_evidence(domain, atom, key, [version], {'v1': digest})
    assert not accepted
    assert reasons == ['metadata differs from sealed source']

import learning_sealed_extract as sealed


def _raw(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


def _fixture(domain):
    day = '2026-12-08'
    meeting = day + ' Test'
    logic = _raw({'horses': {'1': {'horse_number': 1, 'days_since_last': 40}}})
    if domain in ('au', 'hkjc'):
        key = {'meeting': meeting, 'race': 1, 'horse_no': 1}
        atom = 'days:隔 36–89 日'
        sources = {'Race_1_Logic.json': logic}
        if domain == 'au':
            sources['Race_Start_Times.json'] = _raw({'meeting': meeting, 'races': {'1': day + 'T14:00:00+11:00'}})
        else:
            sources['Race 1 排位表.md'] = '時間: 14:00\n'.encode()
        event = meeting
    else:
        key = {'date': day, 'game': 'A-B', 'player': 'Lee', 'market': 'pts', 'line': 20, 'side': 'over'}
        atom = 'gap:模型低過模型時隱含 ≥5pp'
        sources = {'Game_A-B_Full_Analysis.md.market_legs.json': _raw({'odds_extraction_time': day + 'T01:00:00Z', 'legs': [{'player': 'Lee', 'market': 'pts', 'line': 20, 'side': 'over', 'p_final': 0.4, 'price': 2.0}]}),
                   'NBA_Tip_Offs.json': _raw({'date': day, 'games': {'A-B': day + 'T05:00:00Z'}})}
        event = day
    manifest = {'schema_version': 1 if domain == 'nba' else 'wong-choi-prediction-snapshot/v1', 'domain': domain, 'event_id': event, 'created_at': day + 'T02:00:00Z', 'append_only': True, 'files': [{'name': n, 'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b)} for n, b in sources.items()]}
    if domain == 'nba':
        manifest['target_date'] = day
        manifest['snapshot_role'] = 'production'
    return atom, key, manifest, sources


def _check(domain, atom, key, manifest, sources):
    return sealed.validate_sealed_extract(domain, atom, key, manifest_bytes=manifest if isinstance(manifest, bytes) else _raw(manifest), sources=sources, extractor_id=domain + '-v1')


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba'])
def test_sealed_extract_accepts_consistent_snapshot(domain):
    atom, key, manifest, sources = _fixture(domain)
    accepted, reasons, ev = _check(domain, atom, key, manifest, sources)
    assert accepted, reasons
    assert ev['anchor'] == 'manifest' and ev['anchor_strength'] == 'file_consistency_only'
    assert ev['manifest_sha256'] == hashlib.sha256(_raw(manifest)).hexdigest()
    assert ev['source_sha256'] == {n: hashlib.sha256(b).hexdigest() for n, b in sources.items()}
    assert ev['extractor_id'] == domain + '-v1' and len(ev['extractor_code_sha256']) == 64
    assert ev['observed_at'] is None and ev['available_at'] and ev['decision_at'] and ev['event_start']


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba'])
def test_reject_tamper_and_unsealed_source(domain):
    atom, key, manifest, sources = _fixture(domain)
    name = next(iter(sources))
    changed = dict(sources, **{name: sources[name] + b' '})
    assert _check(domain, atom, key, manifest, changed)[1] == ['source_hash_mismatch']
    assert _check(domain, atom, key, manifest, dict(sources, extra=b'x'))[1] == ['source_not_in_manifest']
    manifest['files'][0]['sha256'] = '0' * 64
    assert _check(domain, atom, key, manifest, sources)[1] == ['source_hash_mismatch']
    assert sealed.validate_sealed_extract(domain, atom, key, manifest_bytes=manifest, sources=sources, extractor_id=domain + '-v1')[1] == ['invalid_input']


@pytest.mark.parametrize(('domain', 'file', 'reason'), [
    ('au', 'Race_Start_Times.json', 'no_event_start'),
    ('hkjc', 'Race 1 排位表.md', 'missing_sealed_dependency:racecard'),
    ('nba', 'NBA_Tip_Offs.json', 'missing_sealed_dependency:tip_off'),
    ('au', 'Race_1_Logic.json', 'missing_sealed_dependency:logic'),
    ('nba', 'Game_A-B_Full_Analysis.md.market_legs.json', 'missing_sealed_dependency:model_legs'),
])
def test_missing_dependencies(domain, file, reason):
    atom, key, manifest, sources = _fixture(domain)
    del sources[file]
    assert _check(domain, atom, key, manifest, sources)[1] == [reason]


def test_reject_other_cases():
    atom, key, manifest, sources = _fixture('nba')
    assert _check('nba', 'picked:是', key, manifest, sources)[1] == ['atom_unsupported_no_seal']
    assert _check('tennis', 'family:局數讓分', {}, manifest, sources)[1] == ['no_independent_seal']
    assert _check('nba', atom, dict(key, player='Other'), manifest, sources)[1] == ['entity_key_mismatch']
    assert _check('nba', 'band:模型 ≥80%', key, manifest, sources)[1] == ['atom_mismatch']
    manifest['created_at'] = '2026-12-08T05:00:00Z'
    assert _check('nba', atom, key, manifest, sources)[1] == ['invalid_time_order']
    assert _check('nba', atom, key, b'{"domain":"nba","domain":"nba"}', sources)[0] is False
    assert sealed.validate_sealed_extract('nba', atom, key, manifest_bytes=_raw(manifest), sources=sources, extractor_id='bogus')[1] == ['unknown_extractor']


def test_reject_time_and_unsafe_status():
    atom, key, manifest, sources = _fixture('nba')
    manifest['backfilled'] = True
    assert _check('nba', atom, key, manifest, sources)[1] == ['unsafe_status']
    del manifest['backfilled']
    manifest['snapshot_role'] = 'research'
    assert _check('nba', atom, key, manifest, sources)[1] == ['invalid_snapshot_role']
    manifest['snapshot_role'] = 'production'
    manifest['created_at'] = '2026-12-08T00:00:00Z'
    assert _check('nba', atom, key, manifest, sources)[1] == ['odds_after_decision']
    manifest['created_at'] = '2026-12-08T02:00:00'
    assert not _check('nba', atom, key, manifest, sources)[0]
