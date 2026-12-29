"""Reproduce the preregistration's day-paired noise estimate using only the older O/N experiment."""
import json

import numpy as np
import pandas as pd

from pack import SOURCES


def shifted_power(daily):
    totals, counts = daily.to_numpy(dtype=float).T
    if len(totals) < 2 or min(counts) < 1 or not np.isfinite(totals).all():
        raise ValueError("need paired losses on at least two race days")
    noise = totals - counts * (totals.sum() / counts.sum())
    days = np.random.default_rng(7).integers(len(counts), size=(20000, len(counts)))
    delta = noise[days].sum(axis=1) / counts[days].sum(axis=1)
    half = float(np.quantile(delta, .975))
    return dict(days=len(counts), runners=int(counts.sum()), se=float(delta.std(ddof=1)),
                upper_noise=half, ideal=-.001, power=float((np.round(delta-.001+half, 15) < 0).mean()))


def measure(platform):
    hk = platform == "hkjc"
    job = "hkjc-nf-ablation-20261223/attempt-1" if hk else "au-ablation-20261224/attempt-2"
    results = SOURCES[-1].parents[2]
    keys = ["date", "race", "n"] if hk else ["date", "race_id", "horse_no"]
    p = "p" if hk else "p_top3"
    cols = [*keys, p, "arm", "seed"] + ([] if hk else ["finish_pos"])
    frames = pd.read_csv(results/job/"pred.csv", usecols=cols, chunksize=30000)
    data = pd.concat([f.loc[f.arm.isin(["O", "N"]) & f.seed.eq(0)] for f in frames])
    w = data.pivot(index=keys, columns="arm", values=p).reset_index()
    start, end = ("2021-09-01", "2024-07-31") if hk else ("2026-08-05", "2026-11-23")
    if not w.date.between(start, end).all() or not ((w[["O", "N"]] > 0) & (w[["O", "N"]] < 1)).all().all():
        raise ValueError("invalid historical pair or dev period")
    if hk:
        labels = pd.concat([pd.read_csv(f, usecols=keys+["pos"]) for f in SOURCES[:3]])
    else:
        labels = data.loc[data.arm == "O", keys+["finish_pos"]].rename(columns={"finish_pos": "pos"})
        w = w[w.date.isin(sorted(set(w.date))[20:])]
    w = w.merge(labels, how="left", on=keys, validate="one_to_one", indicator=True)
    if not w._merge.eq("both").all():
        raise ValueError("missing source label record")
    w = w[w.pos.between(1, 98)].copy()
    y = w.pos <= 3
    w["delta"] = np.log(np.where(y, w.O, 1-w.O) / np.where(y, w.N, 1-w.N))
    return shifted_power(w.groupby("date").delta.agg(["sum", "count"]))


if __name__ == "__main__":
    print(json.dumps({p: measure(p) for p in ("hkjc", "au")}, sort_keys=True))
