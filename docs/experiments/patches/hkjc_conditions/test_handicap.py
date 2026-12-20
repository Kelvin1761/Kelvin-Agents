import copy
import math

import pytest
import handicap


def event(day, race=1, winner=1):
    prior = {'date': '2021-08-01', 'grade': 3, 'rating': 65,
             'weight': 125, 'trainer': 'T', 'jockey': 'J', 'finish': 4}
    def runner(n, probability, finish, grade):
        return {'id': f'H{race}{n}', 'n': n, 'rank': n, 'draw': n,
                'p': probability, 'finish': finish, 'rating': 60,
                'weight': 120, 'trainer': 'T', 'jockey': 'J',
                'prev': dict(prior, grade=grade), 'prev2': None}
    return {'date': day, 'race': race, 'venue': '沙田', 'track': 'Turf',
            'distance': 1200, 'course': 'C', 'grade': 4,
            'runners': [runner(1, .4, 1 if winner == 1 else 2, 3),
                        runner(2, .6, 1 if winner == 2 else 2, 4)]}


def test_lag_same_day_and_probability_normalization():
    first = event('2021-09-02')
    same_day = event('2021-09-02', 2)
    later = event('2021-09-03')
    result = handicap.analyse([later, same_day, first])
    day1 = result['daily_logloss']['2021-09-02']
    assert day1 == pytest.approx([2, -2 * math.log(.4), -2 * math.log(.4)])
    # Two previous drops, each residual .6; two roles with shrinkage.
    adjusted = .4 + 1.2 / 82
    expected = -math.log(adjusted / (adjusted + .6))
    assert result['daily_logloss']['2021-09-03'] == pytest.approx([1, -math.log(.4), expected])
    assert result['diagnostics']['overall']['class_drop']['count'] == 3
    assert "'T'" not in str(result) and 'H11' not in str(result)


def test_incomplete_unverified_and_prior_date_rejected():
    race = event('2021-09-02')
    race['runners'][1]['p'] = None
    out = handicap.analyse([race])
    assert not out['daily_logloss']
    assert out['evidence']['races_missing_probability'] == 1
    invalid = event('2021-09-02')
    invalid['runners'][0]['prev']['date'] = '2021-09-02'
    with pytest.raises(ValueError):
        handicap.analyse([invalid])
    bad = event('2024-08-01')
    with pytest.raises(ValueError):
        handicap.analyse([bad])


def test_invalid_probability_sum_and_two_rating_drops():
    race = event('2021-09-02')
    race['runners'][0]['prev2'] = dict(race['runners'][0]['prev'], date='2021-07-01', rating=70)
    race['runners'][1]['p'] = .5
    out = handicap.analyse([race])
    assert out['evidence']['races_invalid_probability_sum'] == 1
    assert not out['daily_logloss']
    assert not out['diagnostics']
    race['runners'][1]['p'] = .6
    assert handicap.analyse([race])['diagnostics']['overall']['two_rating_drops']['count'] == 1


@pytest.mark.parametrize('why',['missing','multiple_winners'])
def test_incomplete_race_is_not_in_descriptive_residuals(why):
    race = event('2021-09-02')
    if why == 'missing':
        race['runners'][1]['p'] = None
    else:
        race['runners'][1]['finish'] = 1
    out = handicap.analyse([race])
    assert not out['diagnostics'] and not out['daily_logloss']
