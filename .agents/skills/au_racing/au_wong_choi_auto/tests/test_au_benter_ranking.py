import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_benter_ranking as ranking


def test_combination_and_ranking():
    abilities = {'1': 70, '2': 60, '3': 50}
    quote = {n: {'Sportsbet-FixedWin': p} for n, p in [('1', 3), ('2', 1.8), ('3', 4)]}
    result = ranking.calculate(abilities, quote)
    assert result['ranking'][0] == '2'
    for key in ('f', 'pi', 'p'):
        assert sum(result[key].values()) == pytest.approx(1)
    weights = {n: result['f'][n] ** ranking.ALPHA * result['pi'][n] ** ranking.BETA for n in abilities}
    assert result['p'] == pytest.approx({n: w / sum(weights.values()) for n, w in weights.items()})


def test_invalid_inputs_fail_closed():
    with pytest.raises(ValueError):
        ranking.calculate({'1': 60, '2': math.nan}, {})
    with pytest.raises(ValueError):
        ranking.calculate({'1': 60, '2': 50}, {'1': {'Sportsbet-FixedWin': 2}})
