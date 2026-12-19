"""Shared discounted Harville and top-three IPF research formulas."""
import itertools

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import logsumexp


def _project(raw, f, places):
    raw, f = np.asarray(raw), np.asarray(f)
    lower, upper = f + 1e-4, np.full_like(f, 1 - 1e-4)
    if np.any(lower > upper) or lower.sum() > places or upper.sum() < places:
        raise ValueError('infeasible interior target')
    clipped = np.clip(raw, lower, upper)
    lo, hi = 0., 1.
    while np.clip(clipped * hi, lower, upper).sum() < places:
        hi *= 2
    for _ in range(100):
        mid = (lo + hi) / 2
        if np.clip(clipped * mid, lower, upper).sum() < places: lo = mid
        else: hi = mid
    p = np.clip(clipped * ((lo + hi) / 2), lower, upper)
    if abs(p.sum() - places) > 1e-10: raise ValueError('projection')
    return p


def project_top3(raw, f):
    return _project(raw, f, 3)


def project_top2(raw, f):
    return _project(raw, f, 2)


def joint(f, g2, g3=None, g4=None):
    n = len(f)
    if g3 is None:
        order = np.array(list(itertools.permutations(range(n), 2)))
        i, j = order.T
        w2 = f ** g2
        return order, f[i] * w2[j] / (w2.sum() - w2[i])
    order = np.array(list(itertools.permutations(range(n), 3)))
    w2, w3 = f ** g2, f ** g3
    i, j, k = order.T
    p = f[i] * w2[j] / (w2.sum() - w2[i]) * w3[k] / (w3.sum() - w3[i] - w3[j])
    if g4 is not None:
        if n < 4:
            raise ValueError('four places require at least four runners')
        fourth = np.array(list(itertools.permutations(range(n), 4)))
        a, b, c, d = fourth.T
        w4 = f ** g4
        p = np.repeat(p, n - 3) * w4[d] / (w4.sum() - w4[a] - w4[b] - w4[c])
        return fourth, p
    return order, p


def ipf(order, base, f, target, tol=1e-9, max_iter=10000):
    p = base.copy()
    # Projection can land exactly on a feasible boundary: enforce its structural zeros.
    for i in range(len(f)):
        if target[i] <= f[i] + 1e-12:
            p[(order[:, 0] != i) & np.any(order == i, axis=1)] = 0
        if target[i] >= 1 - 1e-12:
            p[~np.any(order == i, axis=1)] = 0
    if p.sum() <= 0: raise ValueError('empty IPF support')
    p /= p.sum()
    # Cyclic exact KL projections onto each binary marginal constraint.
    constraints = None
    for _ in range(max_iter):
        if constraints is None:
            constraints = [(order[:, 0] == i, f[i]) for i in range(len(f))] + [(np.any(order == i, axis=1), target[i]) for i in range(len(f))]
        for mask, desired in constraints:
            current = p[mask].sum()
            if abs(current-desired) < 1e-14: continue
            if current <= 0 or current >= 1 or desired <= 0 or desired >= 1:
                raise ValueError('IPF boundary or zero mass')
            p[mask] *= desired / current
            p[~mask] *= (1 - desired) / (1 - current)
        win = np.bincount(order[:, 0], weights=p, minlength=len(f))
        top = np.bincount(order.ravel(), weights=np.repeat(p, order.shape[1]), minlength=len(f))
        if max(np.max(abs(win-f)), np.max(abs(top-target))) < tol: return p
    raise RuntimeError('IPF did not converge')



def fit_lambdas(train, beta, places=3):
    def objective(g, place):
        total = 0.
        for r in train:
            x = r['x'] * beta
            valid = np.ones(r['n'], dtype=bool)
            valid[r['order'][:place]] = False
            total += logsumexp(g*x[valid]) - g*x[r['order'][place]]
        return total
    out = []
    for place in range(1, places):
        opt = minimize_scalar(objective, args=(place,), bounds=(0, 2), method='bounded', options={'xatol': 1e-9})
        if not opt.success: raise RuntimeError(opt.message)
        out.append(float(opt.x))
    return out
