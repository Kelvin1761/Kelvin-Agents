"""EXP-212. Explain unavailable HK straight-course neighbor styles, dev only."""
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import straight_neighbors as study


def features(row, top, field, history, first_seen):
    day = row["date"]
    counts = {}
    for r in field:
        k = r["id"]
        if k in counts or k not in first_seen or first_seen[k] > day:
            raise ValueError("inconsistent history")
        counts[k] = len(study.run_style.prior_runs(k, day, history))
    own = counts[top["id"]] >= study.run_style.MIN_RUNS
    others = sum(n < study.run_style.MIN_RUNS for k, n in counts.items() if k != top["id"])
    reason = "known"
    if row["group"] == "unknown":
        if any(type(r.get("draw")) is not int or r["draw"] < 1 for r in field):
            reason = "draw"
        else:
            near = [r["id"] for r in field if abs(r["draw"] - top["draw"]) == 1]
            if not near:
                reason = "empty"
            elif any(not counts[k] and first_seen[k] == day for k in near):
                reason = "unseen"
            elif any(not counts[k] for k in near):
                reason = "no_valid"
            elif any(counts[k] < study.run_style.MIN_RUNS for k in near):
                reason = "one"
            else:
                raise ValueError("unexplained missing style")
    return dict(row, own=own, other_missing=others, size=len(field), reason=reason,
                unknown=reason != "known")


def matched(rows, columns):
    bins = defaultdict(lambda: [[], []])
    for row in rows:
        if row["band"] is not None:
            bins[tuple(row[col] for col in columns)][row["unknown"]].append(row["p"] - row["win"])
    pairs = [(len(a) + len(b), math.fsum(b) / len(b) - math.fsum(a) / len(a))
             for a, b in bins.values() if a and b]
    n = sum(size for size, _ in pairs)
    return {"races": n, "strata": len(pairs),
            "difference": math.fsum(size * diff for size, diff in pairs) / n if n else None}


def report(rows):
    def split(keys):
        bins = defaultdict(list)
        for row in rows:
            bins["/".join(str(row[k]) for k in keys)].append(row)
        return {key: study.describe(group) for key, group in bins.items()}

    summary = {"by_reason": split(["reason"]), "overall": split(["unknown"]),
               "by_own": split(["unknown", "own"]), "by_season": split(["unknown", "season"]),
               "by_others": split(["unknown", "other_missing"])}
    days = sorted({row["date"] for row in rows})
    for k, columns in (("basic", ["season", "band", "own"]),
                       ("exact", ["season", "band", "own", "other_missing", "size"])):
        block = matched(rows, columns)
        values = [matched([r for r in rows if r["date"] != d], columns)["difference"] for d in days]
        defined = [diff for diff in values if diff is not None]
        block.update(days=len(days), defined=len(defined),
                     omit_day=[min(defined), max(defined)] if defined else None)
        summary[k] = block
    return summary


def run(root):
    first_seen, groups = {}, defaultdict(list)
    def collect(distance, row, top, field, history):
        groups[distance].append(features(row, top, field, history, first_seen))
    source = study.run(root, collect, first_seen)
    reports = {}
    for distance, rows in groups.items():
        missing = source["by_course"][str(distance)]["groups"]["unknown"]
        if study.describe([r for r in rows if r["unknown"]]) != missing:
            raise ValueError("unreconciled neighbors")
        reports[str(distance)] = report(rows)
    return dict(eligible_for_promotion=False, by_course=reports)


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, allow_nan=False))
