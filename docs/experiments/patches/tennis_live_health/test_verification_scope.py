import importlib.util
from copy import deepcopy
from pathlib import Path

spec = importlib.util.spec_from_file_location('verification_scope', Path(__file__).with_name('verification_scope.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def case():
    manifest = {'run_id': 'run-2', 'state': 'succeeded', 'started_at': '2026-12-20T01:00:00Z',
                'completed_at': '2026-12-20T02:00:00Z', 'warnings': ['aggregate warning'],
                'operations': [{'detail': {'source_payload': {'source_analyses': [
                    {'date': '2026-12-19', 'stage': 'review', 'errors': [], 'error_count': 0}]}}}]}
    freshness = {'fresh_manifest': True, 'current_run_evidence': True, 'last_exit': 0}
    evidence = [{'run_id': 'run-2', 'date': '2026-12-19', 'source': 'tennisexplorer',
                 'observed_at': '2026-12-20T01:40:00Z', 'outcome': 'validated_data',
                 'source_validated': True, 'source_identity_bound': True, 'valid_rows': 3}]
    return manifest, freshness, evidence


def classify(manifest, freshness, evidence, deployed='2026-12-20T00:00:00Z'):
    return module.classify(manifest, freshness, deployed, target_date='2026-12-19',
                           source='tennisexplorer', evidence=evidence)


def analysis(manifest):
    return manifest['operations'][0]['detail']['source_payload']['source_analyses'][0]


def test_success_is_only_candidate_on_hypothetical_positive_evidence():
    m, f, e = case()
    assert classify(m, f, e)['state'] == 'candidate_recovered'
    assert classify(m, f, [])['reason'] == 'source_success_evidence_missing'
    e[0]['source_validated'] = False
    assert classify(m, f, e)['state'] == 'unknown'


def test_source_error_warning_and_unrelated_warning():
    m, f, e = case()
    a = analysis(m)
    a['errors'] = [{'source': 'tennisexplorer', 'error': 'PRIVATE'}]
    a['error_count'] = 1
    assert classify(m, f, e) == {'state': 'blocked', 'reason': 'target_source_error'}
    a['errors'] = []
    a['error_count'] = 0
    a['warnings'] = [{'source': 'other'}]
    assert classify(m, f, e)['state'] == 'candidate_recovered'
    a['warnings'] = [{'source': 'tennisexplorer', 'message': 'PRIVATE'}]
    assert classify(m, f, e)['reason'] == 'target_source_warning'
    a['warnings'] = ['not attributable']
    assert classify(m, f, e)['state'] == 'unknown'


def test_other_target_or_other_source_never_proves_this_target():
    m, f, e = case()
    e[0]['date'] = '2026-12-18'
    assert classify(m, f, e)['reason'] == 'source_success_evidence_missing'
    e[0]['date'] = '2026-12-19'
    e[0]['source'] = 'other'
    assert classify(m, f, e)['reason'] == 'source_success_evidence_missing'
    analysis(m)['date'] = '2026-12-18'
    assert classify(m, f, e)['reason'] == 'target_review_missing'


def test_retry_order_reload_and_untimed_review_errors():
    m, f, e = case()
    fail = dict(e[0], observed_at='2026-12-20T01:20:00Z', outcome='error')
    assert classify(deepcopy(m), deepcopy(f), [fail, e[0]])['state'] == 'candidate_recovered'
    fail['observed_at'] = '2026-12-20T01:50:00Z'
    assert classify(m, f, [e[0], fail])['reason'] == 'latest_source_error'
    fail['observed_at'] = e[0]['observed_at']
    assert classify(m, f, [e[0], fail])['reason'] == 'retry_order_ambiguous'
    analysis(m).update(errors=[{'source': 'tennisexplorer'}], error_count=1)
    assert classify(m, f, e)['reason'] == 'target_source_error'
    e[0]['run_id'] = 'old-run'
    analysis(m).update(errors=[], error_count=0)
    assert classify(m, f, e)['reason'] == 'source_success_evidence_missing'


def test_empty_late_predeployment_missing_and_naive_times():
    m, f, e = case()
    e[0]['outcome'] = 'empty'
    assert classify(m, f, e)['reason'] == 'empty_or_unverified_source'
    e[0]['observed_at'] = '2026-12-20T02:10:00Z'
    assert classify(m, f, e)['reason'] == 'evidence_outside_run'
    assert classify(m, f, e, deployed='2026-12-20T01:10:00Z')['reason'] == 'pre_deployment_run'
    m['started_at'] = '2026-12-20T01:00:00'
    assert classify(m, f, e)['reason'] == 'invalid_run_clock'
    assert module.classify(None, f, None, target_date='2026-12-19', source='tennisexplorer')['reason'] == 'missing_manifest'


def test_incomplete_run_uncurrent_output_and_malformed_counts():
    m, f, e = case()
    f['current_run_evidence'] = False
    assert classify(m, f, e)['reason'] == 'not_current_fresh_run'
    f['current_run_evidence'] = True
    m['state'] = 'running'
    assert classify(m, f, e)['reason'] == 'run_not_successful'
    m['state'] = 'succeeded'
    analysis(m)['error_count'] = 1
    assert classify(m, f, e)['reason'] == 'unattributed_review_errors'


def test_warning_count_without_structured_warning_does_not_authorize():
    m, f, e = case()
    analysis(m)['warning_count'] = 1
    assert classify(m, f, e)['reason'] == 'unattributed_review_warnings'


def test_corrupt_manifest_fails_closed():
    m, f, e = case()
    m['operations'] = None
    assert classify(m, f, e)['reason'] == 'missing_operations'
