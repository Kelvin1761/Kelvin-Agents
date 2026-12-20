import math

import pytest
import class_probability as model


def race(day, number, winner=1, two=True):
    older = {'date': '2021-07-01', 'grade': 3, 'rating': 70,
             'weight': None, 'trainer': None, 'jockey': None, 'finish': 4}
    previous = dict(older, date='2021-08-01', rating=65)
    def runner(n, p, drop):
        return {'id': f'H{number}_{n}', 'n': n, 'rank': n, 'draw': n, 'p': p,
                'finish': 1 if n == winner else 2, 'rating': 60 if two else 67,
                'weight': None, 'trainer': None, 'jockey': None,
                'prev': dict(previous, grade=3 if drop else 4),
                'prev2': older}
    return {'date': day, 'race': number, 'venue': '沙田', 'track': 'Turf',
            'distance': 1200, 'course': 'C', 'grade': 4,
            'runners': [runner(1, .4, True), runner(2, .6, False)]}


def test_same_day_isolation_and_shared_population():
    first, second, later = race('2021-09-02', 1), race('2021-09-02', 2), race('2021-09-03', 1, two=False)
    result = model.analyse([later, first, second])
    assert result['daily']['2021-09-02'] == pytest.approx([2, -2*math.log(.4), -2*math.log(.4),
                                                          2, -2*math.log(.4), -2*math.log(.4)])
    factor = 27 / 25.8
    adjusted = (.4 * factor) / (.4 * factor + .6)
    day = result['daily']['2021-09-03']
    assert day == pytest.approx([1, -math.log(.4), -math.log(adjusted),
                                 1, -math.log(.4), -math.log(.4)])
    assert result['periods']['overall']['races'] == 3
    assert result['periods']['2021-22']['baseline_brier'] == pytest.approx(3 * (.6**2 + .6**2))
    assert 'H1_1' not in str(result)


def test_exclusions_ties_and_invalid_probabilities():
    missing = race('2021-09-02', 1)
    missing['runners'][0]['p'] = None
    wrong_sum = race('2021-09-02', 2)
    wrong_sum['runners'][0]['p'] = .3
    tie = race('2021-09-02', 3)
    tie['runners'][1]['finish'] = 1
    result = model.analyse([missing, wrong_sum, tie])
    assert result['daily'] == {}
    assert result['evidence']['missing_probability'] == 1
    assert result['evidence']['invalid_probability_sum'] == 1
    assert result['evidence']['nonunique_winner'] == 1


def test_cap_unknown_rating_and_no_drop():
    assert model._factor([1000, 1]) == 1.5
    assert model._factor([0, 1000]) == pytest.approx(2/3)
    item = race('2021-09-03', 1)
    item['runners'][0]['prev2'] = None
    out = model.analyse([item])
    assert out['evidence']['drop_unknown_rating_sequence'] == 1
    item['runners'][0]['prev']['grade'] = 4
    out = model.analyse([item])
    assert out['evidence']['no_confirmed_class_drop'] == 1
    assert not out['daily']
