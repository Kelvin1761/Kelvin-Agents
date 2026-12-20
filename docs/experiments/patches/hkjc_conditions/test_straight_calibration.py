import copy
import math
import pytest
import straight_calibration as c


def course(d, race, dist, won=True, q=.7):
    return dict(date=d, race=race, grade=4, venue='沙田', track='Turf', distance=dist,
        runners=[{'id': str(n), 'n': n, 'rank': n, 'finish': n if won else 3-n,
                  'p': q if n == 1 else 1-q} for n in (1, 2)])


def test_mle_sign_bounds_and_unique_solution():
    logs = [math.log(.8), math.log(.2)]
    assert c.slope([]) == 1
    assert c.slope([(logs, 1)] * 300) == .5
    assert c.slope([(logs, 0)] * 300) == 1.5
    for winner in (0,1):
        a = c.slope([(logs, winner)] * 3)
        assert (a > 1) == (winner == 0)
        q = c.distribution(logs, a)
        assert sum(q) == pytest.approx(1)
        assert q[0] > q[1]
        assert 3 * (logs[winner] - sum(p*x for p,x in zip(q, logs))) == pytest.approx(25 * (a-1))


def test_same_day_results_do_not_train_model_or_move_order():
    days = ['2021-09-01', '2021-09-02', '2021-09-04', '2021-09-07']
    events = [course(days[0], 2, 1000, False), course(days[0], 1, 1000), course(days[0], 3, 1400, False),
              course(days[1], 1, 1000, False), course(days[1], 2, 1200), course(days[-1], 1, 1200)]
    original = copy.deepcopy(events)
    report = c.analyse(events, days)
    assert events == original and c.analyse(events[::-1], days) == report
    x = report['history']
    assert x[days[0]] == {'1000': [0, 1.], 'turf': [0, 1.]}
    assert x[days[1]]['1000'][0] == 2 and x[days[1]]['turf'][0] == 3
    assert x[days[1]]['1200'] == [0, 1.]
    assert x[days[-1]]['1200'][0] == 1
    assert report['matrix'][2] == [0]*18
    assert report['matrix'][0][::3] == [2,2,2,2,0,0]
    assert report['matrix'][1][::3] == [1]*6
    assert report['summary']['overall_1000']['wins'] == 1
    events[3] = course(days[1], 1, 1000, True)
    changed = c.analyse(events, days)
    assert changed['history'][days[1]] == x[days[1]]
    assert changed['history'][days[-1]]['turf'] != x[days[-1]]['turf']


def test_partial_inputs_fail_closed():
    d = '2021-09-01'
    event = course(d, 1, 1200)
    for runner in event['runners']:
        runner['p'] = None
    with pytest.raises(ValueError):
        c.analyse([event], [d])
    with pytest.raises(ValueError):
        c.analyse([course(d,1,1000), course(d,1,1200)], [d])
