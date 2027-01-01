"""Race-equal linear objectives and conditional market calibration for EXP-20270102-08."""

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


def standardize(train, test):
    medians = np.zeros(train.shape[1])
    observed = np.isfinite(train).any(axis=0)
    medians[observed] = np.nanmedian(train[:, observed], axis=0)

    def expand(x):
        missing = np.isnan(x)
        return np.column_stack([np.where(missing, medians, x), missing])

    a, b = expand(train), expand(test)
    mean, sd = a.mean(axis=0), a.std(axis=0)
    return tuple(np.ascontiguousarray(np.divide(x - mean, sd, out=np.zeros_like(x), where=sd > 1e-12)) for x in (a, b))


class Fields:
    """Segment operations on consecutive runners of each race."""

    def __init__(self, groups):
        self.starts = np.flatnonzero(np.r_[True, groups[1:] != groups[:-1]])
        self.sizes = np.diff(np.r_[self.starts, len(groups)])
        self.index = np.repeat(np.arange(len(self.starts)), self.sizes)
        if len(np.unique(groups)) != len(self.starts):
            raise ValueError("runners not grouped by race")

    def total(self, x):
        return np.add.reduceat(x, self.starts)

    def logprob(self, scores):
        shifted = scores - np.maximum.reduceat(scores, self.starts)[self.index]
        return shifted - np.log(self.total(np.exp(shifted)))[self.index]


def race_loss(arm, groups, pos):
    fields = Fields(groups)
    count = len(fields.starts)
    if arm == "A0":
        y = (pos <= 3).astype(float)
        weights = 1 / (count * fields.sizes[fields.index])

        def binary(z):
            return weights @ (np.logaddexp(0, z) - y * z), weights * (expit(z) - y)

        return binary

    if arm == "A1":
        left, right, weights = [], [], []
        for start, n in zip(fields.starts, fields.sizes):
            ranks = pos[start : start + n]
            gain = 2 ** np.maximum(0, 4 - ranks) - 1
            discount = np.where(ranks <= 5, 1 / np.log2(1 + ranks), 0)
            i, j = np.where(gain[:, None] > gain)
            # The common ideal DCG cancels in the per-race normalization.
            w = (gain[i] - gain[j]) * np.abs(discount[i] - discount[j])
            weights.extend(w / (count * w.sum()))
            left.extend(start + i)
            right.extend(start + j)
        a, b, w = np.asarray(left), np.asarray(right), np.asarray(weights)

        def pairwise(z):
            diff = z[b] - z[a]
            g = w * expit(diff)
            residual = np.bincount(b, g, minlength=len(z)) - np.bincount(a, g, minlength=len(z))
            return w @ np.logaddexp(0, diff), residual

        return pairwise

    steps = {"A2": 3, "A3": 1}[arm]
    terms = []
    for k in range(1, steps + 1):
        remaining = np.flatnonzero(pos >= k)
        winner = pos[remaining] == k
        subset = Fields(groups[remaining])
        if len(subset.starts) != count or not (subset.total(winner.astype(int)) == 1).all():
            raise ValueError("need unique selected runner in each race")
        terms.append((remaining, winner, subset))

    def conditional(z):
        loss = 0.0
        residual = np.zeros_like(z)
        for remaining, winner, subset in terms:
            lp = subset.logprob(z[remaining])
            loss -= lp[winner].sum()
            residual[remaining] += np.exp(lp) - winner
        return loss / (count * steps), residual / (count * steps)

    return conditional


def optimize(x, loss, *, penalty=0.0, intercept=False):
    def objective(w):
        z = x @ w[: x.shape[1]]
        if intercept:
            z += w[-1]
        value, residual = loss(z)
        slopes = w[: x.shape[1]]
        g = x.T @ residual + penalty * slopes
        return value + 0.5 * penalty * (slopes @ slopes), np.r_[g, residual.sum()] if intercept else g

    result = minimize(
        objective,
        np.zeros(x.shape[1] + int(intercept)),
        method="L-BFGS-B",
        jac=True,
        options={"maxiter": 500, "ftol": 1e-13, "gtol": 1e-8},
    )
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError(f"fit failed: {result.message}")
    return result.x


def allocate(groups, market, no_hk, scores, a0):
    """Use fixed market shares on HK debut, and A0 on untouched fields."""
    fields = Fields(groups)
    result = a0.copy()
    result[no_hk] = market[no_hk]
    mixed = ~no_hk & (fields.total(no_hk.astype(int))[fields.index] > 0)
    if mixed.any():
        mass = fields.total(np.where(no_hk, 0.0, market))[fields.index]
        result[mixed] = np.exp(Fields(groups[mixed]).logprob(scores[mixed])) * mass[mixed]
    return result


def predict_stage2(train, test, label):
    """Fit winner likelihood on previous OOF races only. Inputs already contain log(q)."""
    cols = {"model": [label], "combined": [label, "logq"]} if label != "market" else {"market": ["logq"]}
    fields = Fields(test.race.to_numpy())
    loss = race_loss("A3", train.race.to_numpy(), train.pos.to_numpy())
    preds, fits = {}, {}
    for mode, names in cols.items():
        w = optimize(train[names].to_numpy(), loss)
        preds[mode] = np.exp(fields.logprob(test[names].to_numpy() @ w))
        fits[mode] = w.tolist()
    return preds, fits


def debut_fit(train, test, a0):
    # When a debutant wins, its fixed probability has zero gradient. On an
    # untouched race the A0 parameters are fixed. Both terms are constants.
    mixed = train.groupby("race").no_hk.transform("any")
    veteran_win = ((train.pos == 1) & ~train.no_hk).groupby(train.race).transform("any")
    subset = train.loc[mixed & veteran_win & ~train.no_hk]
    if subset.empty or subset.groupby("race").size().max() < 2:
        beginners = test.groupby("race").no_hk
        if (beginners.any() & (beginners.size() - beginners.sum() > 1)).any():
            raise ValueError("no informative training fields for A4")
        return allocate(
            test.race.to_numpy(), np.exp(test.logq.to_numpy()), test.no_hk.to_numpy(), np.zeros(len(test)), a0
        ), None
    cols = ["A0", "logq"]
    w = optimize(subset[cols].to_numpy(), race_loss("A3", subset.race.to_numpy(), subset.pos.to_numpy()))
    pred = allocate(
        test.race.to_numpy(), np.exp(test.logq.to_numpy()), test.no_hk.to_numpy(), test[cols].to_numpy() @ w, a0
    )
    return pred, w.tolist()
