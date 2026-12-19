"""Read-only bounded NBA recovery metadata; never emits player or slip data."""
import json
from pathlib import Path

DAY = '2026-12-19'
CONTROL = Path('/Users/imac/WongChoiData/WongChoiControl')
LOGS = Path('/Users/imac/wongchoi-scheduler/.agents/skills/nba/nba_daily_auto/logs')
AGGREGATE = Path('/private/tmp/wc-1219-progress/perf-1219-2.json')


def _read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def classify(*, day, timeout, review, board, forward_receipt=None, slips_receipt=None, ai_present=False):
    """Proposed presentation, not a provenance verifier or a production policy.

    Callers must independently authenticate receipts and prevent substitution;
    no candidate receipt below establishes its own trust merely by asserting it.
    """
    review_ok = (review.get('domain') == 'nba' and review.get('date') == day
                 and review.get('reconciled') is True and type(review.get('settled_legs')) is int
                 and review['settled_legs'] > 0
                 and review.get('settled_legs') == review.get('total_legs')
                 and review.get('unsettled_featured') == 0 and review.get('markdown_exists') is True)
    board_ok = all(board.get(k) is True for k in ('nba', 'nba_featured'))
    def successful(receipt, kind):
        return (isinstance(receipt, dict) and receipt.get('day') == day
                and receipt.get('kind') == kind and receipt.get('status') == 'complete'
                and receipt.get('evidence_verified') is True)
    forward = successful(forward_receipt, 'forward_tracker')
    slips = (successful(slips_receipt, 'independent_reconcile')
             and slips_receipt.get('independent') is True
             and slips_receipt.get('result') == 'matched'
             and slips_receipt.get('difference_count') == 0
             and slips_receipt.get('incomplete_count') == 0)
    return {'original_timeout': timeout if type(timeout) is bool else None,
            'review': 'reconciled_metadata' if review_ok else 'unverified',
            'roi_board': 'day_covered' if board_ok else 'unverified',
            'forward': 'verified' if forward else 'unverified',
            'independent_reconcile': 'verified' if slips else 'unverified',
            'ai_review': 'present_unchecked' if ai_present else 'missing',
            'note': 'receipt provenance must be authenticated before classification'}


def inspect():
    run_dir = CONTROL / 'runs/nba/2026-12-19/postgame/postgame-20261219-18-30'
    manifest = _read(run_dir / 'attempt-1.json')
    timeout = (any(x.get('status') == 'adapter_timeout' for x in manifest.get('operations', []) if isinstance(x, dict))
               if manifest and isinstance(manifest.get('operations'), list) else None)
    review_path = CONTROL / 'reviews/nba' / (DAY + '.json')
    data = _read(review_path)
    recon, summary = data.get('reconciliation', {}), data.get('summary', {})
    review = {'domain': data.get('domain'), 'date': data.get('date'),
              'reconciled': recon.get('ok'), 'settled_legs': recon.get('legs_settled'),
              'total_legs': summary.get('legs'), 'unsettled_featured': recon.get('featured_unsettled'),
              'markdown_exists': (review_path.parent / (DAY + '.md')).is_file()}
    domains = _read(CONTROL / 'roi_board.json').get('domains', {})
    board = {kind: (domains.get(kind, {}).get('day') == DAY or
                    (str(domains.get(kind, {}).get('day') or '') > DAY and DAY in domains.get(kind, {}).get('days', {})))
             for kind in ('nba', 'nba_featured')}
    logs = [_read(LOGS / name) for name in ('run-20261219-183005-postgame.json', 'run-20261219-213006-postgame.json')]
    forward_steps = [s for log in logs for s in log.get('steps', []) if s.get('step') == 'forward_tracker']
    slips_steps = [s for log in logs for s in log.get('steps', []) if s.get('step') == 'slips_shadow']
    fboard = _read(CONTROL / 'forward_tests/nba.json')
    agg = _read(AGGREGATE)
    result = classify(day=DAY, timeout=timeout, review=review, board=board,
                      ai_present=(review_path.parent / (DAY + '.ai.json')).is_file())
    result['observed'] = {'forward_step_statuses': [s.get('status') for s in forward_steps],
                          'slips_step_statuses': [s.get('status') for s in slips_steps],
                          'forward_board_updated_at': fboard.get('updated_at'),
                          'forward_board_test_count': len(fboard.get('tests') or []),
                          'review_generated_at': data.get('generated_at'),
                          'reconcile_aggregate_status': agg.get('status') if agg.get('day') == DAY else None,
                          'reconcile_difference_count': agg.get('difference_count') if agg.get('day') == DAY else None,
                          'reconcile_incomplete_count': len(agg.get('incomplete', [])) if agg.get('day') == DAY else None}
    return result


if __name__ == '__main__':
    print(json.dumps(inspect(), ensure_ascii=False, indent=2))
