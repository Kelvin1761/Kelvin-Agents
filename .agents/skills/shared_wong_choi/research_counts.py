"""Public counts for an intake receipt only. No model, ledger or draft text."""
from collections import Counter

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
STATES = {'blocked_full_dev_unverified', 'blocked_no_dev_adapter', 'pending_review'}


def _n(value):
    if type(value) is not int or not 0 <= value <= 10**10:
        raise ValueError('invalid draft count')
    return value


def counts_for_display(event):
    if (event.get('research_only') is not True or _n(event.get('evaluated')) != 0
            or not isinstance(event.get('counts'), dict)
            or not isinstance(event.get('worklist'), dict)
            or event['worklist'].keys() != set(DOMAINS)):
        raise ValueError('invalid intake event')
    totals = Counter()
    display = {}
    for domain in DOMAINS:
        row = event['worklist'][domain]
        if not isinstance(row, dict) or not isinstance(row.get('statuses'), dict):
            raise ValueError('missing domain counts')
        total = _n(row.get('total'))
        comparable = _n(row.get('fingerprint_comparable'))
        unavailable = _n(row.get('fingerprint_unavailable'))
        duplicate = _n(row.get('duplicate_rows'))
        statuses = row['statuses']
        if (not statuses.keys() <= STATES or sum(map(_n, statuses.values())) != total
                or comparable + unavailable != total or duplicate > max(0, comparable - 1)
                or _n(row.get('recorded_underpowered')) > total):
            raise ValueError('inconsistent domain totals')
        totals.update(statuses)
        display[domain] = {'drafts': total, 'duplicate': duplicate, 'uncomparable': unavailable,
                           'evidence': statuses.get('blocked_full_dev_unverified', 0),
                           'history': statuses.get('blocked_no_dev_adapter', 0),
                           'review': statuses.get('pending_review', 0)}
    if dict(totals) != {k: _n(v) for k, v in event['counts'].items()}:
        raise ValueError('intake counts differ')
    n = _n(sum(totals.values()))
    if event.get('status') != ('blocked_no_verified_full_dev' if n else 'empty'):
        raise ValueError('unexpected intake state')
    return {'drafts': n, 'evaluated': 0, 'domains': display}
