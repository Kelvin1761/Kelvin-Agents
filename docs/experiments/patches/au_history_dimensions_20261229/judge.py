"""Offline, unregistered judge. Check the blind gate before opening any candidate."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import runpy
import sys

import numpy as np
import pandas as pd

from history import BASE_SHA, CLEAN_SINCE, EXTRA_LABELS, HERE, require_frozen
from pack import opened_dimensions, power_rate, precheck
from remote import CONTRASTS, JOINT_DIMS, KEY
from au_racing_engine.dimensions import MATRIX_WEIGHTS
import au_logloss_ruler as ruler
import blend_receipt
import market_ruler

sys.path.insert(0, str(HERE.parent / "racing_blend_refit_20261228"))
from judge_au import _to_ruler_races, _blend_series

holm = runpy.run_path(str(HERE.parent / "dim_confirm_20261226/judge.py"))["holm"]
FROZEN_BLEND = "652d56f03e578896631d94556c3dfea35f79d93112f29224e5621099e3a8ce1d"
DISPLAY = {"distance": "f_distance_score", "form_line": "m_form_line"}


def match(left, right):
    if left.duplicated(KEY).any() or right.duplicated(KEY).any():
        raise ValueError("duplicate runner")
    a = pd.MultiIndex.from_frame(left[KEY])
    b = pd.MultiIndex.from_frame(right[KEY])
    if len(a) != len(b) or not a.isin(b).all():
        raise ValueError("runner roster mismatch")
    return left.merge(right, on=KEY, validate="one_to_one")


def align_labels(rows, lab):
    # EXP-61 has no engine roster for these seven labels; never invent scores for them.
    idx = pd.MultiIndex.from_frame(lab[KEY])
    surplus = ~idx.isin(pd.MultiIndex.from_frame(rows[KEY]))
    if set(idx[surplus]) != EXTRA_LABELS:
        raise ValueError("unexpected extra frozen result labels")
    return match(rows, lab.loc[~surplus, KEY + ["finish_pos", "sp"]])


def rerank(old, p):
    out = old.copy()
    groups = p.dropna().groupby(p.dropna(), sort=True)
    if len(groups) < 2:
        return out
    scores = np.sort(old.loc[p.notna()].to_numpy(float))
    offset = 0
    for _, prob in groups:
        out.loc[prob.index] = scores[offset : offset + len(prob)].mean()
        offset += len(prob)
    return out


def contribution(dim):
    return 1.0 if dim == "race_shape" else MATRIX_WEIGHTS.get(dim, 0.1)


def versions(rows, dim, contrast):
    if dim == "joint":
        old = sum(rows[DISPLAY.get(d, "m_" + d)] * contribution(d) for d in JOINT_DIMS)
        coef = 1.0
    else:
        old = rows[DISPLAY.get(dim, "m_" + dim)].astype(float)
        coef = contribution(dim)
    lhs, rhs = old.copy(), old.copy()
    for _, g in rows.groupby("race_id", sort=False):
        history = g.history
        if contrast == "more_data":
            history = history.where(g.recent.notna())
            lhs.loc[g.index] = rerank(old.loc[g.index], g.recent.where(history.notna()))
        rhs.loc[g.index] = rerank(old.loc[g.index], history)
    return rows.assign(
        left_dim=lhs,
        right_dim=rhs,
        left=rows.ability + coef * (lhs - old),
        right=rows.ability + coef * (rhs - old),
    )


def pairs_by_field(scored):
    """Within-field top-three versus unplaced pairs, reported apart by result completeness."""
    totals = {s: dict(races=0, runners=0, pairs=0, left=0.0, right=0.0) for s in ("complete", "partial")}
    for _, group in scored.groupby("race_id"):
        g = group.dropna(subset=["finish_pos"])
        placed = int(g.finish_pos.le(3).sum())
        pairs = placed * (len(g) - placed)
        if not pairs:
            continue
        complete = group.field_size.eq(len(group)).all() and sorted(g.finish_pos) == list(range(1, len(group) + 1))
        box = totals["complete" if complete else "partial"]
        box["races"] += 1
        box["runners"] += len(g)
        box["pairs"] += pairs
        for side in ("left", "right"):
            runners = [{"ability": s, "pos": f} for s, f in zip(g[side + "_dim"], g.finish_pos)]
            box[side] += len(g) * ruler._auc({"rows": runners})
    for box in totals.values():
        for side in ("left", "right"):
            box[side] = box[side] / box["runners"] if box["runners"] else None
    return totals


def measured(folder, name, fn, *args, **kwargs):
    from ledger_io import atomic_write_text

    if folder is None:
        return fn(*args, **kwargs)
    path = folder / (name + ".json")
    if path.exists():
        return json.loads(path.read_text())
    result = fn(*args, **kwargs)
    atomic_write_text(path, json.dumps(result, allow_nan=False))
    return result


def compare(rows, left, right, checkpoint=None):
    a, b = (_to_ruler_races(rows, c) for c in (left, right))
    rank = measured(checkpoint, "rank", ruler.evaluate, a, b, nnull=200, seed=0, version="v2")
    market = measured(checkpoint, "market-sp", market_ruler.evaluate, a, b, since=CLEAN_SINCE)
    gap = market.get("paired", {}).get("gap_change", {})
    ok = (
        rank["verdict"] == "PASS"
        and not market["fit_failures"]
        and gap.get("days", 0) >= market_ruler.MIN_DAYS
        and gap.get("dll_per_race", np.inf) <= 0
    )
    result = dict(rank=rank, market=market, pass_chase=ok)
    if "bsp" in rows:
        prices = rows.set_index(KEY).bsp.to_dict()
        for arm in (a, b):
            for race in arm:
                rid = f"{race['date']}|{race['meeting']}|{race['race']}"
                for horse in race["rows"]:
                    value = prices[rid, horse["n"]]
                    horse["bsp"] = float(value) if pd.notna(value) else None
        result["bsp"] = measured(
            checkpoint, "market-bsp", market_ruler.evaluate, a, b, price_key="bsp", since=CLEAN_SINCE
        )
    return result


def blend_safe(result):
    delta = result["rank"].get("dlogloss", [])
    return bool(
        len(delta) == 3 and np.isfinite(delta).all() and delta[1] <= delta[2] and delta[0] <= 0 and delta[1] <= 0
    )


def compare_contrast(both, d, contrast, expected, mix, params, checkpoint=None):
    scored = versions(both, d, contrast)
    subset = match(scored[scored.date.isin(expected)], mix)
    for c in ("left", "right"):
        subset[c] = _blend_series(subset, c, params)
    pure, blended = (
        compare(df, "left", "right", checkpoint / side if checkpoint is not None else None)
        for side, df in (("engine", scored), ("blend", subset))
    )
    record = {"engine": pure, "blend": blended, "within_field": pairs_by_field(scored)}
    record["changed_runners"] = int((scored.right - scored.left).abs().gt(1e-10).sum())
    if d in DISPLAY:
        a, b = (_to_ruler_races(scored, c) for c in ("left_dim", "right_dim"))
        isolated = measured(
            checkpoint / "reference" if checkpoint is not None else None,
            "rank",
            ruler.evaluate,
            a,
            b,
            nnull=200,
            seed=0,
            version="v2",
        )
        record["display_only"] = isolated
    ps = [pure["rank"].get("p_dlogloss_ge0_boot")]
    if d in DISPLAY:
        ps.append(isolated.get("p_dlogloss_ge0_boot"))
    p = max(p if p is not None else 1.0 for p in ps)
    record["guards_met"] = (
        pure["pass_chase"] and blend_safe(blended) and (d not in DISPLAY or isolated["verdict"] == "PASS")
    )
    return record, p


def judge(receipt, features=None, labels=None, tabicl=None, predictions=None, checkpoint=None, bsp=None):
    rate = power_rate(receipt)
    family = {f"{d}/{c}": 1.0 for d, contrasts in CONTRASTS.items() for c in contrasts}
    if rate < 0.5:
        return dict(status="not_opened_power", power=rate, family_size=len(family), holm=holm(family))
    opened = opened_dimensions(receipt)
    if not opened:
        return dict(status="not_opened_dimension_power", family_size=len(family), holm=holm(family))
    for k, p in [("features", features), ("labels", labels), ("tabicl", tabicl)]:
        require_frozen(p, k)
    rows = pd.read_csv(features)
    lab = pd.read_csv(labels)
    rows = align_labels(rows, lab)
    if bsp is not None:
        rows = match(rows, pd.read_csv(bsp)[KEY + ["bsp"]])
    tab = pd.read_csv(tabicl)[KEY + ["p_win"]]
    expected = sorted(rows.date.unique())[60:]
    mix = match(rows[rows.date.isin(expected)][KEY], tab)
    params = blend_receipt.frozen()
    if params["frozen_sha256"] != FROZEN_BLEND or len(expected) != 50:
        raise ValueError("mixed baseline drift")
    params["clip"] = blend_receipt.CLIP
    results = {}
    for d in opened:
        pred = pd.read_csv(Path(predictions) / f"{d}.csv")
        if set(pred) != {*KEY, "dimension", "history", "recent"} or not pred.dimension.eq(d).all():
            raise ValueError("wrong prediction columns")
        for c in ("history", "recent"):
            if not pred[c].dropna().between(0, 1).all():
                raise ValueError("invalid model probability")
        both = match(rows, pred)
        for contrast in CONTRASTS[d]:
            key = f"{d}/{contrast}"
            name = f"{d}-{contrast}"
            print("judging " + key, file=sys.stderr, flush=True)
            results[key], family[key] = measured(
                checkpoint,
                name,
                compare_contrast,
                both,
                d,
                contrast,
                expected,
                mix,
                params,
                checkpoint / name if checkpoint is not None else None,
            )
    adjusted = holm(family)
    for k, v in results.items():
        v["research_screen_met"] = v["guards_met"] and adjusted[k] < 0.05
    return dict(family_size=len(family), results=results, holm=adjusted)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--power", type=Path)
    mode.add_argument("--precheck", type=Path)
    ap.add_argument("--panel", type=Path, help="coverage only, after first power screen")
    for name in (*BASE_SHA, "predictions", "bsp"):
        ap.add_argument("--" + name, type=Path)
    a = ap.parse_args()
    if a.precheck:
        if any((a.features, a.labels, a.tabicl, a.predictions, a.bsp)):
            ap.error("precheck only reads the frozen baseline")
        result = precheck(a.precheck, a.panel)
    else:
        result = judge(json.loads(a.power.read_text()), a.features, a.labels, a.tabicl, a.predictions, bsp=a.bsp)
    print(json.dumps(result, indent=2, default=str, allow_nan=False))
