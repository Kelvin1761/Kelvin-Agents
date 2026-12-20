from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paired_mobile_clock import TODAY, _track, combine, current, gather, report


def run(day):
    return {'date': day, 'distance': 1200, 'pos': '1', 'track': 'Cairns', 'kmh': {}, 'split': {}, 'time': 72.}


def test_historical_requires_same_dev_window_and_no_future():
    refs = defaultdict(set)
    counts = Counter()
    rows = [run(d) for d in ('2026-08-04', '2026-08-05', '2026-11-22', '2026-11-23', '2026-12-20')]
    gather(refs, counts, '2026-11-23', [{'name': 'RUN', 'runs': rows}], {'run'})
    assert counts['references'] == 2 and counts['out_of_scope'] == 3
    assert {k[0] for k in refs} == {'2026-08-05', '2026-11-22'}
    assert _track('cairns') == _track('Ladbrokes Cannon Park')
    assert _track('Other Cairns') != _track('Cairns')


def test_repeats_merge_only_on_exact_agreement():
    x, y = defaultdict(set), defaultdict(set)
    row = run('2026-10-03')
    for index in (x, y):
        gather(index, Counter(), TODAY, [{'name': 'RUN', 'runs': [row]}], {'run'})
    assert len(combine(x, y)['2026-10-03', 'run']) == 1
    gather(y, Counter(), TODAY, [{'name': 'RUN', 'runs': [row, row]}], {'run'})
    result, obj = report(combine(x, y), ({}, {}, {}))
    assert result['counts']['conflicting_mobile'] == 1 and not obj.seen
    assert len(x['2026-10-03', 'run']) == 1


@pytest.mark.parametrize('why', ['course', 'distance_rank_or_clock', 'ambiguous_name', 'ambiguous_code'])
def test_reject_before_comparison(why):
    x = defaultdict(set)
    row = run('2026-10-03')
    gather(x, Counter(), TODAY, [{'name': 'RUN', 'runs': [row]}], {'run'})
    old = {'FinalRank': '1', 'IsFinishTimeOfficial': 'true'}
    entry = (_track('Cairns') if why != 'course' else 'another', 2,
             1250 if why == 'distance_rank_or_clock' else 1200, 'A', old)
    result, obj = report(x, ({('2026-10-03', 'run'): [entry]},
                             {'run': {'A', 'B'} if why == 'ambiguous_name' else {'A'}},
                             {('2026-10-03', 'A'): 2 if why == 'ambiguous_code' else 1}))
    assert result['counts'][why] == 1 and not obj.seen


def test_pre_off_only():
    now = datetime(2026, 12, 20, 0, tzinfo=timezone.utc)
    targets = [dict(event_id=4, venue='Track', date=TODAY, race=1, completed=now,
                    jump=now+timedelta(seconds=30), rows=[{'n': 5, 'name': 'Ab'}])]
    page = dict(day=TODAY, venue='Track', race=1, event_id=4,
                fetched_at=(now-timedelta(seconds=1)).isoformat(),
                runners=[{'number': 4, 'name': 'Ab', 'runs': []}])
    x, counts = current(targets, [page], now)
    assert counts['number_mismatch'] == 1 and not x
    page['fetched_at'] = now.isoformat()
    with pytest.raises(ValueError):
        current(targets, [page], now)
    with pytest.raises(ValueError):
        current(targets, [page], now+timedelta(seconds=30))
