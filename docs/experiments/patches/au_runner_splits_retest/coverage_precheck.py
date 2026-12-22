"""EXP-20261222-34: timestamp feasibility only; never read target outcomes.

This is a source-page upper bound, not a runner join or power assessment.
The existing mobile loader reads previously parsed pages; no alternative parser.
"""
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import sys
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
import au_mobile_sectionals as mobile

START = date(2026, 11, 18)
END = date(2026, 12, 14)
FIRST_SOURCE = date(2026, 11, 17)
SYDNEY = ZoneInfo('Australia/Sydney')


def capture_class(page, target):
    try:
        fetched = datetime.fromisoformat(page['fetched_at'])
        if fetched.utcoffset() is None:
            # Amendment 1: worst possible instant, in the target's Sydney wall clock.
            latest = fetched + timedelta(hours=14)
            capture_day = latest.date()
        else:
            capture_day = fetched.astimezone(SYDNEY).date()
    except (KeyError, TypeError, ValueError, OverflowError):
        return 'fetch_invalid'
    return 'fetch_same_or_future' if capture_day >= target else 'capture_eligible_upper_bound'


def classify(run, page, target):
    try:
        event = date.fromisoformat(run['date'])
    except (KeyError, TypeError, ValueError):
        return 'invalid_source_day'
    if event >= target:
        return 'source_event_same_or_future'
    status = capture_class(page, target)
    if status != 'capture_eligible_upper_bound':
        return status
    fetched = datetime.fromisoformat(page['fetched_at'])
    latest = (fetched + timedelta(hours=14)) if fetched.utcoffset() is None else fetched.astimezone(SYDNEY)
    if latest.date() < event:
        return 'fetch_before_source_event'
    return 'eligible_run_upper_bound'


def audit(root):
    root = Path(root)
    pages = []
    d = FIRST_SOURCE
    while d <= END:
        for page in mobile.load_day(d.isoformat(), root):
            # Reject misplaced records; do not guess which day they belong to.
            if page.get('day') != d.isoformat():
                raise ValueError('page day does not match its directory')
            pages.append(page)
        d += timedelta(days=1)
    page_counts = Counter()
    for page in pages:
        try:
            t = datetime.fromisoformat(page['fetched_at'])
            page_counts['timezone_aware' if t.utcoffset() is not None else 'timezone_unknown'] += 1
        except (KeyError, TypeError, ValueError):
            page_counts['invalid_fetch'] += 1
    counts = Counter()
    d = START
    while d <= END:
        counts.update(capture_class(p, d) for p in pages)
        d += timedelta(days=1)
    return {'source_pages': len(pages), 'page_timestamps': dict(page_counts),
            'page_target_day_pairs': dict(counts), 'target_days': (END - START).days + 1,
            'note': 'Page-day pairs, not runners, events with outcomes, or valid signal coverage.'}


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: coverage_precheck.py AU_RACING_ROOT')
    print(json.dumps(audit(sys.argv[1]), ensure_ascii=False, indent=2, sort_keys=True))
