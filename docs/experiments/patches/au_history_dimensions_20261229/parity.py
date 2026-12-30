"""Compare reconstructions on every eligible runner to both replay and verified archive scores."""

import argparse
from pathlib import Path
import json
import numpy as np
import pandas as pd

from history import CLEAN_SINCE, END, require_frozen, normalize_horse_name, normalize_venue_name
from remote import KEY
from au_racing_engine import draw, stability
from au_racing_engine.scoring import clip_score


def field_recon(field):
    q = field.prior_quality_raw.dropna()
    mu, sd = q.mean(), q.std(ddof=0)
    rebuilt = []
    for r in field.itertuples():
        raw = r.prior_quality_raw
        z = None if pd.isna(raw) else stability.field_z(raw, r.quality_runs, len(q), mu, sd)
        if z is None or r.overseas_proxy or pd.isna(r.quality_trip) or pd.isna(r.distance_m):
            rebuilt.append(np.nan)
        else:
            penalty, _ = stability.trip_change(r.distance_m, r.quality_trip)
            rebuilt.append(clip_score(clip_score(60 + 20 * z) + penalty))
    field = field.copy()
    field["historical_form_quality_score"] = rebuilt
    # Audit only. Result-file barrier, distance and roster are not predictors in the tree.
    field["historical_pace_map_score"] = np.nan
    if (
        field.barrier.notna().all()
        and field.distance.notna().all()
        and field.distance.nunique() == 1
        and field.historical_roster.all()
        and field.barrier.nunique() == len(field)
    ):
        bs = field.barrier.tolist()
        straight = draw.is_straight(field.venue.iloc[0], field.distance.iloc[0])
        field["historical_pace_map_score"] = [60 + draw.horse_adjustment(b, bs, straight) for b in bs]
    return field


def stats(x, y, tol):
    delta = (x - y).dropna().abs()
    both_neutral = x.loc[delta.index].eq(60) & y.loc[delta.index].eq(60)
    return dict(
        compared=len(delta),
        both_neutral=int(both_neutral.sum()),
        nonneutral_within_tolerance=int((~both_neutral & delta.le(tol + 1e-10)).sum()),
        within_tolerance=int(delta.le(tol + 1e-10).sum()),
        maximum_difference=float(delta.max()) if len(delta) else None,
        tolerance=tol,
    )


def audit(frozen, folder):
    require_frozen(frozen, "features")
    history = pd.read_csv(
        folder / "history.csv.gz", usecols=["day", "venue", "race", "horse", "trial", "barrier", "distance"]
    )
    history = history[(~history.trial) & (history.day >= CLEAN_SINCE)]
    panel = pd.read_csv(folder / "panel.csv.gz", usecols=["date", *KEY, "prior_quality_raw"])
    panel = panel[panel.date >= CLEAN_SINCE].merge(
        pd.read_csv(folder / "quality_inputs.csv.gz"), on=KEY, validate="one_to_one"
    )
    base = pd.read_csv(frozen)
    if base.date.max() > END or base.date.min() < CLEAN_SINCE:
        raise ValueError("not a development replay")
    base["venue"] = base.race_id.str.split("|", regex=False).str[1].map(normalize_venue_name)
    base["race"] = base.race_id.str.rsplit("|", n=1).str[-1].astype(int)
    base["name"] = base.horse.map(normalize_horse_name)
    k = ["date", "venue", "race"]
    hist = history.rename(columns={"day": "date", "horse": "name"})
    sizes = hist.groupby(k).size().rename("historical_size").reset_index()
    matched = base.drop(columns="barrier").merge(hist, on=[*k, "name"], how="left", validate="one_to_one")
    matched = matched.merge(sizes, on=k, how="left", validate="many_to_one")
    matched["historical_roster"] = (
        matched.groupby("race_id").horse_no.transform("size") == matched.historical_size
    )
    matched = matched.merge(panel.drop(columns="date"), on=KEY, validate="one_to_one", how="left")
    if len(matched) != len(panel) or len(matched) != len(base):
        raise ValueError("incomplete dev runner alignment")
    frame = pd.concat([field_recon(g) for _, g in matched.groupby("race_id")], ignore_index=True)
    sealed = pd.read_csv(folder / "sealed.csv.gz")
    frame = frame.merge(sealed, on=KEY, validate="one_to_one", how="left")
    out = {"frozen": len(frame), "sealed_matched": int(frame.manifest_sha256.notna().sum()), "features": {}}
    # Sealed feature CSVs are rounded to two decimals; ability is retained to four.
    for c in sealed.columns.difference([*KEY, "manifest_sha256"]):
        if c.startswith("archived_input_"):
            continue
        f = "ability" if c == "ability_score" else "f_" + c
        out["features"][c] = dict(
            replay_vs_sealed=stats(frame[f], frame[c], 0.00005 if f == "ability" else 0.005)
        )
        if "archived_input_" + c in frame:
            out["features"][c]["archive_inputs_vs_sealed"] = stats(
                frame["archived_input_" + c], frame[c], 0.005
            )
        if "historical_" + c in frame:
            hist = frame["historical_" + c]
            out["features"][c].update(
                history_vs_replay=stats(hist, frame[f], 0.005), history_vs_sealed=stats(hist, frame[c], 0.005)
            )
    row_cols = [
        *KEY,
        "manifest_sha256",
        "historical_form_quality_score",
        "form_quality_score",
        "f_form_quality_score",
        "historical_pace_map_score",
        "pace_map_score",
        "f_pace_map_score",
    ]
    row_cols += [c for c in sealed if c not in row_cols]
    frame[row_cols].to_csv(folder / "per_runner_reconciliation.csv.gz", index=False)
    (folder / "reconciliation.json").write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("features", type=Path)
    ap.add_argument("folder", type=Path)
    a = ap.parse_args()
    print(json.dumps(audit(a.features, a.folder), indent=2))
