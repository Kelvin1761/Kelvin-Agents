"""Fold-fitted full-range distributions and four pre-registered SGM comparisons."""

import itertools
import math
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit

STATS = ("PTS", "REB", "AST", "FG3M")
TOP = dict(zip(STATS, (90, 40, 32, 18)))
EDGES = np.array([0, 6, 10, 14, 18, 21, 24, 27, 30, 33, 36, 39, 100])
RISK = ("early", "blowout", "foul", "volatility")


def milestone(tails):
    lines = [i for i, p in enumerate(tails) if i and 0.65 <= p <= 0.88]
    return min(lines, key=lambda i: (abs(tails[i] - 0.765), i)) if lines else None


def adjust(tails, offset):
    t = np.array(tails, dtype=float, copy=True)
    use = (0 < t) & (t < 1)
    t[use] = expit(logit(t[use]) + offset)
    return t


def calibrate_mixture(count, rate, minutes_probability, mids):
    """Fit count likelihood on the previous season, integrating forecast exposure at every observation."""
    from legacy_nb import apply
    from scipy.special import logsumexp
    from scipy.stats import nbinom

    means = rate[:, None] * mids[None, :]
    log_weight = np.log(np.maximum(minutes_probability, 1e-15))

    def objective(q):
        mu, k = apply(q, means)
        density = nbinom.logpmf(count[:, None], k, k / (k + mu))
        return -logsumexp(log_weight + density, axis=1).mean() + 1e-4 * q[3] ** 2

    fitted = minimize(
        objective, [0.0, 1.0, 1.5, 0.3], method="L-BFGS-B", bounds=[(-3, 3), (0.1, 3), (-3, 7), (-2, 2)]
    )
    if not fitted.success or not np.isfinite(fitted.fun):
        raise ValueError("previous-season count mixture calibration failed")
    return fitted.x


def base_fit(data, year, dest, device="cpu"):
    """EXP-47 fit/calibrate/mixture. Validation and all booster labels precede the target season."""
    import xgboost as xgb
    from legacy_nb import calibrate

    F = [k for k in data if k.startswith("z_")]
    X = data[F].to_numpy(dtype="float32")
    act = data.MIN.to_numpy(float)
    season = data.year.to_numpy()
    train = (season < year - 1) & (act > 0)
    valid = (season == year - 1) & (act > 0)
    past = train | valid
    if not train.any() or not valid.any():
        raise ValueError("incomplete training seasons")
    params = dict(
        tree_method="hist",
        device=device,
        eta=0.04,
        max_depth=6,
        min_child_weight=60,
        subsample=0.7,
        colsample_bytree=0.5,
        reg_lambda=5.0,
        seed=47,
        max_bin=128,
        nthread=2,
    )

    # These scenario values are known before every game, including every training game.
    # The final 39+ scenario is 42 minutes. No realised minute goes into X or a booster margin.
    mids = np.array([3, 8, 12, 16, 19.5, 22.5, 25.5, 28.5, 31.5, 34.5, 37.5, 42.0])

    def fit(name, objective, label, *, margin=None, weight=None, rounds=1500, **kwargs):
        # The same pregame X supplies every booster, in both training and inference.
        def matrix(rows):
            return xgb.DMatrix(
                X[rows],
                label=label[rows],
                weight=None if weight is None else weight[rows],
                base_margin=None if margin is None else margin[rows],
                nthread=2,
            )

        valid_matrix = matrix(valid)
        param = dict(params, objective=objective, **kwargs)
        model = xgb.train(
            param,
            matrix(train),
            rounds,
            evals=[(valid_matrix, "v")],
            early_stopping_rounds=40,
            verbose_eval=False,
        )
        n = model.best_iteration + 1
        prediction = model.predict(valid_matrix, iteration_range=(0, n))
        xgb.train(param, matrix(past), n).save_model(str(dest / (name + ".json")))
        return prediction

    cls = np.clip(np.searchsorted(EDGES, act, side="left") - 1, 0, len(EDGES) - 2)
    pm = fit("minutes", "multi:softprob", cls, rounds=600, num_class=12, eta=0.06)
    meta = dict(year=year, columns=F, mids=mids.tolist(), cal={}, prior={})
    for s in STATS:
        y = data[s].to_numpy(float)
        mu = np.maximum(data["z_rate_s_" + s.lower()].to_numpy(), 0.05)
        rate = np.log(mu / data.z_minutes_s.to_numpy())
        counts = np.bincount(np.minimum(y[past].astype(int), TOP[s]), minlength=TOP[s] + 1) + 0.5
        meta["prior"][s] = (counts[::-1].cumsum()[::-1] / counts.sum()).tolist()
        # Exposure-weighted per-minute count is a response. No function of today's
        # minutes can alter a row of X, its initial margin, or the validation forecast.
        per_minute = np.divide(y, act, out=np.zeros_like(y), where=act > 0)
        v = fit(s + "_two", "count:poisson", per_minute, margin=rate, weight=act / 30.0)
        w = fit(s + "_direct", "count:poisson", y, margin=np.log(mu))
        meta["cal"][s] = [calibrate_mixture(y[valid], v, pm, mids).tolist(), calibrate(y[valid], w).tolist()]
    return meta


def distributions(frame, meta, path):
    """No label/participation column is accessed in inference. Last bin is >= cap."""
    import xgboost as xgb
    from legacy_nb import apply, nb_pmf

    X = frame[meta["columns"]].to_numpy(dtype="float32")

    def load(name):
        model = xgb.Booster(params={"nthread": 2})
        model.load_model(str(path / (name + ".json")))
        model.set_param({"nthread": 2})
        return model

    def predict(model, x, margin=None):
        return model.predict(xgb.DMatrix(x, base_margin=margin, nthread=2))

    pm = predict(load("minutes"), X)
    tails = {}
    for s in STATS:
        mu = np.maximum(frame["z_rate_s_" + s.lower()].to_numpy(), 0.05)
        start = np.log(mu / frame.z_minutes_s.to_numpy())
        q, q3 = meta["cal"][s]
        md = predict(load(s + "_direct"), X, np.log(mu))
        dist = nb_pmf(*apply(q3, md), TOP[s])
        predicted_rate = predict(load(s + "_two"), X, start)
        for j, minutes in enumerate(meta["mids"]):
            conditional = predicted_rate * minutes
            dist += pm[:, j : j + 1] * nb_pmf(*apply(q, conditional), TOP[s])
        dist /= dist.sum(1, keepdims=True)
        tails[s] = np.cumsum(dist[:, ::-1], axis=1)[:, ::-1]
        tails[s][:, 0] = 1.0
    return tails


@dataclass(frozen=True)
class Leg:
    player: int
    team: int
    stat: str
    line: int
    p: float
    l10: float
    risk: tuple
    minutes: float
    state: str
    games: tuple = ()
    mins: tuple = ()


def marginal_fit(games):
    out = {}
    for s in STATS:
        legs = [l for g in games for l in g if l.stat == s and l.state in ("H", "M")]
        if not legs or len({l.state for l in legs}) < 2:
            raise ValueError("missing historical calibration class " + s)
        y = np.array([l.state == "H" for l in legs], float)
        offset = logit([l.p for l in legs])

        def solve(X):
            def obj(w):
                z = offset + X @ w
                return (np.logaddexp(0, z).sum() - y @ z + 2 * w @ w, X.T @ (expit(z) - y) + 4 * w)

            result = minimize(obj, np.zeros(X.shape[1]), jac=True, method="L-BFGS-B")
            if not result.success:
                raise ValueError("calibration failed")
            return result.x.tolist()

        # Both independent arms start at the full-range model. Risk-only arm has no intercept.
        out[s] = [solve(np.ones((len(y), 1)))[0], solve(np.asarray([l.risk for l in legs]))]
    return out


def adjusted(leg, coefs):
    a, b = coefs[leg.stat]
    return [float(expit(logit(leg.p) + delta)) for delta in (a, np.dot(leg.risk, b))]


def pool(legs):
    # One fixed, outcome-blind representative per player; at most 8 for exhaustive selection.
    ordered = sorted(legs, key=lambda l: (abs(l.p - 0.765), l.player, STATS.index(l.stat), l.line))
    chosen = {}
    for leg in ordered:
        chosen.setdefault(leg.player, leg)
    return list(chosen.values())[:8]


def joint_key(combo):
    peers = [(a, b) for a, b in itertools.combinations(combo, 2) if a.team == b.team]
    # Estimate residual co-movement on earlier shared games (opponents included).
    # Shrink the covariance toward zero when a pair seldom met.
    cross = 0.0
    pairs = list(itertools.combinations(combo, 2))
    for a, b in pairs:
        previous = dict(zip(a.games, a.mins))
        products = [
            (previous[g] / max(a.minutes, 1.0) - 1) * (m / max(b.minutes, 1.0) - 1)
            for g, m in zip(b.games, b.mins)
            if g in previous
        ]
        cross += sum(products) / (5 + len(products))
    category = -1 if cross < -0.01 * len(pairs) else int(cross > 0.01 * len(pairs))
    return f"{len(combo)}/{len(peers)}/{category}"


def independent(combo):
    from joint_base import outcomes

    return outcomes([x.p for x in combo])


def result(combo):
    states = [l.state for l in combo]
    if "V" in states:
        return "V"
    if "U" in states:
        return "U"
    return str(min(states.count("M"), 2))


def joint_fit(games):
    counts = defaultdict(lambda: np.zeros((2, 3)))
    for game in games:
        legs = pool(game)
        for size in (2, 3, 4):
            for c in itertools.combinations(legs, size):
                y = result(c)
                if y in ("V", "U"):
                    continue
                v = counts[joint_key(c)]
                v[0, int(y)] += 1
                v[1] += independent(c)
    return {k: ((v[0] + 50) / (v[1] + 50)).tolist() for k, v in counts.items()}


def joint(combo, factors):
    raw = independent(combo)
    r = [a * b for a, b in zip(raw, factors.get(joint_key(combo), (1, 1, 1)))]
    return [x / sum(r) for x in r]


def tickets(legs, factors):
    legs = pool(legs)
    for size in (2, 3, 4):
        combos = list(itertools.combinations(legs, size))
        if not combos:
            continue
        ref = max(combos, key=lambda c: math.fsum(l.l10 for l in c))
        difficulty = sorted(l.p for l in ref)
        reference = independent(ref)

        def matched(c):
            return (
                max(abs(p - q) for p, q in zip(sorted(l.p for l in c), difficulty)) <= 0.01
                and 0 <= reference[0] - independent(c)[0] <= 0.005
            )

        pick = (
            max((c for c in combos if matched(c)), key=lambda c: joint(c, factors)[0]) if size == 3 else ref
        )
        yield size, ref, pick
