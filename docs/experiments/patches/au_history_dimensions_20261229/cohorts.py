"""Count usable training races separately from retrospective or incomplete results."""

import argparse
import json
from pathlib import Path

import pandas as pd

from history import CLEAN_SINCE, END
from remote import GROUPS, INVENTORY


def dated_form_evidence(formal):
    """Lower bound without assigning a discovery date to the retrospective result CSV."""
    old = formal[(formal.day < CLEAN_SINCE) & formal.finish.notna()].copy()
    old["known"] = old.first_seen_by_field.map(lambda raw: json.loads(raw)["finish"])
    # Only a dated formguide can add a placing after race day. Raw-first facts are
    # deliberately excluded even if a later formguide would have confirmed them.
    old = old[old.known > old.day]
    first = old.groupby("horse").known.transform("min")
    eligible = old[first < old.day]
    result = {}
    for day in (CLEAN_SINCE, END):
        usable = eligible[eligible.known < day]
        result[day] = dict(races=usable.race_id.nunique(), runners=len(usable))
    return result


def census_by_dimension(folder):
    h = pd.read_csv(
        folder / "history.csv.gz",
        usecols=[
            "day",
            "venue",
            "race",
            "trial",
            "starters",
            "finish",
            "runner_l600",
            "horse",
            "first_seen_by_field",
        ],
    )
    p = pd.read_csv(folder / "panel.csv.gz")
    if h.day.max() > END or p.date.max() > END:
        raise ValueError("outside development")
    formal = h.loc[~h.trial].copy()
    formal["race_id"] = formal.day + "|" + formal.venue + "|" + formal.race.astype(str)
    old = formal[formal.day < CLEAN_SINCE]
    sizes = old.groupby("race_id").agg(
        rows=("day", "size"),
        stated=("starters", "max"),
        classified=("finish", "count"),
        ranks=("finish", "nunique"),
        first=("finish", "min"),
        last=("finish", "max"),
    )
    complete = sizes.index[
        (sizes.rows == sizes.stated)
        & (sizes.classified == sizes.stated)
        & (sizes.ranks == sizes.stated)
        & sizes["first"].eq(1)
        & sizes["last"].eq(sizes.stated)
    ]
    data = p[p.date < CLEAN_SINCE]
    rows = {}
    for dim, names in (INVENTORY | {"joint": GROUPS["joint"]}).items():
        x = data[data[list(names)].notna().any(axis=1) & data.finish_pos.notna()]
        by_day = {}
        for asof in (CLEAN_SINCE, END):
            known = x[(x.label_from < asof) & (x.label_until.fillna("9999") >= asof)]
            races = known.groupby("race_id")
            positions = races.finish_pos.agg(["min", "max", "nunique", "size"])
            by_day[asof] = dict(
                races=len(positions),
                runners=len(known),
                confirmed_complete=int(positions.index.isin(complete).sum()),
                entire_field_trainable=int(
                    positions["size"]
                    .eq(sizes.stated.reindex(positions.index))
                    .loc[positions.index.isin(complete)]
                    .sum()
                ),
                at_least_two_ranks=int((positions["nunique"] >= 2).sum()),
                top3_vs_unplaced=int(((positions["min"] <= 3) & (positions["max"] > 3)).sum()),
            )
        rows[dim] = by_day
    individual = formal[formal.runner_l600.notna()]
    return dict(
        asof_exclusive=True,
        predev_training=rows,
        joint_dev_races=int(
            p.loc[(p.date >= CLEAN_SINCE) & p[list(GROUPS["joint"])].notna().any(axis=1), "race_id"].nunique()
        ),
        dated_form_only_prior_and_label=dated_form_evidence(formal),
        historical_complete_fields=len(complete),
        observed_individual_splits=dict(
            runners=len(individual),
            races=individual.race_id.nunique(),
            earliest_event=individual.day.min() if len(individual) else None,
        ),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    a = ap.parse_args()
    print(json.dumps(census_by_dimension(a.folder), indent=2))
