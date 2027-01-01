"""EXP-20270102-09 design power from sealed metadata and historical A/M day totals."""
import json
import math
import runpy
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import NormalDist

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tennis_event_reuse_20261230"))
from incumbent import MODEL, RESULTS, SCRATCH, gate, sha

FIRST_A = "2023-04-10"
FIRST, LAST = "2023-05-01", "2023-12-31"
IDEAL = .001
NORMAL = NormalDist()


def dates_in_scope(rows):
    for row in rows:
        day = row[1]
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
            raise ValueError("invalid start date")
        if day <= LAST:
            yield row


def assess(meta, walk, old):
    """Match the original dense day index to calendar dates before selecting loss totals."""
    sides = {}
    for mid, day, tour, tier in dates_in_scope(meta):
        if mid in sides or tour not in ("ATP", "WTA") or not isinstance(tier, str) or not tier:
            raise ValueError("duplicate match or missing/conflicting tour and tier")
        sides[mid] = day, tour, tier
    calendar = sorted({day for day, _, _ in sides.values()})
    ranks = {day: i for i, day in enumerate(calendar)}
    counts, tours, tiers, months = Counter(), Counter(), Counter(), Counter()
    seen = set()
    for mid, day in dates_in_scope(walk):
        if mid in seen or mid not in sides or sides[mid][0] != day or day < FIRST_A:
            raise ValueError("duplicate or inconsistent walk-forward identity/date")
        seen.add(mid)
        counts[day] += 1
        if day >= FIRST:
            _, tour, tier = sides[mid]
            tours[tour] += 1
            tiers[tier] += 1
            months[day[:7]] += 1

    ordinals = old["days"]
    totals = old["sums"]
    if (old["date_from"] != FIRST_A or set(("A", "M")) - totals.keys()
            or ordinals != sorted(set(ordinals))
            or any(len(v) != len(ordinals) for v in (old["n"], totals["A"], totals["M"]))):
        raise ValueError("incomplete historical day totals")
    dates = sorted(counts)
    within = [i for i, r in enumerate(ordinals) if 0 <= r < len(calendar)]
    if (not dates or dates[0] != FIRST_A or [ranks[d] for d in dates] != [ordinals[i] for i in within]
            or [counts[d] for d in dates] != [old["n"][i] for i in within]):
        raise ValueError("missing or conflicting historical date/count")

    indices = [i for i in within if calendar[ordinals[i]] >= FIRST]
    n = [old["n"][i] for i in indices]
    sums = {arm: [totals[arm][i] for i in indices] for arm in ("A", "M")}
    if len(n) < 4 or not all(math.isfinite(v) and v >= 0 for arm in sums.values() for v in arm):
        raise ValueError("insufficient days or invalid historical losses")
    stat = runpy.run_path(str(HERE.parent / "tennis_mlalone_20261227/judge.py"))["stat"]
    try:
        se = stat(dict(n=n, sums=sums, part=[4*i//len(n) for i in range(len(n))]), "A", "M")["se"]
    except ZeroDivisionError as exc:
        raise ValueError("historical uncertainty unmeasurable") from exc
    if not math.isfinite(se) or se <= 0:
        raise ValueError("historical uncertainty unmeasurable")

    critical = max(1.96, NORMAL.inv_cdf(1 - .05/3))
    ideal = NORMAL.cdf(IDEAL/se - critical)
    tiers.setdefault("ITF", 0)
    return dict(first=calendar[ordinals[indices[0]]], last=calendar[ordinals[indices[-1]]],
                rows=sum(n), days=len(n), warmup_rows=sum(counts.values())-sum(n),
                tour=dict(tours), tier=dict(tiers), by_month=dict(months),
                se=se, ideal_gain=IDEAL, ideal_pass=ideal, proceed=ideal >= .5,
                ideal_pass_lenient=NORMAL.cdf(IDEAL/se - 1.96), gain_for_50pct=se*critical,
                gain_for_80pct=se*(critical + NORMAL.inv_cdf(.8)),
                sensitivity={str(g): NORMAL.cdf(g/se - critical) for g in (.002, .0032)})


def projection(paths, cols):
    for path in paths:
        frame = pd.read_csv(path, usecols=cols, keep_default_na=False)
        yield from frame[cols].itertuples(index=False, name=None)


def main():
    tables, hashes = gate.verified_inputs(SCRATCH / "dim-confirm-20261226/tennis2")
    walk = MODEL / "walk_forward_pred.csv"
    history = RESULTS / "tennis-alone-20261227-a/attempt-1/alone.json"
    source = json.loads(gate.MANIFEST.read_bytes())["vs_production"]
    if (hashes != source["inputs_sha256"] or sha(walk) != source["walk_forward_sha256"]
            or sha(history) != source["colab_result_sha256"]):
        raise ValueError("original A evidence fingerprint changed")
    report = assess(projection(tables, ["match_id", "date", "tour", "tier"]),
                    projection([walk], ["match_id", "date"]), json.loads(history.read_bytes()))
    report["inputs_sha256"] = {**hashes, walk.name: source["walk_forward_sha256"],
                               history.name: source["colab_result_sha256"]}
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
