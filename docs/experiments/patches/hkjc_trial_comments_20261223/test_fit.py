import itertools
import numpy as np
import fit


def test_conditional_top3_matches_enumeration():
    eta = np.array([.3, -.4, 1.1, 0., .7, -1.])
    L, p, C = fit.race_terms(eta)
    combos = list(itertools.combinations(range(6), 3)); q = np.array([np.exp(eta[list(c)].sum()) for c in combos])
    assert np.isclose(L, np.log(q.sum())); q /= q.sum()
    I = np.array([[i in c for i in range(6)] for c in combos], float)
    assert np.allclose(p, q @ I) and np.allclose(C, (I * q[:, None]).T @ I - np.outer(p, p))


def _rows(flip=False):
    rng = np.random.default_rng(1); rows = []
    for y in (2020, 2021, 2022, 2023):
        for k in range(12):
            pos = list(rng.permutation(8) + 1)
            if flip and y == 2023:
                pos = pos[::-1]
            hs = [{'n': j + 1, 'pos': int(p), 'raw': float(60 + rng.normal() - p / 4), 'debut': False} for j, p in enumerate(pos)]
            tr = [dict(easy=j == 1, hard=False, good=j < 3, bad=j == 4, slow=False, order=j + 1, comment='x', day='2020-01-01') if j < 5 else None for j in range(8)]
            rows.append({'date': f'{y}-10-{k+1:02d}', 'horses': hs, 'picks': list(range(1, 9)), 'trial': tr})
    return rows


def test_later_seasons_do_not_change_earlier_scores_and_no_trial_is_neutral():
    a, b = fit.build(_rows(), [], 't1'), fit.build(_rows(True), [], 't1')
    src = _rows()
    for x, y, s in zip(a, b, src):
        if s['date'] < '2023':
            assert x['horses'] == y['horses']
        assert all(abs(h['raw'] - o['raw']) < 1e-6 for h, o, t in zip(x['horses'], s['horses'], s['trial']) if t is None)
