"""EXP-20261220-100. Pure chronological temperature scoring of anonymous totals.

First 21 observed days train the first forecast. The subsequent seven days
are embargoed, as are the seven days preceding every later forecast.
No model state, promotions, forward arms or network access.
"""
import numpy as np


BURN, DELAY, DAYS, TOTAL = 21, 7, 86, 2422
START = BURN + DELAY
GRID = np.arange(60, 161, 5, dtype=float) / 100
ONE = 8
PRIOR = 0.5 * ((GRID - 1) / .20) ** 2
ORDER = np.array(sorted(range(len(GRID)), key=lambda i: (abs(i-ONE), i)))


def past_fit(loss):
    """Vectorised expanding train through t-8. Last two axes are days, grid."""
    x = np.asarray(loss)
    if (x.dtype.kind not in 'fiu' or x.ndim < 2 or x.shape[-2] <= START
            or x.shape[-1] != len(GRID) or not np.isfinite(x).all() or np.any(x < 0)):
        raise ValueError('invalid daily losses')
    fit = np.cumsum(x, axis=-2, dtype=np.float64)[..., BURN-1:-(1+DELAY), :]
    return ORDER[np.argmin((fit + PRIOR)[..., ORDER], axis=-1)]


def simulate(counts, *, repetitions=4096, seed=122100):
    """Precheck with synthetic winners. The sole sample input is counts per day."""
    n = np.asarray(counts)
    if (n.dtype.kind not in 'iu' or n.shape != (DAYS,) or n.min() <= 0
            or n.sum() != TOTAL or not 0 < repetitions <= 16384):
        raise ValueError('unexpected precheck input')
    scale = np.linspace(-1.5, 1.5, 10)
    scale = scale * .85 / scale.std()
    logits = GRID[:, None]*scale
    z = np.log(np.exp(logits).sum(axis=1))
    out = {}
    for j, exponent in enumerate((1., 1.25)):
        truth = np.exp(exponent*scale)
        rng = np.random.default_rng(seed+j)
        draws = np.stack([rng.multinomial(int(size), truth/truth.sum(), size=repetitions)
                          for size in n], axis=1)
        loss = n[:, None]*z - (draws @ scale)[..., None]*GRID
        idx = past_fit(loss)
        test = loss[:, START:]
        diff = np.take_along_axis(test, idx[..., None], axis=2)[..., 0] - test[..., ONE]
        denom = n[START:].sum()
        value = diff.sum(axis=1)/denom
        residuals = diff - value[:, None]*n[START:]
        days = n.size-START
        stderr = np.sqrt((residuals**2).sum(axis=1)*days/(days-1))/denom
        out[str(exponent)] = dict(
            n=int(denom), delta=float(value.mean()),
            frequency=float(np.mean(value+1.6448536269514722*stderr < 0.)))
    return out
