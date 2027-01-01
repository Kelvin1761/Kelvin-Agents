"""Judge from the sealed roster summary and downloaded predictions. No fit of any arm."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, ndtr

# build.py embeds these original definitions in the sealed judge.
from design import ARMS, META, groups, major, roster, validate_meta

sys.path.append(str(Path(__file__).resolve().parents[4] / ".agents/skills/shared_wong_choi"))
from dimension_deep_remote import losses, summary
from holm import holm


def slope(y, z):
    z0, z1 = z[y == 0], z[y == 1]
    if not len(z0) or not len(z1) or z0.max() <= z1.min() or z1.max() <= z0.min():
        return None
    scale = z.std()
    x = (z - z.mean()) / scale

    def objective(b):
        eta = b[0] + b[1] * x
        err = expit(eta) - y
        return losses(y, eta).mean(), np.array([err.mean(), (err * x).mean()])

    fit = minimize(objective, np.zeros(2), jac=True, method="BFGS", options={"gtol": 1e-8})
    if not fit.success and np.max(np.abs(fit.jac)) > 1e-7:
        raise ValueError("calibration fit did not converge")
    return float(fit.x[1] / scale)


def analyse(frame, mapping):
    dates, inv = np.unique(frame.date, return_inverse=True)
    if len(dates) < 4:
        raise ValueError("four date blocks required")
    parts = np.searchsorted(np.quantile(np.arange(len(dates)), [0.25, 0.5, 0.75]), inv, side="right")
    masks = groups(frame.tour, frame.tier, mapping)
    masks["all"] = np.ones(len(frame), dtype=bool)
    y = frame.y.to_numpy()
    result = {}
    for label, mask in masks.items():
        n, days = int(mask.sum()), len(np.unique(inv[mask]))
        entry = result[label] = dict(n=n, days=days, major=major(n, days))
        base = losses(y[mask], frame.A.to_numpy()[mask])
        for arm in ARMS:
            z = frame[arm].to_numpy()[mask]
            values = losses(y[mask], z)
            stat = entry[arm] = dict(
                loss=float(values.mean()) if n else None,
                slope=slope(y[mask], z),
                delta=float((values - base).mean()) if n else None,
                lo=None,
                hi=None,
            )
            if days < 2:
                continue
            delta = values - base
            mean, se = summary(delta, inv[mask])
            stat.update(lo=mean - 1.96 * se, hi=mean + 1.96 * se, se=se)
            if label == "all":
                stat["p"] = float(ndtr(mean / se)) if se else (0.5 if mean == 0 else float(mean > 0))
                stat["parts"] = [float(delta[parts == j].mean()) for j in range(4)]
    return result


def decide(report):
    adjusted = holm({arm: report["all"][arm]["p"] for arm in ARMS[1:]})
    calls = {}
    for arm in ARMS[1:]:
        base = report["all"][arm]
        harm = [
            name for name, row in report.items() if (name == "all" or row["major"]) and row[arm]["lo"] > 0
        ]
        q = adjusted[arm]["p_holm"]
        verdict = "樣本分唔到"
        if harm:
            verdict = "REJECT（明顯變差）"
        elif base["hi"] < 0 and q < 0.05 and sum(v < 0 for v in base["parts"]) >= 3:
            verdict = "值得再驗"
        calls[arm] = dict(verdict=verdict, p_holm=q, harm=harm)
    verdicts = {r["verdict"] for r in calls.values()}
    overall = next(s for s in ("值得再驗", "REJECT（明顯變差）", "樣本分唔到") if s in verdicts)
    return calls, overall


def verify(frame, seal):
    if list(frame.columns) != [*META, *ARMS]:
        raise ValueError("wrong prediction columns")
    validate_meta(frame, seal["mapping"], seal["cutoff"])
    if roster(frame) != seal["roster"] or not np.isfinite(frame[list(ARMS)].to_numpy(float)).all():
        raise ValueError("changed scoring population or missing prediction")
    unknown = frame.tier.map(seal["mapping"]) == "UNKNOWN"
    if not np.array_equal(frame.tier_split[unknown], frame.A[unknown]):
        raise ValueError("UNKNOWN tier must use the paired A prediction")
    got = pd.Series(losses(frame.y, frame.A)).groupby(frame.date).sum()
    old = pd.Series(seal["daily_A"]).sort_index()
    if not got.index.equals(old.index) or np.max(np.abs(got.to_numpy() - old.to_numpy())) > 1e-6:
        raise ValueError("original daily A baseline differs")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("seal", type=Path)
    cli.add_argument("predictions", type=Path)
    args = cli.parse_args()
    seal = json.loads(args.seal.read_text())
    frame = pd.read_csv(args.predictions, float_precision="round_trip")
    verify(frame, seal)
    results = analyse(frame, seal["mapping"])
    calls, verdict = decide(results)
    print(json.dumps(dict(groups=results, arms=calls), allow_nan=False, ensure_ascii=False))
    for name, call in calls.items():
        print(f"{name}：{call['verdict']}（逐場 Δ {results['all'][name]['delta']:+.5f}）")
    print("判決：" + verdict)


if __name__ == "__main__":
    main()
