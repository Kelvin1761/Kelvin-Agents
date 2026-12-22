from datetime import date
from coverage_precheck import classify


def test_same_and_future_event_are_excluded():
    target = date(2026, 12, 10)
    for day in ('2026-12-10', '2026-12-11'):
        assert classify({'date': day}, {'fetched_at': '2026-12-09T03:00:00+11:00'}, target) == 'source_event_same_or_future'


def test_capture_day_and_timezone_boundary():
    target = date(2026, 12, 10)
    page = {'day': '2026-12-08', 'fetched_at': '2026-12-09T23:00:00+11:00'}
    assert classify({'date': '2026-12-08'}, page, target) == 'eligible_run_upper_bound'
    assert classify({'date': '2026-12-08'}, {**page, 'fetched_at': '2026-12-09T23:00:00'}, target) == 'fetch_same_or_future'
    # 14:00 UTC is 01:00 on the following Sydney calendar date.
    assert classify({'date': '2026-12-08'}, {**page, 'fetched_at': '2026-12-09T14:00:00+00:00'}, target) == 'fetch_same_or_future'
    assert classify({'date': '2026-12-08'}, {**page, 'fetched_at': '2026-12-11T01:00:00+11:00'}, target) == 'fetch_same_or_future'


def test_adding_same_day_and_future_pages_does_not_change_eligible_output():
    target = date(2026, 12, 10)
    old = [{'date': '2026-12-08'}]
    added = [{'date': d}
             for d in ('2026-12-10', '2026-12-11')]
    eligible = lambda rows: [p for p in rows if classify(p, {'fetched_at': '2026-12-09T03:00:00+11:00'}, target) == 'eligible_run_upper_bound']
    assert eligible(old) == eligible(old + added)


def test_naive_amendment_strict_boundary():
    target = date(2026, 12, 10)
    run = {'date': '2026-12-08'}
    assert classify(run, {'fetched_at': '2026-12-09T09:59:59'}, target) == 'eligible_run_upper_bound'
    assert classify(run, {'fetched_at': '2026-12-09T10:00:00'}, target) == 'fetch_same_or_future'
