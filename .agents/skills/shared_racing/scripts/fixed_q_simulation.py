"""Synthetic sensitivity study. No feeds, tickets, runner names or real outcomes.

Factorial scenarios vary the accuracy of two signals, second-place dependence
and the independent price noise. An exact no-margin win distribution is given
to the estimator on purpose, so any remaining bias is *after* de-vigging.
All numbers are hypothetical. This module never returns a bet or a stake.
"""
import json

SEED = 902178
N = 10
BLOCK = 32768
BLOCKS = 128


def probabilities(x):
    x = x - (x.amax(dim=-1, keepdim=True) if hasattr(x, "amax") else x.max(axis=-1, keepdims=True))
    if hasattr(x, "exp"):
        v = x.exp()
    else:
        import numpy as np
        v = np.exp(x)
    return v / v.sum(-1)[:, None]


def pair_table(p, second_weights, compatibility, eye):
    """Symmetric unordered pair probabilities, repeated across the diagonal."""
    weights = second_weights[:, None, :] * compatibility * (1 - eye)
    ordered = p[:, :, None] * weights / weights.sum(axis=-1, keepdims=True)
    return ordered + ordered.swapaxes(-1, -2)


def simulate(model_sd, win_sd, gamma, conflict, quote_sd, *, blocks=BLOCKS, n=BLOCK, gpu=True):
    """Return one chosen candidate per track and race. Skip when none qualify."""
    if gpu:
        import torch
        xp = torch
        rng = torch.Generator(device="cuda").manual_seed(SEED)

        def draw(*shape):
            return xp.randn(*shape, generator=rng, device="cuda", dtype=xp.float64)

        eye = xp.eye(N, device="cuda", dtype=xp.float64)[None]
        arange = lambda k: xp.arange(k, device="cuda")
    else:
        import numpy as xp
        rng = xp.random.default_rng(SEED)
        draw = lambda *shape: rng.standard_normal(shape)
        eye = xp.eye(N)[None]
        arange = xp.arange
    places = arange(N)[None]
    row = arange(n)
    buckets = {}
    for _ in range(blocks):
        base, extra = draw(n, N), draw(n, N)
        # Shared signal plus independent errors. Strength isn't measured in actual model points.
        latent = .80 * base + .35 * extra
        model_log = .8 * base + model_sd * draw(n, N)
        win_log = latent + win_sd * draw(n, N)
        true_win, model, win = map(probabilities, (latent, model_log, win_log))
        style = (draw(n, N) > .55) * 1.
        links = 1. - conflict * style[:, :, None] * style[:, None, :]
        truth = pair_table(true_win, true_win ** gamma, links, eye)
        leader = model_log.argmax(1)
        is_leader = places == leader[:, None]
        # Grade bins are 10 synthetic points per unit of the toy score, no flags assumed.
        gap = 10 * (model_log[row, leader] - xp.amax(model_log - is_leader * 1.e6, 1))
        grade_weight = (.08 * (gap >= 4.) + .07 * (gap >= 10.) + .1 * (gap >= 15.))[:, None]
        mixed = model * grade_weight + win * (1. - grade_weight)
        anchored = model * .9 + win * .1

        def banker(p):
            return pair_table(p, p, 1., eye)[row, leader]

        pure, cal, truth = banker(win), banker(mixed), truth[row, leader]
        # Book priced from the true joint probability plus a lognormal perturbation.
        # E[price * truth] = .90 before selection and the decimal-odds validity filter.
        jitter = draw(n, N) * quote_sd - quote_sd ** 2 / 2
        noise = jitter.exp() if gpu else xp.exp(jitter)
        price = .90 * noise / (truth + is_leader * 1.)
        valid = (~is_leader) & (price > 1.)
        selection = {
            "bonus": (pure * (price - 1.), valid & (price >= 6.5) & (price <= 12.)
                      & (price * pure > .90) & (pure * (price - 1.) >= .78) & (gap[:, None] >= 4.)),
        }
        for h in (.05, .08):
            mask = valid & (gap[:, None] >= 10.) & (price * pure * (1. - h) > 1.) & (price * cal >= 1.01)
            selection[f"cash_{int(h * 100)}"] = (price * cal - 1., mask)

        def add(name, count):
            buckets[name] = buckets.get(name, 0.) + count

        add("races", n)
        add("top_change_cal", (mixed.argmax(1) != leader).sum())
        add("top_change_anchor", (anchored.argmax(1) != leader).sum())
        for label, estimate in (("market", pure), ("grade", cal), ("model", banker(model)),
                                ("model90", banker(anchored))):
            add("sq_" + label, ((estimate - truth) ** 2).sum())
        for key, (proj, mask) in selection.items():
            choice = (proj * mask - (~mask) * 1.e6).argmax(1)
            take = mask[row, choice]
            price_at, true_at = price[row, choice], truth[row, choice]
            actual = (price_at - 1.) * true_at if key == "bonus" else price_at * true_at - 1.
            add(key + "_n", take.sum())
            add(key + "_projected", (proj[row, choice] * take).sum())
            add(key + "_true", (actual * take).sum())
            add(key + "_miss", ((actual < (.78 if key == "bonus" else 0.)) & take).sum())
            add(key + "_quote", (price_at * take).sum())
            add(key + "_any", mask.sum())
    raw = {k: float(v) for k, v in buckets.items()}
    out = dict(races=int(raw["races"]), seed=SEED, model_sd=model_sd, win_sd=win_sd,
               gamma=gamma, conflict=conflict, quote_sd=quote_sd)
    for k, value in raw.items():
        if k.startswith(("top_change", "sq_")):
            out[k] = value / (raw["races"] * (N - 1 if k.startswith("sq_") else 1))
    for key in selection:
        count = int(raw[key + "_n"])
        out[key] = {"n": count, "offers": int(raw[key + "_any"])}
        for metric in ("projected", "true", "miss", "quote"):
            out[key][metric] = raw[key + "_" + metric] / count if count else None
    return out


def scenarios():
    for model_sd, win_sd in ((.20, .50), (.50, .20), (.35, .35), (.0, .0)):
        for gamma, conflict in ((1., 0.), (.75, 0.), (.75, .35)):
            for quote_sd in (0., .10, .25):
                yield model_sd, win_sd, gamma, conflict, quote_sd


if __name__ == "__main__":
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("Use a GPU for the full synthetic stress test.")
    with torch.inference_mode():
        for config in scenarios():
            print("FIXED_Q_SIM", json.dumps(simulate(*config), allow_nan=False), flush=True)
