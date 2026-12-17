import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_exotic_probability as exotic


def test_same_day_before_cutoff_and_power(tmp_path):
    path = tmp_path / 'Odds.json'
    def snap(at, odds):
        return {'captured_at': at, 'races': {'1': {str(i): {'Sportsbet-FixedWin': x} for i, x in enumerate(odds, 1)}}}
    path.write_text(json.dumps({'snapshots': [snap('2026-11-19T10:00:00+11:00', [2, 3, 4, 5]),
                         snap('2026-11-20T10:00:00+11:00', [2, 3, 4, 5]),
                         snap('2026-11-20T10:30:00+11:00', [2, 3, 4, 5])]}))
    actual = exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 4])
    assert actual == pytest.approx(exotic.devig.power([2, 3, 4, 5]).probabilities)
    assert exotic.early_market(path, '2026-11-21', 1, [1, 2, 3, 4]) is None
    assert exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 9]) is None


def test_probabilities_preserve_mass_and_fit_cutoff():
    fit = {'fit_until': '2026-11-19', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    dist = exotic.probabilities([1, 2, 3, 4, 5], [.3, .25, .2, .15, .1], None, fit, '2026-11-20')
    for rows in dist.values():
        assert sum(rows.values()) == pytest.approx(1)
    assert len(exotic.top_five(dist['quinella'])) == 5
    with pytest.raises(ValueError, match='strictly prior'):
        exotic.probabilities([1, 2, 3, 4, 5], [.3, .25, .2, .15, .1], None, fit, '2026-11-19')


def test_fit_excludes_same_day_and_dead_heats(monkeypatch):
    monkeypatch.setattr(exotic, 'early_market', lambda *args: np.array([.4, .3, .2, .1]))
    seen = []
    def fit(rows, beta, places):
        seen.extend(rows)
        return [.8, .7, .6]
    monkeypatch.setattr(exotic, 'fit_lambdas', fit)
    def race(day, positions):
        return {'date': day, 'meeting': day, 'race': 1,
                'rows': [{'n': i, 'name': str(i), 'pos': p} for i, p in enumerate(positions, 1)]}
    races = [race('2026-11-18', [1, 2, 3, 4]), race('2026-11-19', [1, 2, 2, 4]),
             race('2026-11-20', [1, 2, 3, 4])]
    fit_result = exotic.fit_before(races, '2026-11-20', {r['meeting']: 'unused' for r in races})
    assert fit_result['n_races'] == 1 and fit_result['fit_until'] == '2026-11-18'
    assert fit_result['coverage']['invalid_result'] == 1
    assert len(seen) == 1
