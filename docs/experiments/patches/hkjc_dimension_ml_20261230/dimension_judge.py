"""Dev-only paired judge. No job registration, candidate training or notification."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd

from hkdim_panel import panel, races, study, validate_roster
from hkjc_racing_engine import model_blend
from hkjc_racing_engine.dimensions import BY_KEY
from shared_wong_choi.day_bootstrap import bootstrap_samples
from shared_wong_choi.holm import holm
import colab_replay

FAMILY = set(BY_KEY) - {"trackwork"} | {"jockey_excess"}


def attach(frame, predictions, col):
    """Accept one predicted column only. Scores, prices and labels always come from the local roster."""
    key = study.KEY
    if list(predictions) != [*key, col]:
        raise ValueError("unexpected prediction columns")
    out = frame.merge(predictions, on=key, how="outer", validate="1:1", indicator=True, sort=False)
    if not out._merge.eq("both").all() or not np.isfinite(out[col]).all():
        raise ValueError("incomplete prediction/clean runner pairs")
    return out.drop(columns="_merge")


def score(frame, predictions, dimension=None, replacement=None):
    key = study.KEY
    validate_roster(frame)
    started = frame.date >= study.SEASONS[0][0]
    test = attach(frame[started], predictions, "p")
    if not test.p.between(0, 1).all():
        raise ValueError("invalid F2 probability")
    test["engine_score"] = test.blend_raw
    if replacement is not None:
        spec = BY_KEY[dimension]
        test = attach(test, replacement, "dimension_score")
        if not test.dimension_score.between(0, 100).all():
            raise ValueError("invalid dimension score")
        weight = np.where(test.debut.eq(1), spec.debut_weight, spec.weight)
        test["engine_score"] += weight * (test.dimension_score - test["m_" + dimension])
    params = model_blend.frozen()
    for _, g in test.groupby("race"):
        raw = g.set_index("n").engine_score.to_dict()
        delta = model_blend.deltas(raw, g.set_index("n").p.to_dict(), params)
        test.loc[g.index, "score"] = [round(raw[n] + round(delta[n], 4), 4) for n in g.n]
    warm = frame[~started].assign(score=lambda x: x.blend_raw, engine_score=lambda x: x.blend_raw)
    return pd.concat([warm, test], ignore_index=True).sort_values(key).reset_index(drop=True)


def paired_scores(frame, control, alternative=None, *, dimension=None, replacement=None):
    if (alternative is None) == (replacement is None) or (replacement is None) != (dimension is None):
        raise ValueError("exactly one changed model input is required")
    return score(frame, control), score(frame, control if alternative is None else alternative, dimension, replacement)


def daily_p(base, cand):
    v5 = study.v52
    losses, dates, counts = [], [], {}
    for lo, hi in study.SEASONS:
        ab = [v5.fit([r for r in side.values() if r["date"] < lo]) for side in (base, cand)]
        keys = [k for k in v5.dev_scored_keys(base, base) if lo <= base[k]["date"] <= hi]
        counts[lo[:4]] = len(keys)
        for k in keys:
            left, n = v5.ll(base[k], ab[0])
            right, _ = v5.ll(cand[k], ab[1])
            losses.extend([(right-left)/n]*n)
            dates.extend([base[k]["date"]]*n)
    days, ids = np.unique(dates, return_inverse=True)
    if min(counts.values()) < 1 or len(days) < 2:
        raise ValueError("incomplete evaluation seasons")
    indices = np.random.default_rng(0).integers(len(days), size=(2000, len(days)))
    _, p = bootstrap_samples(ids, losses, indices)
    return float(p), counts


def market_pair(sides, column):
    ruler = study.market_ruler
    series, skips = [], []
    ruler.FIT_FAILURES.clear()
    for frame in sides:
        fields = [dict(date=g.date.iloc[0], meeting=g.meeting.iloc[0], race=int(g.number.iloc[0]),
                       rows=[dict(n=r.n, pos=r.pos, sp=r.sp if np.isfinite(r.sp) else None,
                                  ability=getattr(r, column)) for r in g.itertuples()])
                  for _, g in frame.groupby("race")]
        prepared, skipped = ruler.prepare(fields)
        skips.append(skipped)
        gaps = ruler.gap_to_market(prepared)
        series.append({r["key"]: gap for r, gap in zip(prepared, gaps)
                       if gap is not None and r["date"] >= study.SEASONS[0][0]})
    a, b = series
    if not a or a.keys() != b.keys() or skips[0] != skips[1]:
        raise ValueError("incomplete paired market support")
    daily = {}
    for key, value in a.items():
        daily.setdefault(key[0], []).append(b[key] - value)
    delta, ci = ruler.bootstrap_mean(daily, seed=0, n=2000)
    if any("due to precision loss" not in msg for msg in ruler.FIT_FAILURES):
        raise ValueError(f"market calibration failed: {ruler.FIT_FAILURES}")
    if not np.isfinite([delta, *ci]).all():
        raise ValueError("nonfinite market gap")
    return dict(baseline=np.mean(list(a.values())), candidate=np.mean(list(b.values())), delta=delta,
                ci=ci, races=len(a), skipped=skips[0], fit_warnings=list(ruler.FIT_FAILURES))


def measure(sides, directory, column="score"):
    left, right = sides
    changeable = {"score", "engine_score", "dimension_score", "p"}
    fixed = sorted(set(left) - changeable)
    if set(fixed) != set(right) - changeable or not left[fixed].equals(right[fixed]):
        raise ValueError("unpaired engine baseline, race identity, label or price")
    if not left.p.equals(right.p) and not left.engine_score.equals(right.engine_score):
        raise ValueError("paired arms changed both engine and F2")
    paths, maps = [], []
    for idx, df in enumerate(sides):
        path = directory / f"{column}-{idx}.jsonl"
        with path.open("w") as stream:
            for race in races(df, column):
                print(json.dumps(race, allow_nan=False), file=stream)
        paths.append(path)
        maps.append(study.v52.load(path))
    ranking = colab_replay.evaluate_dev_ruler(*paths, platform="hkjc", dev_dates=set(sides[0].date), nnull=200)
    p, counts = daily_p(*maps)
    if ranking["races"] != sum(counts.values()):
        raise ValueError("inconsistent v5.2 season coverage")
    return dict(ranking=ranking, market=market_pair(sides, column), p=p, seasons=counts)


def family(reports):
    if not reports.keys() <= FAMILY:
        raise ValueError("unknown arm")
    for r in reports.values():
        if not np.isfinite([r["p"], *r["ranking"]["dlogloss"], r["market"]["delta"]]).all() or not 0 <= r["p"] <= 1:
            raise ValueError("invalid family statistic")
    adjusted = holm({k: reports[k]["p"] if k in reports else 1.0 for k in FAMILY})
    out = {}
    for name, report in reports.items():
        rank, adj = report["ranking"], adjusted[name]
        _, low, high = rank["dlogloss"]
        passed = high < 0 and adj["reject"] and rank["verdict"] == "PASS" and report["market"]["delta"] <= 0
        decision = "過關" if passed else "REJECT（明顯變差）" if low > 0 else "樣本分唔到"
        out[name] = dict(report, p_holm=adj["p_holm"], decision=decision)
    return out


def random_inputs(frame):
    rng = np.random.default_rng(20261230)
    key = frame.loc[frame.date >= study.SEASONS[0][0], study.KEY]
    return tuple(key.assign(p=rng.uniform(.1, .4, len(key))) for _ in range(2))


def random_fixture():
    """Two independent random forecasts on exactly the same synthetic four-season roster."""
    rng = np.random.default_rng(20261230)
    rows = []
    for y in range(2020, 2024):
        for d in range(24):
            day = (date(y, 9, 1) + timedelta(days=d)).isoformat()
            raw = rng.normal(60, 4, 10)
            ranks = (-raw-rng.normal(0, 6, 10)).argsort().argsort() + 1
            for n in range(10):
                rows.append(dict(date=day, meeting=day+"_ShaTin", number=1, n=n+1, race=len(rows)//10+1,
                                 blend_raw=raw[n], pos=int(ranks[n]), sp=float(1+np.exp((75-raw[n])/8))))
    frame = pd.DataFrame(rows)
    return frame, *random_inputs(frame)


def null_run(directory, clean=False, shuffle_dimension=False):
    if clean:
        frame = panel()
        left, right = random_inputs(frame)
    else:
        frame, left, right = random_fixture()
    if shuffle_dimension:
        if not clean:
            frame = frame.assign(m_stability=frame.blend_raw, debut=0)
        rng = np.random.default_rng(20261230)
        test = frame.loc[frame.date >= study.SEASONS[0][0]].copy()
        eligible = test.debut.eq(0)
        test["dimension_score"] = test.m_stability
        test.loc[eligible, "dimension_score"] = test[eligible].groupby("race").m_stability.transform(rng.permutation)
        pair = paired_scores(frame, left, dimension="stability", replacement=test[[*study.KEY, "dimension_score"]])
        arm = "stability"
    else:
        pair = paired_scores(frame, left, right)
        arm = "jockey_excess"
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        report = measure(pair, Path(tmp))
    return family({arm: report})[arm]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--null", type=Path, required=True, help="existing local scratch directory")
    parser.add_argument("--clean-roster", action="store_true")
    parser.add_argument("--shuffle-stability", action="store_true", help="hold F2 fixed and shuffle non-debut stability within races")
    args = parser.parse_args()
    result = null_run(args.null, clean=args.clean_roster, shuffle_dimension=args.shuffle_stability)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    print(f"亂數試行 {result['ranking']['races']} 場，Holm p={result['p_holm']:.3f}。")
    print("判決：" + result["decision"])
    if result["decision"] == "過關":
        raise SystemExit(1)
