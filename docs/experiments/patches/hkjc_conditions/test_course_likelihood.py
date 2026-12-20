import math
import random

import pytest
import straight_calibration as cal


def _gradient(history, a):
    result = -25 * (a - 1)
    for logs, winner in history:
        p = cal.distribution(logs, a)
        result += logs[winner] - sum(q*x for q, x in zip(p, logs))
    return result


def test_slope_matches_independent_bisection():
    rng = random.Random(146)
    for _ in range(200):
        history = []
        for _ in range(rng.randrange(1, 80)):
            p = rng.uniform(.02, .98)
            history.append(([math.log(p), math.log1p(-p)], rng.randrange(2)))
        lo, hi = .5, 1.5
        for _ in range(100):
            mid = (lo + hi) / 2
            if _gradient(history, mid) > 0:
                lo = mid
            else:
                hi = mid
        assert cal.slope(history) == pytest.approx((lo+hi)/2, abs=1e-8)
    assert cal.slope([]) == 1


def race(day, number, distance, winner=1):
    runners = [{'id': 'A', 'n': 1, 'rank': 1, 'finish': winner,
                'p': .7},
               {'id': 'B', 'n': 2, 'rank': 2, 'finish': 3-winner,
                'p': .3}]
    return {'date': day, 'race': number, 'venue': '沙田', 'track': 'Turf',
            'distance': distance, 'grade': 4, 'course': 'C', 'runners': runners}


def test_same_day_history_and_loss_columns():
    dates = ['2021-09-01', '2021-09-02', '2021-09-03']
    events = [race(dates[0], 1, 1000, 1), race(dates[0], 2, 1000, 2),
              race(dates[0], 3, 1200, 2), race(dates[1], 1, 1000, 1)]
    result = cal.analyse(events, dates)
    assert result['history'][dates[0]] == {'1000': [0, 1], '1200': [0, 1], 'turf': [0, 1]}
    assert result['history'][dates[1]]['1000'][0] == 2
    assert result['history'][dates[1]]['turf'][0] == 3
    first = result['matrix'][0]
    assert [first[i] for i in range(0, 18, 3)] == [2, 2, 2, 2, 1, 1]
    assert first[1] == pytest.approx(-math.log(.7)-math.log(.3))
    assert first[2] == pytest.approx(first[1])
    assert first[4] == pytest.approx(.18+.98)
    assert first[5] == pytest.approx(first[4])
    assert first[7] == pytest.approx(first[8])
    assert result['matrix'][2] == [0] * 18
    reordered = cal.analyse(list(reversed(events)), dates)
    assert reordered == result


def test_pooled_history_uses_prior_other_turf():
    dates = ['2021-09-01', '2021-09-02']
    result = cal.analyse([race(dates[0], 1, 1400, 2), race(dates[1], 1, 1000, 1)], dates)
    assert result['history'][dates[1]]['turf'][0] == 1
    assert result['history'][dates[1]]['1000'] == [0, 1]
    assert result['matrix'][1][0] == result['matrix'][1][6] == 1


def test_future_outcome_cannot_change_earlier_days():
    dates = ['2021-09-01', '2021-09-02', '2021-09-03']
    prefix = [race(dates[0], 1, 1000, 1), race(dates[0], 2, 1400, 2),
              race(dates[1], 1, 1000, 2), race(dates[1], 2, 1200, 1)]
    one = cal.analyse(prefix + [race(dates[2], 1, 1000, 1)], dates)
    two = cal.analyse(prefix + [race(dates[2], 1, 1000, 2)], dates)
    assert one['matrix'][:2] == two['matrix'][:2]
    assert one['history'] == two['history']
    day = one['matrix'][1]
    a = one['history'][dates[1]]['1000'][1]
    expected_top = .7**a / (.7**a + .3**a)
    assert day[1] == pytest.approx(-math.log(.3))
    assert day[2] == pytest.approx(-math.log(1-expected_top))
    assert day[4] == pytest.approx(2 * .7**2)
    assert day[5] == pytest.approx(2 * expected_top**2)
    assert day[12] == day[15] == 1
    assert day[13] == pytest.approx(-math.log(.7))
    assert day[16] == pytest.approx(2*.3**2)
