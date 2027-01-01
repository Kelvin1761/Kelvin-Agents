"""Seasonal out-of-sample Benter study. Run with one BLAS thread on the verified dev package."""

import json
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

import local_data as data
from local_fit import Fields, debut_fit, optimize, predict_stage2, race_loss, standardize
from model_evaluation_decision import holm_adjust
from rebuild import publish_dir

ARMS = ("A0", "A1", "A2", "A3")
CANDIDATES = ("A1", "A2", "A3", "A4")
COMBINED = (*ARMS, "A4", "formal")
SEED = 20270102


def date_span(frame):
    return dict(
        first=frame.date.min(), last=frame.date.max(), races=int(frame.race.nunique()), days=int(frame.date.nunique())
    )


def stage_one(df, features):
    first_days = sorted(df.loc[df.season.eq(2020), "date"].unique())
    if len(first_days) < 4 or set(df.season.unique()) != {2020, 2021, 2022, 2023}:
        raise ValueError("incomplete four-season development window")
    cut = first_days[int(0.7 * len(first_days))]
    out, receipts = [], {}
    for year in range(2020, 2024):
        test = df.loc[df.season.eq(year) & df.date.ge(cut)].copy()
        train = df.loc[df.date.lt(test.date.min())]
        if train.empty or test.empty or train.date.max() >= test.date.min():
            raise ValueError("empty or overlapping first-stage fold")
        a, b = standardize(train[features].to_numpy(dtype=float), test[features].to_numpy(dtype=float))
        info = dict(train=date_span(train), test=date_span(test), coefficients={})
        for arm in ARMS:
            loss = race_loss(arm, train.race.to_numpy(), train.pos.to_numpy())
            w = optimize(a, loss, penalty=0.01, intercept=(arm == "A0"))
            test[arm] = b @ w[: a.shape[1]] + (w[-1] if arm == "A0" else 0.0)
            info["coefficients"][arm] = w.tolist()
        receipts[year] = info
        out.append(test)
    scored = pd.concat(out, ignore_index=True)
    fields = Fields(scored.race.to_numpy())
    scored["logq"] = fields.logprob(-np.log(scored.sp.to_numpy()))
    return scored, receipts


def stage_two(scored):
    pieces, receipts = [], {}
    for year in (2021, 2022, 2023):
        train = scored.loc[scored.season.lt(year)]
        test = scored.loc[scored.season.eq(year)].copy()
        if train.empty or test.empty or train.date.max() >= test.date.min():
            raise ValueError("empty or overlapping second-stage fold")
        info = dict(train=date_span(train), test=date_span(test), coefficients={})
        for label in ("market", *ARMS, "formal"):
            predictions, coefs = predict_stage2(train, test, label)
            info["coefficients"][label] = coefs
            for mode, values in predictions.items():
                test["p_" + (mode if mode == "market" else mode + "_" + label)] = values
        pred, info["coefficients"]["A4"] = debut_fit(train, test, test.p_combined_A0.to_numpy())
        test["p_combined_A4"] = pred
        test["p_raw_market"] = np.exp(test.logq)
        probs = test.filter(regex="^p_")
        if not ((probs > 0) & (probs <= 1)).all().all() or not np.allclose(
            probs.groupby(test.race).sum(), 1.0, atol=1e-12, rtol=0
        ):
            raise ValueError("invalid probability or field totals")
        pieces.append(test)
        receipts[year] = info
    return pd.concat(pieces, ignore_index=True), receipts


def draft(ci, adjusted):
    if ci[1] < 0:
        return "REJECT（明顯變差）"
    if ci[0] > 0:
        return "值得再驗" if adjusted <= 0.05 else "正區間，未過 Holm"
    return "樣本分唔到"


def evidence(rows):
    rows = rows.sort_values(["date", "race"]).copy()
    probs = rows.filter(regex="^p_").columns
    rows[probs] = np.log(rows[probs])
    for arm in COMBINED:
        for ref in ("market", "A0", "formal"):
            name = "p_market" if ref == "market" else "p_combined_" + ref
            rows[arm + "-" + ref] = rows["p_combined_" + arm] - rows[name]
    contrasts = [arm + "-" + ref for arm in COMBINED for ref in ("market", "A0", "formal")]
    rng = np.random.default_rng(SEED)
    sums = None
    groups = {}
    for year, g in [("all", rows), *rows.groupby("season")]:
        denom = g.log_field.sum()
        groups[str(year)] = dict(
            races=len(g),
            days=g.date.nunique(),
            runners=int(g.field.sum()),
            no_hk=int(g.no_hk_count.sum()),
            intervened=int(g.no_hk_count.gt(0).sum()),
            r2={c: 1 + float(g[c].sum() / denom) for c in probs},
            delta_r2={c: float(g[c].sum() / denom) for c in contrasts},
        )
        if year == "all":
            continue
        daily = g.assign(count=1).groupby("date")[["count", "log_field", *contrasts]].sum().to_numpy()
        draws = rng.multinomial(len(daily), np.full(len(daily), 1 / len(daily)), size=10000) @ daily
        sums = draws if sums is None else sums + draws
    stats = {}
    for j, name in enumerate(contrasts, 2):
        delta = float(rows[name].mean())
        sample = sums[:, j] / sums[:, 0]
        stats[name] = dict(
            dll=delta,
            dll_ci=np.quantile(sample, [0.025, 0.975]).tolist(),
            dr2=groups["all"]["delta_r2"][name],
            dr2_ci=np.quantile(sums[:, j] / sums[:, 1], [0.025, 0.975]).tolist(),
            p=(1 + int(np.sum(np.abs(sample - delta) >= abs(delta)))) / (1 + len(sample)),
        )
    p_values = {a: stats[a + "-market"]["p"] for a in CANDIDATES}
    no_intervention = groups["all"]["intervened"] == 0
    if no_intervention:
        p_values["A4"] = 1.0
    adjusted = holm_adjust(p_values)
    for a, v in adjusted.items():
        record = stats[a + "-market"]
        record.update(holm=v, draft=draft(record["dll_ci"], v))
    if no_intervention:
        stats["A4-market"]["draft"] = "無干預"
    return dict(groups=groups, contrasts=stats)


def run(dest):
    df, features, counts = data.load()
    scored, first = stage_one(df, features)
    test, second = stage_two(scored)
    meta = [
        "date",
        "season",
        "meeting",
        "number",
        "race",
        "n",
        "id",
        "pos",
        "status",
        "sp",
        "x_awt",
        "no_hk",
        "formal",
        "logq",
    ]
    for col, values in [
        ("field", test.groupby("race").n.transform("size")),
        ("no_hk_count", test.groupby("race").no_hk.transform("sum")),
    ]:
        test[col] = values
    winners = test.loc[
        test.pos.eq(1),
        ["date", "season", "meeting", "number", "race", "field", "no_hk_count", *test.filter(regex="^p_").columns],
    ].copy()
    winners["log_field"] = np.log(winners.field)
    report = evidence(winners)
    report.update(
        exclusions=counts,
        inputs={str(k): v for k, v in data.PINS.items()},
        features=features,
        fits=dict(first=first, second=second),
        seed=SEED,
    )
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "local"
        stage.mkdir()
        scored[[*meta, *ARMS]].to_csv(
            stage / "utilities.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
        )
        probcols = test.filter(regex="^p_").columns.tolist()
        test[[*meta, *probcols]].to_csv(
            stage / "probabilities.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
        )
        winners.to_csv(stage / "races.csv", index=False)
        (stage / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        publish_dir(stage, dest)
    print(dest, len(winners), "races", flush=True)


if __name__ == "__main__":
    with threadpool_limits(limits=1):
        run(data.WORK / "local")
