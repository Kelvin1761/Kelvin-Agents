import copy
import pytest
import straight_diagnostic as diagnostic


def race(day, number, distance, winner, grade=4, size=2, p=.6):
    runners = []
    for n in range(1, size + 1):
        finish = 1 if n == winner else (winner if n == 1 else n)
        runners.append({'id': str(n), 'n': n, 'rank': n, 'finish': finish,
                        'p': p if n == 1 else (1-p) / (size-1)})
    return {'date': day, 'race': number, 'venue': '沙田', 'track': 'Turf',
            'distance': distance, 'course': 'C', 'grade': grade, 'runners': runners}


def test_matched_strata_and_complete_day_totals():
    days = ['2021-09-01', '2021-09-02', '2021-09-03']
    events = [race(days[0], 1, 1000, 1), race(days[0], 2, 1200, 2),
              race(days[1], 1, 1000, 2, grade=3)]
    out = diagnostic.analyse(events, days)
    assert out['daily_totals'][days[0]] == pytest.approx([1, 1, .6, 1, 0, .6])
    assert out['daily_totals'][days[2]] == [0, 0, 0, 0, 0, 0]
    assert out['overall']['straight_1000']['races'] == 2
    assert out['standardized']['matched_strata'] == 1
    assert out['standardized']['matched_cohorts']['straight_1000']['races'] == 1
    assert out['standardized']['win_rate_difference'] == pytest.approx(1)
    assert out['standardized']['expected_rate_difference'] == pytest.approx(0)
    assert out['standardized']['residual_rate_difference'] == pytest.approx(1)
    assert len(out['daily_strata'][days[0]]) == 1
    assert not out['eligible_for_promotion']


def test_no_overlap_unknown_grade_and_warmup():
    days = ['2021-08-31', '2021-09-01', '2021-09-02']
    warmup = race(days[0], 1, 1000, 1)
    for r in warmup['runners']:
        r['p'] = None
    events = [warmup, race(days[1], 1, 1000, 1, grade=None),
              race(days[2], 1, 1200, 1, grade=4)]
    out = diagnostic.analyse(events, days)
    assert out['evidence']['warmup_races'] == 1
    assert out['evidence']['unknown_class'] == 1
    assert out['standardized']['status'] == 'no_overlapping_strata'
    assert out['standardized']['win_rate_difference'] is None


def test_missing_or_duplicate_and_season_strata():
    days = ['2021-09-01', '2022-09-01']
    e1 = race(days[0], 1, 1000, 1)
    e2 = race(days[1], 1, 1200, 1)
    assert diagnostic.analyse([e1, e2], days)['standardized']['matched_strata'] == 0
    with pytest.raises(ValueError):
        diagnostic.analyse([e1, copy.deepcopy(e1)], days)
    bad = copy.deepcopy(e1)
    bad['runners'][0]['p'] = None
    with pytest.raises(ValueError):
        diagnostic.analyse([bad], days)


def test_fixed_support_thresholds_and_leave_one_day_out():
    days = [f'2021-09-0{i}' for i in range(1, 7)]
    events = []
    for i, day in enumerate(days[:5]):
        for grade, count in ((4, 5), (3, 3), (2, 2)):
            if i < count:
                events.append(race(day, grade * 10, 1000, 1, grade=grade))
                events.append(race(day, grade * 10 + 1, 1200, 2, grade=grade))
    result = diagnostic.analyse(events, days)
    assert result['standardized']['matched_strata'] == 3
    assert result['support_sensitivity']['2']['matched_strata'] == 3
    assert result['support_sensitivity']['3']['matched_strata'] == 2
    assert result['support_sensitivity']['5']['matched_strata'] == 1
    assert result['support_sensitivity']['5']['matched_cohorts']['straight_1000']['races'] == 5
    assert result['support_sensitivity']['5']['pooled_reference_races'] == 10
    sensitivity = result['leave_one_day_out']['5']
    assert sensitivity['days_omitted'] == 6
    assert sensitivity['valid_omissions'] == 1  # the empty day only
    assert sensitivity['no_overlap_omissions'] == 5
    assert sensitivity['omissions_losing_strata'] == 5
    assert sensitivity['max_strata_lost'] == 1
    assert sensitivity['residual_rate_difference'] == pytest.approx({'min': 1, 'max': 1})


def test_rank_and_finish_permutations_enforced():
    day = '2021-09-01'
    invalid = race(day, 1, 1000, 1, size=3)
    invalid['runners'][2]['rank'] = 9
    with pytest.raises(ValueError, match='incomplete_rank_order'):
        diagnostic.analyse([invalid], [day])
    invalid = race(day, 1, 1000, 1, size=3)
    invalid['runners'][2]['finish'] = 9
    with pytest.raises(ValueError, match='incomplete_finish_order'):
        diagnostic.analyse([invalid], [day])


def test_rank_probability_mismatch_rejected():
    item = race('2021-09-01', 1, 1000, 1, p=.2)
    with pytest.raises(ValueError, match='rank_probability_mismatch'):
        diagnostic.analyse([item], ['2021-09-01'])
