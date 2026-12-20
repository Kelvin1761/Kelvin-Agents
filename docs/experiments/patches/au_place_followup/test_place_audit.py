import importlib.util
from copy import deepcopy
from pathlib import Path

spec = importlib.util.spec_from_file_location('place_audit', Path(__file__).with_name('place_audit.py'))
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def sample():
    field = {str(i): f'Synthetic {i}' for i in range(1, 6)}
    pi = {v: .4 for v in field.values()}
    pred = {'day': '2026-12-18', 'meeting': 'synthetic-meeting', 'race': 1,
            'arm': 'sb_place_early', 'k': 2, 'field': field,
            'pi': pi, 'f': dict(pi), 'p': dict(pi), 'coefficients': {'alpha': 0, 'beta': 1}}
    existing = {k: pred[k] for k in ('day', 'meeting', 'race', 'arm')}
    existing['status'] = 'settle_error'
    result = {'results': [{'horse_no': i, 'horse_name': f'Synthetic {i}', 'placing': i} for i in range(1, 6)]}
    evidence = {k: pred[k] for k in ('day', 'meeting', 'race')}
    evidence.update(forecast_verified=True, source_verified=True, unique_ledger=True,
                    forecast_sha256='a' * 64, source_sha256='b' * 64, late_scratch='none')
    return pred, existing, result, evidence


def test_matched_only_as_isolated_caller_attested_replay():
    p, old, r, e = sample()
    out = audit.classify(p, old, r, e)
    assert out['reason'] == 'replay_matched_caller_attested' and out['live_replay_status'] == 'matched'
    assert not out['ledger_update_authorized'] and not out['source_proven_here']
    assert 'Synthetic' not in repr(out)


def test_missing_and_evidence_blockers():
    p, old, r, e = sample()
    assert audit.classify(p, old, None, e)['reason'] == 'result_missing'
    e['source_verified'] = False
    assert audit.classify(p, old, r, e)['reason'] == 'source_evidence_unverified'
    e['source_verified'] = True; e['forecast_verified'] = False
    assert audit.classify(p, old, r, e)['reason'] == 'forecast_evidence_unverified'
    e['forecast_verified'] = True; e['race'] = 2
    assert audit.classify(p, old, r, e)['reason'] == 'evidence_identity_mismatch'


def test_missing_runner_wrong_identity_and_duplicate():
    p, old, r, e = sample()
    r['results'].pop()
    assert audit.classify(p, old, r, e)['reason'] == 'runner_missing'
    p, old, r, e = sample(); r['results'][0]['horse_name'] = 'Wrong'
    assert audit.classify(p, old, r, e)['reason'] == 'runner_identity_mismatch'
    p, old, r, e = sample(); r['results'].append(dict(r['results'][0]))
    assert audit.classify(p, old, r, e)['reason'] == 'runner_duplicate'


def test_withdrawal_and_late_scratch_do_not_authorize():
    p, old, r, e = sample(); r['scratched_horse_numbers'] = [5]; r['results'].pop()
    out = audit.classify(p, old, r, e)
    assert (out['reason'], out['live_replay_status']) == ('withdrawal', 'void')
    p, old, r, e = sample(); e['late_scratch'] = 'present'
    out = audit.classify(p, old, r, e)
    assert out['reason'] == 'late_scratch_requires_review' and out['live_replay_status'] == 'matched'
    e['late_scratch'] = 'unknown'
    assert audit.classify(p, old, r, e)['reason'] == 'late_scratch_unknown'


def test_probability_and_podium_failure():
    p, old, r, e = sample(); p['p']['Synthetic 1'] += .01
    assert audit.classify(p, old, r, e)['reason'] == 'prediction_probability_or_schema_invalid'
    p, old, r, e = sample()
    for row in r['results']:
        row['placing'] = None
    out = audit.classify(p, old, r, e)
    assert (out['reason'], out['live_replay_status']) == ('podium_or_result_incomplete', 'settle_error')


def test_existing_void_and_duplicate_ledger_block():
    p, old, r, e = sample(); old['status'] = 'void'
    assert audit.classify(p, old, r, e)['reason'] == 'existing_not_settle_error'
    old['status'] = 'settle_error'; e['unique_ledger'] = False
    assert audit.classify(p, old, r, e)['reason'] == 'ledger_uniqueness_unknown'


def test_dead_heat_uses_unchanged_deployed_rule():
    p, old, r, e = sample(); r['results'][2]['placing'] = 2
    out = audit.classify(p, old, r, e)
    assert out['reason'] == 'replay_matched_caller_attested' and out['live_replay_status'] == 'matched'
