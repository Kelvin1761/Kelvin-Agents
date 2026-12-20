"""EXP-226. Decompose archived probabilities without using outcomes, odds as quotes only."""
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path

import dev_ou_calibration as dev
from nba_engine import model


def versions():
    return {
        model.legacy_probability_model_id(): ("p_s", "ms_layer", model.ms_prob),
        model.probability_model_id(mode="v2"): ("p_s2", "ms2_layer", model.ms2_prob),
    }


def decompose(entry, leg, registry, cfg):
    version = entry["version"]
    if version not in registry or version != leg["probability_model_id"]:
        return "unsupported"
    if entry["key"] != (leg["player"], leg["market"], leg["line"]) or leg["team"] != entry["team"]:
        raise ValueError("wrong source")
    label, layer, estimator = registry[version]
    s = leg.get(label)
    price = leg.get("price")
    p_market = model.market_prob(price)
    if (p_market is None or not 0 < p_market < 1 or type(s) not in (float, int)
            or not 0 <= s <= 1 or type(leg.get("p_market")) not in (float, int)):
        return "missing_input"
    if not math.isclose(leg["p_market"], p_market, abs_tol=.000050001, rel_tol=0):
        return "unmatched_price"
    stat = dev.MARKET_STAT[leg["market"]]
    # Historical payloads round S, the implied probability and the final output to four decimals.
    # Bound reconstruction at both limits of the stored S value's rounding interval.
    possible = [estimator(stat, price, min(1, max(0, s + epsilon)), cfg) for epsilon in (-.00005, .00005)]
    prob = leg["p_final"]
    half = .000050001
    if not min(possible)-half <= prob <= max(possible)+half:
        return "unmatched_formula"
    if abs(prob + entry["model"] - 1) > half:
        return "unmatched_side"
    neutral = deepcopy(cfg)
    neutral[layer]["intercepts"][stat] = 0.
    middle = estimator(stat, price, s, neutral)
    calculated = estimator(stat, price, s, cfg)
    # Leave the sidecar rounding residual separate from the intercept contribution.
    raw = (1-entry["market"]) - p_market
    shape = p_market - middle
    intercept = middle - calculated
    residual = calculated - (1-entry["model"])
    edge = entry["model"] - entry["market"]
    if not math.isclose(raw+shape+intercept+residual, edge, rel_tol=0, abs_tol=1e-12):
        raise ValueError("decomposition mismatch")
    return dict(stat=stat, version=version, selected=entry["selected"],
                equal_price=price == entry["price_over"], raw=raw, shape=shape, intercept=intercept,
                rounding=residual, edge=edge, prior=s)


def summarize(rows):
    n = len(rows)
    return dict(n=n, same=sum(r["equal_price"] for r in rows),
                selected_over=sum(r["selected"]=="over" for r in rows),
                mean={k:math.fsum(x[k] for x in rows)/n for k in ("raw", "shape", "intercept", "rounding", "edge")} if n else {},
                positive_without_intercept=sum(r["raw"]+r["shape"] > 0 for r in rows),
                max_rounding=max((abs(r["rounding"]) for r in rows), default=None))


def run(cache, analysis):
    rows, rejected = [], Counter()
    registry, cfg = versions(), model.config()

    def visit(side, entries):
        legs = {(r["player"], r["market"], r["line"]):r for r in side["legs"] if r.get("side") == "over"}
        for entry in entries:
            value = decompose(entry, legs[entry["key"]], registry, cfg)
            if isinstance(value, str):
                rejected[value] += 1
            else:
                rows.append(value)

    _, _, detail = dev.collect(cache, analysis, None, before_results=visit)
    if sum(d["counts"]["lines_before_outcome"] for d in detail.values()) != len(rows)+sum(rejected.values()):
        raise ValueError("incomplete line inventory")
    if len(rows)+sum(rejected.values()) != 2423:
        raise ValueError("cohort drift")
    def describe(group):
        return dict(overall=summarize(group), selected=summarize([r for r in group if r["selected"]]))
    return dict(eligible_for_promotion=False, unavailable=dict(rejected), totals=describe(rows),
                splits={c:{str(v):describe([r for r in rows if r[c] == v]) for v in sorted({r[c] for r in rows})}
                        for c in ("stat", "version", "equal_price")})


if __name__ == "__main__":
    home = Path.home()
    print(json.dumps(run(home/".cache/wongchoi", home/"WongChoiData/Wong Choi NBA Analysis"),
                     sort_keys=True, allow_nan=False))
