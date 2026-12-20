import copy
from datetime import datetime, timedelta, timezone

import pytest

import prior_quality as p


DAY = '2026-11-23'
SCORE = datetime(2026, 11, 22, 23, tzinfo=timezone.utc)


def fixture():
    runs, lines = [], []
    for i in range(1, 6):
        day = f'2026-11-{23-i:02d}'
        runs.append({'date': day, 'distance': 1000, 'track': 'Test Park',
                     'pos': 1, 'starters': 10,
                     'split': {'400m': 12., '200m': 12., 'Fnsh': 12.},
                     'kmh': {'400m': 60., '200m': 60., 'Fnsh': 60.}})
        lines.append(f'Test Park R2 {day} 1000m cond:Good finish:1/10 '
                     'starters:10 RaceL600:36.0 2nd@800m')
    guide = '[3] Alpha (2)\n' + '\n'.join(lines)
    page = {'day': DAY, 'event_id': 100, 'fetched_at': (SCORE-timedelta(seconds=1)).isoformat(),
            'runners': [{'name': 'Alpha', 'number': 3, 'runs': runs}]}
    reference = p.lpos_avg4(runs, p.formguide_runs(guide)['alpha'], DAY)
    return dict(day=DAY, page=page, formguide=guide, scored_at=SCORE,
                cutoff=SCORE+timedelta(hours=2), event_id=100,
                horse_number=3, horse_name='Alpha', sealed_lpos=reference)


def test_exact_four_and_input_unchanged():
    args = fixture()
    before = copy.deepcopy(args)
    out = p.diagnose(**args)
    assert args == before
    assert out['sealed_replay'] == 'match' and out['same_sample_complete']
    assert out['counts']['contributing_starts'] == out['counts']['quality_accepted'] == 4
    assert out['counts']['prior_not_contributing'] == 1
    assert out['reference_lpos'] == out['same_sample_quality_lpos']
    assert 'Alpha' not in str(out) and '2026-11' not in str(out)


@pytest.mark.parametrize('part,value', [('kmh', .7), ('split', 999), ('split', None)])
def test_bad_selected_start_is_not_replaced_by_fifth(part, value):
    args = fixture()
    args['page']['runners'][0]['runs'][0][part]['400m'] = value
    runs = args['page']['runners'][0]['runs']
    args['sealed_lpos'] = p.lpos_avg4(runs, p.formguide_runs(args['formguide'])['alpha'], DAY)
    out = p.diagnose(**args)
    assert out['sealed_replay'] == 'match' and not out['same_sample_complete']
    assert out['counts']['contributing_starts'] == 4 and out['counts']['quality_accepted'] == 3
    assert out['counts']['invalid_sectionals'] == 1 and out['same_sample_quality_lpos'] is None


def test_duplicate_mobile_and_duplicate_formguide_fail_quality():
    args = fixture()
    runs = args['page']['runners'][0]['runs']
    runs[1] = copy.deepcopy(runs[0])
    args['sealed_lpos'] = p.lpos_avg4(runs, p.formguide_runs(args['formguide'])['alpha'], DAY)
    out = p.diagnose(**args)
    assert out['counts']['duplicate_contributor'] == 2 and not out['same_sample_complete']
    args = fixture()
    args['formguide'] += '\n' + args['formguide'].splitlines()[1]
    out = p.diagnose(**args)
    assert out['counts']['historical_identity_unverified'] == 1


def test_missing_legacy_input_skips_before_four_and_counts_mismatch():
    args = fixture()
    runs = args['page']['runners'][0]['runs']
    runs[0]['kmh']['400m'] = None
    runs[1]['track'] = 'Other Park'
    args['sealed_lpos'] = p.lpos_avg4(runs, p.formguide_runs(args['formguide'])['alpha'], DAY)
    out = p.diagnose(**args)
    assert out['counts']['reference_missing_inputs'] == 1
    assert out['counts']['contributing_starts'] == 4
    assert out['counts']['historical_identity_mismatch'] == 1
    assert out['same_sample_quality_lpos'] is None


def test_future_does_not_enter_and_sealed_mismatch_visible():
    args = fixture()
    future = copy.deepcopy(args['page']['runners'][0]['runs'][0])
    future['date'] = DAY
    args['page']['runners'][0]['runs'].insert(0, future)
    args['sealed_lpos'] += 1
    out = p.diagnose(**args)
    assert out['counts']['nonprior_rows'] == 1 and out['sealed_replay'] == 'mismatch'
    assert out['same_sample_complete']


@pytest.mark.parametrize('change', ['late', 'event', 'cutoff', 'duplicate_runner', 'outside_dev'])
def test_unverified_inputs_rejected(change):
    args = fixture()
    if change == 'late':
        args['page']['fetched_at'] = SCORE.isoformat()
    elif change == 'event':
        args['event_id'] = 101
    elif change == 'cutoff':
        args['cutoff'] = SCORE
    elif change == 'duplicate_runner':
        args['page']['runners'].append(copy.deepcopy(args['page']['runners'][0]))
    else:
        args['day'] = '2026-11-24'
    with pytest.raises(ValueError):
        p.diagnose(**args)
