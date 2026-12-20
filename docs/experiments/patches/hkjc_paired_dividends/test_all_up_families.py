import itertools
from pathlib import Path
import math
import sys
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import all_up_families as a


@pytest.mark.parametrize('values', [(0, 2, 0), (2, 3, 4), (1.2, 1.05, 1.6), (0, 0, 0), (1, 1, 1)])
def test_equal_capital_matches_independent_line_enumeration(values):
    legs = {n: [math.prod(v) for v in itertools.combinations(values, n)] for n in (1, 2, 3)}
    result = a.bets(*(math.fsum(l)/len(l) for l in legs.values()))
    families = {'3x1': (3,), '3x3': (2,), '3x4': (2,3), '3x6': (1,2), '3x7': (1,2,3), 'singles': (1,)}
    for key, indices in families.items():
        lines = [r for n in indices for r in legs[n]]
        assert result[key] == pytest.approx(sum(lines)/len(lines))


def test_profitable_not_any_return_or_float_tie_and_not_counting_empty_day():
    one = [1, 0., .65, 1, 0., 0.] * 3
    two = [1, 1.+2e-16, 1., 1, 1.+2e-16, 1.] * 3
    three = [1, 6., 1.5, 1, 6., 2.] * 3
    out = a.compare([one, [0]*18, two, three])
    single = out['summary']['WIN']['singles']
    assert single['profitable_days'] == 1 and single['zero_return_days'] == 0 and single['days'] == 3
    assert single['max_drawdown'] == pytest.approx(.35)
    assert out['matrix'][1] == [0]*18 and out['matrix'][2] == [1,0,0]*6
    assert out['matrix'][3] == [1,1,1]*6 and not out['eligible_for_promotion']
    with pytest.raises(ValueError):
        a.replay([one])


@pytest.mark.parametrize('i,val', [(0,0), (0,True), (4,2), (16,3), (8,False), (8,-3), (12,2), (11,float('nan'))])
def test_cannot_silently_move_paired_denominator(i, val):
    row = [1]*18
    row[i] = val
    with pytest.raises(ValueError):
        a.compare([row])
