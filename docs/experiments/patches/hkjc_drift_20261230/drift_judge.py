"""Local dev-only calibration check. Run the registered negative control with Python 3.9."""
import argparse
import json
import math
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from age_ruler import age_scored, v52
from calendar_days import comparison_days
from data import HERE, KEY, engine_races, study, validate_reference
from drift_pack import pack
from hkjc_racing_engine.model_blend import deltas
import market_ruler
from shared_wong_choi.day_bootstrap import bootstrap_samples
from shared_wong_choi.holm import holm

SEED = 20261230
CONTROL_PARAMS = dict(a=1., b=.1, beta0=1., clip=1e-4)


def paired_scores(reference, pred, days):
    validate_reference(reference)
    if not days or not set(days) <= set(reference.date):
        raise ValueError("no registered target dates or target outside reference")
    if set(pred) != {*KEY, "left", "right"} or pred.empty:
        raise ValueError("expected paired probabilities and runner keys")
    target = reference.loc[reference.date.isin(days), KEY]
    aligned = target.merge(pred, on=KEY, validate="one_to_one", how="outer", indicator=True)
    if (target.empty or not aligned._merge.eq("both").all()
            or not pred[["left", "right"]].apply(lambda p: p.between(0, 1)).all().all()):
        raise ValueError("missing, nonfinite or unmatched predictions")
    out = reference.merge(pred, on=KEY, how="left", validate="one_to_one")
    for side in ("left", "right"):
        col = side + "_raw"
        out[col] = out.blend_raw
        for _, group in out[out.date.isin(days)].groupby("race", sort=False):
            raw = dict(zip(group.n, group.blend_raw))
            delta = deltas(raw, dict(zip(group.n, group[side])), CONTROL_PARAMS)
            out.loc[group.index, col] = [raw[n] + delta[n] for n in group.n]
    return out


def conclusions(results):
    if not 1 <= len(results) <= 3:
        raise ValueError("expected one to three predeclared contrasts")
    pvalues = {}
    for arm, record in results.items():
        lo, hi = record["ci"]
        p = record["p"]
        if (not all(math.isfinite(n) for n in (lo, hi, p, record["gap"])) or lo > hi
                or not 0 <= p <= 1 or record["rank"] not in {"PASS", "REJECT"}):
            raise ValueError("incomplete ruler results")
        pvalues[arm] = p
    for i in range(3 - len(results)):
        pvalues["unused-" + str(i)] = 1.
    adjusted = holm(pvalues)
    out = {}
    for arm, r in results.items():
        passed = (r["rank"] == "PASS" and r["ci"][1] < 0
                  and adjusted[arm]["reject"] and r["gap"] <= 0)
        verdict = "過關" if passed else "明顯變差" if r["ci"][0] > 0 else "樣本分唔到"
        out[arm] = dict(verdict=verdict, **adjusted[arm])
    return out


def market_gaps(frame, col):
    # SP and labels first enter the calculation here, on the local reference.
    races = []
    for (day, meeting, number), g in frame.groupby(["date", "meeting", "number"]):
        rows = [dict(n=n, pos=pos, ability=raw, sp=sp if np.isfinite(sp) else None)
                for n, pos, raw, sp in zip(g.n, g.pos, g[col], g.sp)]
        races.append(dict(date=day, meeting=meeting, race=number, rows=rows))
    prepared, skipped = market_ruler.prepare(races)
    market_ruler.FIT_FAILURES.clear()
    values = market_ruler.gap_to_market(prepared)
    failures = list(market_ruler.FIT_FAILURES)
    if any("precision loss" not in msg for msg in failures):
        raise ValueError(f"market calibration failed: {failures}")
    return {r["key"]: v for r, v in zip(prepared, values) if v is not None}, skipped, failures


def report(frame, work):
    maps, markets, files, skipped, warnings = [], [], [], [], []
    for side in ("left", "right"):
        col = side + "_raw"
        races = list(engine_races(frame.assign(blend_raw=frame[col])))
        maps.append({(r["meeting"], r["race"]): r for r in races})
        path = work / (side + ".jsonl")
        path.write_text("".join(json.dumps(r, allow_nan=False) + "\n" for r in races))
        files.append(path)
        values, missing, failures = market_gaps(frame, col)
        markets.append(values)
        skipped.append(missing)
        warnings.extend(failures)
    if set(markets[0]) != set(markets[1]) or maps[0].keys() != maps[1].keys():
        raise ValueError("incomplete paired market or ranking data")
    command = [sys.executable, str(HERE / "age_ruler.py"), *map(str, files), "--window", "dev", "--null", "200"]
    text = subprocess.check_output(command, text=True)
    line, = [s for s in text.splitlines() if s.startswith("v5.2 判決：")]
    rank = line.split("：", 1)[1].split("（", 1)[0]
    keys = age_scored(maps[0], sorted(maps[0]))
    folds = sorted({v52.season(maps[0][k]["date"]) for k in keys})
    fits = {year: [v52.fit([r for r in m.values() if v52.season(r["date"]) < year])
                   for m in maps] for year in folds}
    losses, gaps = defaultdict(list), defaultdict(list)
    for k in keys:
        race = maps[0][k]
        day, venue = race["date"], race["venue"]
        year = v52.season(day)
        (base, n), (cand, _) = [v52.ll(m[k], par) for m, par in zip(maps, fits[year])]
        market_key = (day, *k)
        for group in ("all", venue, str(year)):
            losses[group].extend([(day, (cand-base)/n)] * n)
            if market_key in markets[0]:
                gaps[group].append((day, markets[0][market_key], markets[1][market_key]))
    strata = {}
    for name, rows in losses.items():
        dates, values = zip(*rows)
        unique, ids = np.unique(dates, return_inverse=True)
        rng = np.random.default_rng(0)
        draws = rng.integers(0, len(unique), (2000, len(unique)))
        samples, p = bootstrap_samples(ids, np.array(values), draws)
        daily = defaultdict(list)
        for day, a, b in gaps[name]:
            daily[day].append(b-a)
        gap, interval = market_ruler.bootstrap_mean(daily)
        if gap is None:
            raise ValueError("no paired market prices")
        strata[name] = dict(delta=float(np.mean(values)), ci=np.percentile(samples, [2.5, 97.5]).tolist(),
                            p=p, days=len(unique), runners=len(rows), market_races=len(gaps[name]),
                            base_gap=float(np.mean([r[1] for r in gaps[name]])),
                            candidate_gap=float(np.mean([r[2] for r in gaps[name]])), gap=gap, gap_ci=interval)
    result = conclusions({"control": dict(rank=rank, **strata["all"])})["control"]
    return dict(seed=SEED, result=result, paired_races=len(keys), strata=strata,
                market_skipped_all_dev=skipped, market_fit_warnings=warnings, canonical_v52=text)


def negative_control(dest):
    manifest = pack(dest)  # rederive the same private reference from the signed source
    f = study.verified(dest / "reference.csv.gz", manifest)
    days = set(comparison_days(f.date))
    pred = f.loc[f.date.isin(days), KEY].copy()
    rng = np.random.default_rng(SEED)
    pred["left"], pred["right"] = rng.random((2, len(pred)))
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        evidence = report(paired_scores(f, pred, days), Path(temp))
    evidence["reference"] = manifest["sha256"]["reference.csv.gz"]
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    args = parser.parse_args()
    evidence = negative_control(args.pack)
    print(json.dumps(evidence, ensure_ascii=False, indent=2, allow_nan=False))
    verdict = evidence["result"]["verdict"]
    print("判決：" + verdict + "（亂數負對照）")
    sys.exit(int(verdict == "過關"))
