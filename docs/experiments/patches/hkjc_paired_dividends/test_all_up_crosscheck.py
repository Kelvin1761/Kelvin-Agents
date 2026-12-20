"""Independent synthetic line enumeration; no replay data."""
from itertools import combinations
import math
import random

import pytest
import all_up_families as target


FAMILIES = {
    'singles': (1,), '3x1': (3,), '3x3': (2,),
    '3x4': (2, 3), '3x6': (1, 2), '3x7': (1, 2, 3),
}


def enumerate_basket(legs):
    result = {}
    for name, sizes in FAMILIES.items():
        lines = [math.prod(line) for size in sizes for line in combinations(legs, size)]
        result[name] = math.fsum(lines) / len(lines)
    return result


def row_for(win, place):
    w, p = enumerate_basket(win), enumerate_basket(place)
    def fragment(basket):
        return [1, basket['3x1'], basket['singles'],
                1, basket['3x1'], basket['3x3']]
    x, y = fragment(w), fragment(p)
    mixed = [1 if i in (0, 3) else (x[i] + y[i]) / 2 for i in range(6)]
    return x + y + mixed


def independent_drawdown(values):
    # max cumulative loss from any earlier point, including initial capital 0.
    balances = [0.0]
    for value in values:
        balances.append(balances[-1] + value - 1)
    return max((balances[i] - balances[j] for i in range(len(balances))
                for j in range(i, len(balances))), default=0.0)


def test_independent_six_family_win_place_and_day_matrix():
    rng = random.Random(149)
    pairs = [([0., 0., 0.], [0., 0., 0.]),
             ([1., 1., 1.], [1., 1., 1.]),
             ([2., 0., 3.], [1.2, 1.5, 0.])]
    pairs += [([rng.choice([0., .5, 1., 2., 3.]) for _ in range(3)],
               [rng.choice([0., .5, 1., 2., 3.]) for _ in range(3)]) for _ in range(20)]
    input_rows = [row_for(w, p) for w, p in pairs]
    input_rows.insert(2, [0] * 18)
    report = target.compare(input_rows)
    assert report['matrix'][2] == [0] * 18
    for market, index in (('WIN', 0), ('PLA', 1)):
        for family in FAMILIES:
            expected = [enumerate_basket(pair[index])[family] for pair in pairs]
            out = report['summary'][market][family]
            assert out['days'] == len(pairs)
            assert out['roi'] == pytest.approx(math.fsum(expected) / len(expected) - 1)
            assert out['max_drawdown'] == pytest.approx(independent_drawdown(expected))
            assert out['zero_return_days'] == sum(v == 0 for v in expected)
            assert out['break_even_days'] == sum(math.isclose(v, 1, abs_tol=1e-12, rel_tol=0) for v in expected)
            assert out['profitable_days'] == sum(v > 1 and not math.isclose(v, 1, abs_tol=1e-12, rel_tol=0) for v in expected)
    pair_iter = iter(pairs)
    for input_row, output in zip(input_rows, report['matrix']):
        if input_row[0] == 0:
            continue
        expected_row = []
        pair = next(pair_iter)
        for legs in pair:
            gross = enumerate_basket(legs)
            for family in ('3x1', '3x3', '3x7'):
                expected_row += [1, int(gross[family] > 1 and not math.isclose(gross[family], 1, abs_tol=1e-12, rel_tol=0)),
                                 int(gross['singles'] > 1 and not math.isclose(gross['singles'], 1, abs_tol=1e-12, rel_tol=0))]
        assert output == expected_row
    assert not report['eligible_for_promotion'] and report['nominal_only']


def test_missing_day_zero_returns_and_no_eligible_days():
    out = target.compare([[0]*18, row_for([0, 0, 0], [0, 0, 0])])
    assert out['matrix'][0] == [0]*18
    assert out['matrix'][1] == [1, 0, 0]*6
    for market in ('WIN', 'PLA'):
        for family in FAMILIES:
            assert out['summary'][market][family]['days'] == 1
            assert out['summary'][market][family]['roi'] == -1
            assert out['summary'][market][family]['max_drawdown'] == 1
    empty = target.compare([[0]*18])
    assert empty['summary']['WIN']['3x7']['roi'] is None
    assert empty['summary']['WIN']['3x7']['max_drawdown'] is None


@pytest.mark.parametrize('change', ['badflag', 'mixedflag', 'payout_on_absent', 'unequal_triple',
                                    'unequal_mix', 'negative', 'bool_return', 'nan', 'short'])
def test_invalid_pairings_rejected(change):
    row = row_for([2., 3., 4.], [1.2, 1.5, 1.7])
    if change == 'badflag': row[0] = 2
    elif change == 'mixedflag': row[9] = 0
    elif change == 'payout_on_absent': row = [0]*18; row[1] = 1
    elif change == 'unequal_triple': row[4] += .1
    elif change == 'unequal_mix': row[14] += .1
    elif change == 'negative': row[2] = -1
    elif change == 'bool_return': row[2] = True
    elif change == 'nan': row[1] = float('nan')
    elif change == 'short': row.pop()
    with pytest.raises(ValueError):
        target.compare([row])
