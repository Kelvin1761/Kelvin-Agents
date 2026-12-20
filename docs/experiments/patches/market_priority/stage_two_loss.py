"""EXP-20261220-104. Independent first/second exponents, daily dev totals only."""
from itertools import combinations

import numpy as np

from temperature_daily import DAYS, GRID, ONE, START, TOTAL, past_fit


def losses(bases, first, second):
    """W, S|W, Q losses. Q uses both possible orders, never the observed order alone."""
    x = np.asarray(bases)
    if (x.ndim != 2 or not x.shape[0] or x.shape[1] < 4 or x.dtype.kind not in 'iuf'
            or not np.isfinite(x).all() or np.any(x <= 0) or np.any(x >= 1)
            or not np.allclose(x.sum(-1), 1., rtol=0, atol=1e-10)):
        raise ValueError('invalid fields')
    if (first == second or any(isinstance(i, (bool, np.bool_)) or not isinstance(i, (int, np.integer))
                               or not 0 <= i < x.shape[1] for i in (first, second))):
        raise ValueError('invalid finishing order')
    logits = np.log(x.astype(np.float64))[:, None, :] * GRID[None, :, None]
    winners = np.exp(logits - np.logaddexp.reduce(logits, axis=-1, keepdims=True))

    def conditional(i, j):
        denominator = np.logaddexp.reduce(np.delete(logits, i, axis=-1), axis=-1)
        return np.exp(logits[..., j] - denominator)

    ab, ba = conditional(first, second), conditional(second, first)
    pair = winners[..., first, None]*ab[:, None, :] + winners[..., second, None]*ba[:, None, :]
    result = np.concatenate([winners[..., first, None], ab[..., None], pair], axis=2)
    if not np.isfinite(result).all() or np.any(result <= 0) or np.any(result > 1):
        raise ValueError('invalid probability')
    return -np.log(result)


def simulate(counts, repetitions=4096, seed=122104):
    """Synthetic diagnostics. Check whether different second exponents can be detected."""
    n = np.asarray(counts)
    if (n.dtype.kind not in 'iu' or n.shape != (DAYS,) or n.min() < 1 or n.max() > 250
            or n.sum() != TOTAL or type(repetitions) is not int or not 0 < repetitions <= 16384):
        raise ValueError('invalid diagnostic input')
    scale = np.linspace(-1.5, 1.5, 10)
    p = np.exp(.85 * scale / scale.std())
    p /= p.sum()
    ordered = np.array([losses(p[None], i, j)[0] for i, j in combinations(range(10), 2)
                        for i, j in ((i, j), (j, i))])
    stage = ordered[:, :, :2].reshape(len(ordered), -1)
    pair = ordered[:, :, 2:]
    out = {}
    for truth in (ONE, 3):  # 1.00 and 0.75
        rng = np.random.default_rng(seed + truth)
        pmf = np.exp(-ordered[:, ONE, 0] - ordered[:, truth, 1])
        if not np.isclose(pmf.sum(), 1., rtol=0., atol=1e-12):
            raise ValueError('bad ordered probability')
        values, evidence, shared = [], [], []
        for lo in range(0, repetitions, 64):
            m = min(repetitions-lo, 64)
            draw = np.stack([rng.multinomial(int(ni), pmf, size=m) for ni in n], axis=1)
            fit = (draw @ stage).reshape(m, DAYS, len(GRID), 2)
            a, b = past_fit(fit.transpose(3, 0, 1, 2))
            pooled = past_fit(fit.sum(-1))
            dp = ((pair[:, a, b] - pair[:, pooled, pooled]) * draw[:, START:].transpose(2, 0, 1)).sum(0)
            shared.extend(dp.sum(1) / n[START:].sum())
            diff = ((pair[:, a, b] - pair[:, a, a]) * draw[:, START:].transpose(2, 0, 1)).sum(0)
            val = diff.sum(1) / n[START:].sum()
            res = diff - val[:, None] * n[START:]
            se = np.sqrt((res**2).sum(1)*(DAYS-START)/(DAYS-START-1))/n[START:].sum()
            values.extend(val)
            evidence.extend(val + 1.6448536269514722*se < 0)
        out[str(GRID[truth])] = {'delta': float(np.mean(values)), 'frequency': float(np.mean(evidence)),
                                 'against_shared': float(np.mean(shared))}
    return out
