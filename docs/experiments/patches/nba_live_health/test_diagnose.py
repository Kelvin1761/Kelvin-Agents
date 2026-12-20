from diagnose import classify

DAY = '2026-12-19'
REVIEW = {'domain': 'nba', 'date': DAY, 'reconciled': True, 'settled_legs': 20,
          'total_legs': 20, 'unsettled_featured': 0, 'markdown_exists': True}
BOARD = {'nba': True, 'nba_featured': True}


def apply(**kwargs):
    return classify(day=DAY, timeout=True, review=REVIEW, board=BOARD, **kwargs)


def test_recovered_report_does_not_erase_failure_or_prove_missing_steps():
    status = apply()
    assert status['original_timeout'] is True
    assert status['review'] == 'reconciled_metadata' and status['roi_board'] == 'day_covered'
    assert status['forward'] == status['independent_reconcile'] == 'unverified'
    assert status['ai_review'] == 'missing'


def test_recovery_receipts_are_same_day_complete_and_distinct():
    forward = {'day': DAY, 'kind': 'forward_tracker', 'status': 'complete', 'evidence_verified': True}
    slips = {'day': DAY, 'kind': 'independent_reconcile', 'status': 'complete', 'evidence_verified': True,
             'independent': True, 'result': 'matched', 'difference_count': 0, 'incomplete_count': 0}
    status = apply(forward_receipt=forward, slips_receipt=slips)
    assert status['forward'] == status['independent_reconcile'] == 'verified'
    assert status['original_timeout'] is True
    for mutation in ({'day': '2026-12-20'}, {'status': 'failed'}, {'evidence_verified': False}):
        assert apply(forward_receipt={**forward, **mutation})['forward'] == 'unverified'
    for mutation in ({'independent': False}, {'result': 'incomplete'}, {'incomplete_count': 1},
                     {'difference_count': 1}, {'day': '2026-12-18'}):
        assert apply(slips_receipt={**slips, **mutation})['independent_reconcile'] == 'unverified'


def test_missing_malformed_or_stale_evidence_is_not_a_success():
    for change in ({'date': '2026-12-18'}, {'total_legs': 19}, {'settled_legs': None},
                   {'unsettled_featured': 1}, {'markdown_exists': False}, {'reconciled': False}):
        result = classify(day=DAY, timeout=None, review={**REVIEW, **change}, board=BOARD)
        assert result['review'] == 'unverified' and result['original_timeout'] is None
    assert classify(day=DAY, timeout=True, review=REVIEW, board={'nba': True})['roi_board'] == 'unverified'


def test_current_runtime_health_missing_steps_gap_is_reproducible(tmp_path, monkeypatch):
    import json
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(root / '.agents/scripts'))
    import runtime_health
    logs = tmp_path / 'nba_daily_auto' / 'logs'
    logs.mkdir(parents=True)
    control = tmp_path / 'control'
    out = control / 'reviews' / 'nba'
    out.mkdir(parents=True)
    (out / (DAY + '.json')).write_text(json.dumps({'domain': 'nba', 'date': DAY,
        'summary': {'legs': 20}, 'reconciliation': {'ok': True, 'legs_settled': 20, 'featured_unsettled': 0}}))
    (out / (DAY + '.md')).write_text('synthetic review')
    (control / 'roi_board.json').write_text(json.dumps({'domains': {
        'nba': {'day': DAY}, 'nba_featured': {'day': DAY}}}))
    record = {'steps': [{'step': 'settlement_evidence', 'status': 'created'},
                        {'step': 'market_ledger', 'status': 'ok', 'action': 'settle'}]}
    monkeypatch.setattr(runtime_health, '_logs_for_attempt', lambda *args: [(1, record)])
    runs = [{'state': 'success', 'start': 1, 'seconds': 10, 'target': DAY}]
    current = runtime_health._postgame(logs, control, runs, now=12)
    # Existing behaviour, documented as a gap: no forward/reconcile success
    # exists in this synthetic log, but a positive result is currently emitted.
    assert current['runtime']['code'] == 'verified'
    corrected = classify(day=DAY, timeout=False, review=REVIEW, board=BOARD)
    assert corrected['forward'] == corrected['independent_reconcile'] == 'unverified'
