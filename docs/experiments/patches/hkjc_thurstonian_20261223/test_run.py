import importlib.util
import itertools
from pathlib import Path

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location('thurst_run', Path(__file__).with_name('run.py'))
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
MU, SG = np.array([.8, .3, 0, -.2, -.9]), np.array([.7, 1.4, 1, 1.1, .8])


def test_mass_and_monte_carlo_agreement():
    fl = R.Field(MU, SG)
    t, p = fl.trios()
    assert fl.win().sum() == pytest.approx(1, abs=1e-9) and p.sum() == pytest.approx(1, abs=1e-9)
    assert sum(fl.ordered(*o) for o in itertools.permutations(range(5), 3)) == pytest.approx(1, abs=1e-5)
    assert sum(fl.pair_first_two(i, j) for i, j in itertools.combinations(range(5), 2)) == pytest.approx(1, abs=1e-9)
    n = 400000
    x = MU + SG * np.random.default_rng(0).standard_normal((n, 5))
    o = np.argsort(-x, 1)
    assert fl.ordered(1, 0, 3) == pytest.approx((o[:, :3] == [1, 0, 3]).all(1).mean(), abs=.002)
    assert fl.pair_first_two(0, 1) == pytest.approx(np.isin(o[:, :2], [0, 1]).all(1).mean(), abs=.003)
    rank = o.argsort(1) + 1
    e, v = fl.rank_moments()
    assert e == pytest.approx(rank.mean(0), abs=.01) and v == pytest.approx(rank.var(0), abs=.02)


def test_solver_hits_win_marginal_and_is_permutation_symmetric():
    f = np.array([.35, .25, .2, .12, .05, .02, .01])
    s = np.array([.6, 1.6, 1, 1, 1.3, .8, 1.6])
    mu, fl = R.solve_mu(f, s)
    assert np.abs(fl.win() - f).max() < 1e-6
    perm = np.array([3, 0, 6, 2, 1, 5, 4])
    a, ta = R.thurstone_scores(f, s, [1, 0, 4])
    inv = perm.argsort()
    b, tb = R.thurstone_scores(f[perm], s[perm], [int(inv[i]) for i in (1, 0, 4)])
    assert a == pytest.approx(b, abs=1e-4) and ta == pytest.approx(tb, abs=1e-5)


def make(n_days, sig, seed=1, runners=10, horses=60):
    rng, races = np.random.default_rng(seed), []
    ability = rng.normal(0, .5, horses)
    for d in range(n_days):
        y, m = divmod(8 + d // 6, 12)
        date = f'{2020 + y}-{m + 1:02d}-{d % 6 * 4 + 1:02d}'
        for k in range(3):
            pick = rng.permutation(horses)[:runners]
            x = ability[pick] + sig[pick] * rng.standard_normal(runners)
            pos = (-x).argsort().argsort() + 1
            races.append(dict(date=date, meeting='m', race=k + 1, field=runners,
                              rows=[dict(id=f'H{h}', gap=20, debut=False, raw=float(ability[h] * 10), pos=int(p)) for h, p in zip(pick, pos)]))
    return races


def test_future_results_do_not_change_past():
    races = make(40, np.ones(60))
    a = R.walk(races[:100])
    b = R.walk(races)[:100]
    for u, v in zip(a, b):
        assert u['hist'] == v['hist'] and (u['r2'] is None) == (v['r2'] is None)
        if u['r2'] is not None:
            assert np.array_equal(u['r2'], v['r2'])


def test_same_day_results_are_not_used():
    recs = R.walk(make(30, np.ones(60)))
    seen = {}
    for r in recs:
        if r['r2'] is None:
            continue
        for row, h in zip(r['r']['rows'], r['hist']):
            assert len(h) == sum(d < r['r']['date'] for d in seen.get(row['id'], []))
        for row in r['r']['rows']:
            seen.setdefault(row['id'], []).append(r['r']['date'])


def test_true_spread_is_recovered_and_none_is_not_invented():
    sig = np.where(np.arange(60) % 2, 1.6, .6)
    def corr(s):
        last = {}
        for r in R.walk(make(150, s)):
            for row, h in zip(r['r']['rows'], r['hist']):
                last[int(row['id'][1:])] = np.mean(h) if h else 1.
        est = np.array([last[i] for i in range(60)])
        return est[1::2].mean() - est[::2].mean()
    assert corr(sig) > .3
    assert abs(corr(np.ones(60))) < .2


def test_usable_rejects_dead_heat_and_missing():
    r = make(1, np.ones(60))[0]
    assert R.usable(r) == ''
    r['rows'][0]['pos'] = None
    assert R.usable(r)
