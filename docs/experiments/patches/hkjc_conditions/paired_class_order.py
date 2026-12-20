"""EXP-218. Rank outcomes of the previously defined paired class-drop cohort."""
import json
from pathlib import Path
import sys

import dataset
import paired_class_drop as study

MAIN = ("first", "second", "third", "first_three", "pair_two", "pair_three")


def returns(r, anchor):
    position, other = r["finish"], anchor["finish"]
    return dict(first=position == 1, second=position == 2, third=position == 3,
                first_three=position <= 3, pair_two=max(position, other) <= 2,
                pair_three=max(position, other) <= 3,
                target_two_partner_three=position <= 2 and other <= 3)


def row(e, t, c):
    if t["n"] == c["n"] or len(e["runners"]) < 3:
        raise ValueError("pair needs a separate anchor")
    others = [r for r in e["runners"] if r["n"] not in (t["n"], c["n"])]
    anchor = min(others, key=lambda r: r["rank"])
    return dict(date=e["date"], season=study.handicap._season(e["date"]), target_rank=t["rank"],
                target=returns(t, anchor), control=returns(c, anchor))


def summary(rows):
    def stats(key, group):
        a = sum(r["target"][key] for r in group)
        b = sum(r["control"][key] for r in group)
        both = sum(r["target"][key] and r["control"][key] for r in group)
        return dict(target=a, control=b, both=both, difference=(a-b)/len(group) if group else None)
    labels = MAIN + ("target_two_partner_three",)
    counts = {k: stats(k, rows) for k in labels}
    for name in ["target", "control"]:
        if sum(counts[k][name] for k in labels[:3]) != counts["first_three"][name]:
            raise ValueError("inconsistent finishes")
    return dict(n=len(rows), results=counts)


def evaluate(days, events):
    days = [d for d in days if d >= dataset.replay.TARGET_START]
    rows = []
    for e in study.handicap._validate(events):
        if e["date"] < dataset.replay.TARGET_START:
            continue
        _, p = study.straight._validate(e)
        if p is None or e["date"] not in days:
            raise ValueError("missing calendar day or forecast")
        targets = [r for r in e["runners"] if study.rules._drop(e, r) and study.rules._two_drops(r)]
        rows.extend(row(e, a, b) for a, b in study.pair(e, targets, *study.COMPARISONS["same_two"]))
    overall = summary(rows)
    first = overall["results"]["first"]
    if (len(days), len(rows), first["target"], first["control"]) != (264, 775, 53, 34):
        raise ValueError("unexpected paired inventory")
    contrasts = {k: [dict(date=r["date"], diff=int(r["target"][k]) - int(r["control"][k]))
                     for r in rows] for k in MAIN}
    return dict(eligible_for_promotion=False, overall=overall,
                intervals=study.calendar_ci(days, contrasts),
                lower=summary([r for r in rows if r["target_rank"] > 3]),
                seasons={s: summary([r for r in rows if r["season"] == s])
                         for s in sorted({r["season"] for r in rows})})


def run(root):
    days, pack, events, _ = dataset.load_inputs(root)
    if (len(days) != 352 or len(events) != 3156 or len(pack) != 3156 or
            dataset.monthly_probabilities(events, pack) != 33):
        raise ValueError("changed development inventory")
    return evaluate(days, events)


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, allow_nan=False))
