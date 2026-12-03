import importlib.util
import sys
from datetime import date
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location('fit_m3', HERE / 'fit_m3.py')
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)


def test_forward_fit_never_uses_current_or_future_fold():
    edges = [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)]
    rows = [{'day': date(2025, m, 2), 'x': [1.], 'y': y, 'm2': 0.} for m, y in [(10, 2.), (11, 4.), (12, 100.)]]
    rows.append({'day': date(2026, 1, 2), 'x': [1.], 'y': 1000., 'm2': 0.})
    out, coefs = M.forward_fit(rows, edges)
    assert np.allclose([r['m3'] for r in out], [2., 3., 106./3.])
    assert coefs[1]['train_end'] < coefs[1]['test_start']
    altered = [dict(r, y=99999.) if r['day'] >= edges[1] else r for r in rows]
    _, changed = M.forward_fit(altered, edges)
    assert changed[1]['coef'] == coefs[1]['coef']
    assert changed[2]['coef'] == coefs[2]['coef']


def test_first_fold_no_prior_training_and_bootstrap_is_reproducible():
    edges = [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)]
    rows = [{'day': date(2025, 10, 2), 'x': [1.], 'y': 2., 'm2': 0.},
            {'day': date(2025, 11, 2), 'x': [1.], 'y': 4., 'm2': 0.}]
    out, coefs = M.forward_fit(rows, edges)
    assert coefs[0]['coef'] is None and len(out) == 1
    assert M.metrics(out, np.random.default_rng(1))['ci'] is None
    assert M.metrics([], np.random.default_rng(1))['n'] == 0


def test_bench_uses_only_appearances_before_each_event_including_takeover():
    class Timeline:
        def __init__(self):
            self.teams = {'T': [{'players': {'m': {'status': 'played'}}} for _ in range(10)]}
            self.spells = {'T': [{'m': 'm', 's': 5, 'e': 7}]}
            self.apps = {'p': [(i, 20, i >= 5, 'G') for i in range(10)],
                         'm': [(i, 30, True, 'G') for i in range(5)]}
        def prior(self, abbr, pid, k):
            return [a for a in self.apps[pid] if a[0] < k]
        def lock_roles(self, abbr, m, s):
            return {'takeover': 'p', 'starters': set()}
        def role_of(self, lock, pid):
            return 'takeover'
    tl = Timeline()
    first = {'k': 5, 'absent': {'m'}, 'players': {}}
    returning = {'k': 8, 'absent': set(), 'players': {'m': {'status': 'played'}}}
    new = lambda g: M.features(tl, 'T', g, 'p', True, 'starter_minority_last5')
    assert new(first)[2] == 30
    assert new(returning)[5] == 0  # starts in games 5–7, before return
    assert M.features(tl, 'T', first, 'p', True, 'legacy')[2] == 0
    before = new(first), new(returning)
    tl.apps['p'] = [(i, minutes, (not starter) if i >= 8 else starter, pos)
                    for i, minutes, starter, pos in tl.apps['p']]
    assert (new(first), new(returning)) == before
    tl.apps['p'] = tl.apps['p'][:2]
    assert new(first)[2] == 0  # insufficient history
