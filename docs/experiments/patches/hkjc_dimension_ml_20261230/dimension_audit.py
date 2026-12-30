"""Audit input revisions and reproduce the pooled jockey diagnostic on the clean roster."""
import gzip
import json

import numpy as np
import pandas as pd
from hkdim_panel import OUT, dev, panel, study, verified
from rebuild import _parse_racecard_meta, digest
from shared_wong_choi.dimension_deep_remote import fit, past

# Inputs available in the sealed projection. An empty raw family is evidence of
# a missing source, not permission to substitute another dimension's predictors.
INPUTS = {
    "stability": ["f_form_score", "f_consistency_score", "x_n_past", *past("pos", "lbw")],
    "race_shape": ["f_race_shape_context_score", "f_draw_score", "x_draw", "x_hv", "x_awt", "x_field", "x_dist"],
    "horse_health": ["f_risk_score", "x_days"],
    "distance_fit": ["f_distance_score", "f_same_distance_signal_score", *past("ddist", "pos")],
    "class_advantage": ["f_class_score", "f_weight_score", "x_rating", "x_wt", "x_cls"],
    "sectional": ["f_speed_score"],
    "form_line": ["f_formline_strength_score"],
    "trackwork": ["f_trackwork_trend_score"],
    "trainer_signal": ["f_jockey_score", "f_trainer_score"],
}


def changes(frame):
    manifest = study.registered()
    diff = verified(OUT / "tables/row_diff.csv.gz", manifest)
    stamp = json.loads((OUT / "clean/manifest.json").read_text())
    engine = verified(OUT / "clean/engine_row_diff.csv.gz", stamp)
    # Count each retained runner once even when several corrections touched it.
    # First old value vs final clean table removes intermediate reversals.
    first = pd.concat([diff, engine], ignore_index=True).drop_duplicates(["race", "n", "field"])
    index = frame.set_index(["race", "n"])
    out = {}
    for arm, cols in INPUTS.items():
        picked = set()
        for col in cols:
            values = first.loc[first.field.eq(col)].set_index(["race", "n"]).old
            ids = values.index.intersection(index.index)
            before = pd.to_numeric(values.loc[ids])
            after = index.loc[ids, col]
            picked.update(ids[~np.isclose(before, after, equal_nan=True, rtol=0, atol=1e-9)])
        out[arm] = dict(changed_runners=len(picked), changed_races=len({r for r, _ in picked}),
                        score_levels=int(frame["m_" + arm].nunique()))
    return out


def card_rows(lines):
    rows = []
    for line in lines:
        meeting, number, text = json.loads(line)
        dev(meeting[:10])
        _, entries = _parse_racecard_meta(text)
        for n, r in entries.items():
            if n.isdigit():
                rows.append(dict(meeting=meeting, number=number, n=int(n), id=r["hkjc_horse_id"],
                                 jockey=r["jockey"], claim=r["jockey_claim"], carried=r["weight"]))
    return pd.DataFrame(rows)


def with_riders(frame, cards):
    data = frame.merge(cards, how="left", on=["meeting", "number", "n", "id"],
                       validate="1:1", indicator=True)
    if not data._merge.eq("both").all() or not np.isclose(data.x_wt, data.carried, equal_nan=True).all():
        raise ValueError("unpaired clean card identity or effective weight")
    return data.drop(columns="_merge")


def jockey(frame):
    path = OUT / "dev-cards.jsonl.gz"
    if digest(path) != study.registered()["source_sha256"][str(path)]:
        raise ValueError("different dev cards")
    with gzip.open(path, "rt") as stream:
        data = with_riders(frame, card_rows(stream))
    claims = int(data.claim.gt(0).sum())
    data = data[data.pos.between(1, 29) & data.sp.gt(0)].copy()
    group = data.groupby("race").raw
    data = data[group.transform("size") >= 5].copy()
    group = data.groupby("race").raw
    z = (data.raw - group.transform("mean")) / group.transform("std", ddof=0).replace(0, 1)
    x = np.column_stack([np.ones(len(data)), z, z**2, np.log(group.transform("size"))])
    y = data.pos.le(3).astype(float)
    p = 1 / (1 + np.exp(-x @ fit(x, y.to_numpy(), np.zeros(x.shape[1]))))
    data["excess"], data["variance"] = y-p, p*(1-p)
    groups = data.groupby("jockey").agg(e=("excess", "sum"), v=("variance", "sum"), n=("excess", "size"))
    groups = groups[groups.n >= 60]
    data["season"] = data.date.map(study.v52.season)
    per = data.groupby(["jockey", "season"]).excess.agg(["mean", "size"]).reset_index()
    per = per[per["size"] >= 100]
    paired = per.merge(per.assign(season=per.season-1), on=["jockey", "season"])
    def band(mask):
        s = data[mask]
        return [len(s), 100*s.excess.mean(), 196*np.sqrt(s.variance.sum())/len(s)]
    return dict(races=data.race.nunique(), runners=len(data), named=int(data.jockey.ne("").sum()),
                claim_runners=claims, low=band(data.f_jockey_score < 55), high=band(data.f_jockey_score >= 75),
                chi2=(groups.e**2/groups.v).sum(), groups=len(groups), pairs=len(paired),
                correlation=paired.mean_x.corr(paired.mean_y))


if __name__ == "__main__":
    frame = panel()
    report = dict(rows=len(frame), races=frame.race.nunique(), excluded=sorted(map(int, study.exclusions())),
                  seasons=frame.groupby(frame.date.map(study.v52.season)).race.nunique().to_dict(),
                  changed=changes(frame), jockey=jockey(frame))
    print(json.dumps(report, indent=2, allow_nan=False))
