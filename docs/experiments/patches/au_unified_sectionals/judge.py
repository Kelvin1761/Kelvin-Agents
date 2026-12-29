"""Two predeclared additive arms on the EXP-61 and prior-fold D11 development bases."""

from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile

import numpy as np
from scipy.special import expit, logit
import os
import warnings
import baselines
from threadpoolctl import threadpool_limits

import sectionals as s
from pack import OUT
import au_logloss_ruler as ruler

sys.path[:0] = [
    str(s.REPO / ".agents/skills/shared_racing/scripts"),
    str(s.REPO / ".agents/skills/shared_wong_choi"),
]
from holm import holm
import market_ruler
import power_precheck


def model_columns(arm):
    return [k for k in s.feature_names(arm) if not k.startswith("missing_")]


def observed(h, arm):
    return h[arm]["peak_kmh"] is not None


def dump(races, base):
    return [dict(r, rows=[dict(h, ability=h[base]) for h in r["rows"]]) for r in races]


def coverage(races, arm):
    groups = defaultdict(list)
    movable = 0
    for r in races:
        n = sum(observed(h, arm) for h in r["rows"])
        movable += n if n >= 2 else 0
        for h in r["rows"]:
            groups[observed(h, arm)].append(h)

    def stats(rows):
        return dict(
            n=len(rows),
            top3=np.mean([h["pos"] <= 3 for h in rows]) if rows else None,
            mean_score=np.mean([h["ability"] for h in rows]) if rows else None,
        )

    total = sum(map(len, groups.values()))
    return dict(
        total=total,
        movable=movable,
        eligible_fraction=movable / total if total else 0.0,
        supported=stats(groups[True]),
        missing=stats(groups[False]),
        days=len({r["date"] for r in races}),
        races=len(races),
    )


def precheck(races, fraction):
    if not fraction or not ruler.scored_days(races):
        return dict(meets_threshold=False, reason="no_scored_support", trials={})
    lean = [
        dict(
            date=r["date"],
            meeting=r["meeting"],
            race=r["race"],
            rows=[dict(pos=h["pos"], ability=h["ability"]) for h in r["rows"]],
        )
        for r in races
    ]
    trials = {}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "dev.json"
        path.write_text(json.dumps(dict(races=lean), allow_nan=False))
        for pp in (1, 2):
            result = power_precheck.run_au(path, pp / 100, fraction / 2, 5, 50)
            passed = sum(x["verdict"] == "PASS" for x in result["runs"])
            trials[str(pp)] = dict(result, passes=passed, pass_rate=passed / 5)
            print(f"Power {pp}pp: {passed}/5", flush=True)
    return dict(meets_threshold=any(v["passes"] >= 3 for v in trials.values()), trials=trials)


def composite(z, mean, sd):
    good = np.isfinite(z) & (sd > 1e-8)
    delta = np.zeros_like(z)
    np.divide(z - mean, sd, out=delta, where=good)
    n = good.sum(axis=1)
    return np.divide(delta.sum(axis=1), n, out=np.full(len(z), np.nan), where=n > 0)


def centered(values):
    mask = np.isfinite(values)
    out = np.zeros(len(values))
    if mask.any() and np.ptp(values[mask]) > 0:
        out[mask] = values[mask] - values[mask].mean()
    return out


def score_shift(residual, field_probability, slope):
    # A shared field conversion keeps a constant sectional value neutral even
    # when the official favourite and outsider have different probabilities.
    p = np.clip(field_probability, 1e-6, 1 - 1e-6)
    return centered((logit(np.clip(p + residual, 1e-6, 1 - 1e-6)) - logit(p)) / slope)


def walk(races, arm):
    """Fit on previous dates. All four predictions are computed before adding this day's labels."""
    columns = model_columns(arm)
    past_x, past_y, past_z = [], [], []
    by = defaultdict(list)
    for r in sorted(races, key=lambda r: (r["date"], r["meeting"], r["race"])):
        by[r["date"]].append(r)
    output = defaultdict(list)
    for i, (day, fields) in enumerate(sorted(by.items())):
        fit = None
        if i >= ruler.WARMUP_DAYS:
            x, y, z = (np.concatenate(v) for v in (past_x, past_y, past_z))
            a, b, g = ruler._fit(x, y)
            residual = y - expit(a + b * x[:, 0] + g * x[:, 1])
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                mean, sd = np.nanmean(z, axis=0), np.nanstd(z, axis=0)
            values = composite(z, mean, sd)
            ok = np.isfinite(values)
            has = np.isfinite(z[:, columns.index("peak_kmh")])
            # Availability placebo is allowed to score missing runners. Main arms never do.
            avail = [float(residual[has == v].mean()) if np.any(has == v) else 0.0 for v in (False, True)]
            if has.sum() >= 40 and b > 0:
                dx = values[ok] - values[ok].mean() if ok.any() else np.array([])
                slope = max(0.0, float(dx @ residual[ok] / (dx @ dx))) if dx @ dx > 1e-10 else 0.0
                intercept = float(np.mean(residual[ok] - slope * values[ok])) if ok.any() else 0.0
                fit = a, b, g, mean, sd, intercept, slope, avail
        for r in fields:
            x, y = ruler._xy(r, version="v2")
            matrix = lambda key: np.array([[h[key][k] for k in columns] for h in r["rows"]], dtype=float)
            z = matrix(arm)
            deltas = {k: np.zeros(len(y)) for k in ("main", "availability", "shuffle", "older")}
            if fit is not None:
                a, b, g, mean, sd, intercept, slope, avail = fit
                p = float(expit(a + b * x[:, 0] + g * x[:, 1]).mean())
                values = composite(z, mean, sd)
                mask = np.isfinite(values)
                shuffled = values.copy()
                seed = hashlib.sha256(f"7|{day}|{r['meeting']}|{r['race']}".encode()).digest()[:8]
                shuffled[mask] = np.random.default_rng(int.from_bytes(seed, "big")).permutation(values[mask])
                for name, val in [
                    ("main", values),
                    ("shuffle", shuffled),
                    ("older", composite(matrix(arm + "_older"), mean, sd)),
                ]:
                    deltas[name] = score_shift(np.where(mask, intercept + slope * val, np.nan), p, b)
                deltas["availability"] = score_shift(
                    np.array(avail)[np.isfinite(z[:, columns.index("peak_kmh")]).astype(int)], p, b
                )
            for name, d in deltas.items():
                output[name].append(
                    dict(r, rows=[dict(h, ability=float(h["ability"] + delta)) for h, delta in zip(r["rows"], d)])
                )
            past_x.append(x)
            past_y.append(y)
            past_z.append(z)
    return output


def stratified(baseline, candidate):
    def loss(r, cal):
        x, y = ruler._xy(r, version="v2")
        fit = cal[r["date"]]
        p = np.clip(expit(fit[0] + x @ fit[1:]), 1e-6, 1 - 1e-6)
        return -np.where(y, np.log(p), np.log1p(-p))

    cb, cc = [ruler.calibrations(v, "v2") for v in (baseline, candidate)]
    groups = defaultdict(list)
    for b, c in zip(baseline, candidate):
        if b["date"] not in cb:
            continue
        for h, delta in zip(b["rows"], loss(c, cc) - loss(b, cb)):
            missing = [h["B"]["missing_" + k] for k in s.COLS]
            group = "unobserved" if not observed(h, "B") else "complete" if all(v == 0 for v in missing) else "partial"
            for key in ("venue/" + b["venue"], "distance/" + str(b["distance"]), "six/" + group):
                groups[key].append(float(delta))
    return {k: dict(runners=len(v), dlogloss=float(np.mean(v))) for k, v in groups.items()}


def compare(base, arm):
    results = walk(base, arm)
    main = results["main"]
    rank = ruler.evaluate(base, main)
    placebos = {k: ruler.evaluate(base, v) for k, v in results.items() if k != "main"}
    adjusted = ruler.evaluate(results["availability"], main) if placebos["availability"]["dlogloss"][0] < 0 else rank
    markets = {price: market_ruler.evaluate(base, main, price_key=price) for price in ("sp", "bsp")}
    return dict(rank=rank, placebos=placebos, adjusted=adjusted, markets=markets, strata=stratified(base, main))


def primary_supported(r):
    if not r:
        return False
    m = r["markets"]["sp"]
    gap = m["paired"]["gap_change"]["dll_per_race"]
    return (
        r["rank"]["verdict"] == "PASS"
        and r["adjusted"]["dlogloss"][2] < 0
        and gap is not None
        and gap <= 0
        and not m["fit_failures"]
    )


def d11_safe(comparison):
    if comparison is None:
        return False
    interval = comparison["adjusted"].get("dlogloss")
    if interval is None or len(interval) != 3 or any(v is None or not np.isfinite(v) for v in interval):
        return False
    point, lower, upper = interval
    return point <= 0 and lower <= 0 and lower <= upper


def program_hashes():
    files = [
        s.HERE / name for name in ("sectionals.py", "pack.py", "baselines.py", "judge.py", "confirm.py", "protocol.md")
    ]
    files.extend(Path(module.__file__) for module in (ruler, market_ruler, power_precheck, baselines.mix))
    return {str(path.relative_to(s.REPO)): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def atomic_json(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, allow_nan=False, default=lambda v: v.item(), sort_keys=True, indent=1)
            f.flush()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


@threadpool_limits.wrap(limits=1)
def main():
    path = OUT / "dev-replay.json.gz"
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    with gzip.open(path, "rt") as f:
        data = json.load(f)
    races, excluded = baselines.fields(data)
    report = dict(
        pack_sha256=fingerprint,
        program_sha256=program_hashes(),
        excluded=excluded,
        coverage={},
        power={},
        comparisons={},
        inventory=data["counts"],
        preday=sum(row["preday"] for row in data["rows"]),
    )
    del data
    inputs = {}
    for base in ("engine", "d11"):
        supported = [r for r in races if all(h[base] is not None for h in r["rows"])]
        fields = inputs[base] = dump(ruler.eligible(supported), base)
        power_cache = {}
        for arm in s.ARMS:
            name = base + "_" + arm
            cov = report["coverage"][name] = coverage(fields, arm)
            f = cov["eligible_fraction"]
            if f not in power_cache:
                print(f"{name} {cov['movable']}/{cov['total']} potentially movable", flush=True)
                power_cache[f] = precheck(fields, f)
            report["power"][name] = dict(power_cache[f], role="primary_gate" if base == "engine" else "diagnostic")
            atomic_json(OUT / "power-v2.json", report)
    open_arms = [arm for arm in s.ARMS if report["power"]["engine_" + arm]["meets_threshold"]]
    if open_arms:
        bsp = baselines.bsp_for_dev(races)
        report["bsp_coverage"] = bsp
        for base in inputs:
            selected = [r for r in races if all(h[base] is not None for h in r["rows"])]
            inputs[base] = dump(ruler.eligible(selected), base)
    primary = dict.fromkeys(s.ARMS, 1.0)
    for base, fields in inputs.items():
        if not ruler.scored_days(fields):
            continue
        for arm in open_arms:
            name = base + "_" + arm
            print("Comparing " + name, flush=True)
            res = report["comparisons"][name] = compare(fields, arm)
            if base == "engine":
                primary[arm] = res["adjusted"]["p_dlogloss_ge0_boot"]
            atomic_json(OUT / "comparison-progress.json", report)
    family = holm(primary)
    report["holm"] = family if any(k.startswith("engine_") for k in report["comparisons"]) else None
    report["screens"] = {}
    for arm in s.ARMS:
        pure, blend = (report["comparisons"].get(b + "_" + arm) for b in ("engine", "d11"))
        if not pure:
            report["screens"][arm] = "power_stop"
            continue
        report["screens"][arm] = (
            "worth_confirmation"
            if family[arm]["reject"] and primary_supported(pure) and d11_safe(blend)
            else "insufficient_support"
        )
    atomic_json(OUT / "results-v2.json", report)
    if not open_arms:
        print("判決：純引擎兩臂功效不足，未開候選比較")
    else:
        print("判決：" + ("值得再驗" if "worth_confirmation" in report["screens"].values() else "樣本未支持升級"))


if __name__ == "__main__":
    main()
