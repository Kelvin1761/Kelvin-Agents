from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[3] / '.agents' / 'skills'
AU = SKILLS / 'au_racing'
sys.path[:0] = list(map(str, (HERE, AU/'au_wong_choi_auto'/'scripts', SKILLS/'shared_racing'/'scripts',
                            AU/'au_daily_auto', AU)))
from prerace_cells import _one_horse, summarize  # noqa: E402
from parse_mobile import SEG  # noqa: E402

DAY = date(2026, 12, 20)
SEAL = datetime(2026, 12, 19, 20, tzinfo=timezone.utc)


def run(k=1, distance=1000, *, blank=False):
    keys = [] if blank else [name for name, (start, _) in SEG.items() if start <= distance]
    return {'date': (DAY-timedelta(days=k)).isoformat(), 'distance': distance,
            'time': distance*.06, 'split': {x: 12 for x in keys}, 'kmh': {x: 60 for x in keys}}


def fixture():
    race = {'seal_time': SEAL, 'completed': SEAL+timedelta(seconds=1), 'jump': SEAL+timedelta(hours=6),
            'observed': SEAL+timedelta(hours=4), 'date': DAY.isoformat(), 'rows': [{'n': 3, 'name': 'Alpha'}],
            'event_id': 404, 'race': 8, 'venue': 'Test Park', 'distance': '1000 m'}
    page = {'venue': 'Test Park', 'race': 8, 'event_id': 404, 'day': DAY.isoformat(),
            'fetched_at': (SEAL-timedelta(seconds=1)).isoformat(),
            'runners': [{'name': 'Alpha', 'number': 3, 'runs': [run()]}]}
    return race, page


def check(r, p, seal=True):
    return summarize(DAY.isoformat(), [r], [p], at_seal=seal)


def test_exact_coverage_and_no_use_in_scoring():
    r, p = fixture()
    data = check(r, p)
    assert data['eligibility'] is False
    n = data['runners']
    for label in ('active', 'matched', 'latest_first', 'any_middle', 'four_last', 'four_both_ends',
                  'four_whole_grid', 'four_whole_at_distance', 'four_cell_Fnsh'):
        assert n[label] == 1
    assert data['target_distances']['1000'] == n


def test_late_pages_only_count_in_observed_summary():
    r, p = fixture()
    p['fetched_at'] = SEAL.isoformat()
    assert check(r, p)['races']['page_unverified_at_cutoff'] == 1
    assert check(r, p, False)['races']['all_matched'] == 1
    p['fetched_at'] = r['observed'].isoformat()
    assert check(r, p, False)['races']['page_unverified_at_cutoff'] == 1
    p['fetched_at'] = r['jump'].isoformat()
    r['observed'] += timedelta(days=1)
    assert check(r, p, False)['races']['page_unverified_at_cutoff'] == 1


def test_ambiguous_runs_do_not_move_fifth_run_to_fourth_or_second_to_first():
    n = _one_horse([run(4), run(3, blank=True), run(2, blank=True), run(1), run(1)], DAY, 1000)
    assert n['any_first'] == n['ambiguous_date'] == 1
    assert not n['latest_first'] and not n['four_first']
    n = _one_horse([{'date': 'not-a-day'}, run()], DAY, 1000)
    assert n['any_last'] and n['order_unverified'] and not n['four_last']


def test_longer_distances_partial_starts_and_same_day_not_early():
    n = _one_horse([run(0), run(-1), run(1, 1201), run(2, 1400), run(3, 1550)], DAY, 1200)
    assert n['four_last'] == n['four_beyond_source'] == 1
    assert n['nonprior_or_invalid'] == 2 and not n['any_first'] and not n['any_whole_grid']
    n = _one_horse([run(2, 1200)], DAY, 1000)
    assert n['any_first'] and not n['any_middle'] and not n['four_whole_at_distance']


def test_total_disagreement_and_invalid_speed_do_not_promote_a_full_grid():
    x = run()
    x['time'] += 1
    assert not _one_horse([x], DAY, 1000)['any_whole_grid']
    x = run()
    x['kmh']['Fnsh'] = 13
    n = _one_horse([x], DAY, 1000)
    assert not n['any_last'] and not n['any_whole_grid']


@pytest.mark.parametrize('kind', ['duplicate_runner', 'duplicate_name', 'different_event', 'blank_page',
                                   'bool_number', 'wrong_name', 'bad_clock', 'duplicate_event'])
def test_no_match_without_exact_evidence(kind):
    r, p = fixture()
    extra = []
    if kind == 'duplicate_runner':
        p['runners'].append(p['runners'][0])
    elif kind == 'duplicate_name':
        p['runners'].append({**p['runners'][0], 'number': 4})
    elif kind == 'different_event':
        p['event_id'] = 405
    elif kind == 'blank_page':
        p = None
    elif kind == 'bool_number':
        p['runners'][0]['number'] = True
    elif kind == 'wrong_name':
        p['runners'][0]['name'] = 'Beta'
    elif kind == 'bad_clock':
        p['fetched_at'] = '2026-12-19T04:00:00'
    elif kind == 'duplicate_event':
        extra = [{**p, 'race': 3}]
    y = summarize(DAY.isoformat(), [r], [p]+extra, at_seal=True)
    assert y['runners']['active'] == 1 and not y['runners'].get('matched')


@pytest.mark.parametrize('kind', ['seal_time', 'completed', 'observed', 'jump', 'race', 'event_id', 'empty'])
def test_malformed_target_cannot_pass(kind):
    r, p = fixture()
    if kind == 'empty':
        r['rows'] = []
    else:
        r[kind] = None
    with pytest.raises(ValueError):
        check(r, p)
