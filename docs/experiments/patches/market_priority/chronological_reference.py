"""Independent chronological implementation. Use with synthetic grids or verified daily totals."""
import numpy as np

from stage_two_blocks import DAYS, ENDPOINTS, GRIDS, SKIP


def selected(daily, weights):
    """Return fitted pairs per future day; no future or embargo row enters selection."""
    x = np.asarray(daily)
    w = np.asarray(weights)
    if (x.shape != (DAYS, 3, GRIDS, ENDPOINTS) or x.dtype.kind not in 'iuf'
            or not np.isfinite(x).all() or x.min() < 0):
        raise ValueError("daily grid")
    if (w.ndim != 2 or w.shape[1] != DAYS or not 1 <= len(w) <= 128
            or w.dtype.kind not in "iu" or w.min() < 0 or w.max() > DAYS):
        raise ValueError('day weights')
    priority = np.array(sorted(range(21), key=lambda i: (abs(i-8), i)))
    penalty = (np.arange(-8., 13.)**2)/32
    prior = np.cumsum(w[:, :78, None, None, None]*x[None, :78, :, :, :2], axis=1)[:, 20:]
    q = np.diagonal(x[:, :, :, 2:], axis1=2, axis2=3)
    direct = np.cumsum(w[:, :78, None, None]*q[:78], axis=1)[:, 20:]

    def choose(z):
        return priority[np.argmin((z+penalty)[..., priority], axis=-1)]
    joint = np.cumsum(w[:, :78, None, None]*x[:78, 0, :, 2:], axis=1)[:, 20:]
    tie = np.array(sorted(range(441), key=lambda k: (
        penalty[k//21]+penalty[k%21], penalty[k//21], k)))
    total = joint + penalty[:, None] + penalty
    best = tie[np.argmin(total.reshape(len(w), 58, -1)[..., tie], axis=-1)]
    return (choose(direct), choose(prior.sum(-1)), choose(prior[:, :, 0, :, 0]),
            choose(prior[:, :, 0, :, 1]), best//21, best % 21)


def reference(daily, n, weights):
    n, w = np.asarray(n), np.asarray(weights)
    direct, pooled, first, second, a, b = selected(daily, w)
    if n.shape != (DAYS,) or n.dtype.kind not in 'iu' or not (1 <= n.min() <= n.max() <= 250):
        raise ValueError("counts")
    days = np.arange(SKIP, DAYS)
    denominator = (n[days]*w[:, days]).sum(1)
    if denominator.min() <= 0:
        raise ValueError("zero future")
    def get(k, i, j):
        return (w[:, days]*daily[days, k, i, j+2]).sum(1)/denominator
    d = [get(k, direct[..., k], direct[..., k]) for k in range(3)]
    p = [get(k, pooled[..., k], pooled[..., k]) for k in range(3)]
    return np.column_stack([d[k]-p[k] for k in range(3)] +
                           [get(0, a, b)-d[0], d[0]-get(0, 8, 8), d[0]-d[1],
                            d[0]-d[2], d[0]-get(0, first, second)])
