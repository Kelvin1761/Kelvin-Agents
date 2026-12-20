"""EXP-210. Historical diagnostic of neighboring runners. No scoring changes."""
from collections import Counter, defaultdict
import csv
import gzip
import json
import math
from pathlib import Path
import sys

import dataset
import straight
from straight_diagnostic import START, END, COHORTS

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
from hkjc_racing_engine import run_style


def build_style_table(source, first_seen=None):
    groups, seen = defaultdict(list), set()
    for item in source:
        date = straight._day(item["Date"]).isoformat()
        code = item["HorseID"]
        race = dataset.integer(item["RaceNo"])
        if (not "2019-09-01" <= date <= END or not race or not code or (date, code) in seen):
            raise ValueError("bad date, race or duplicate horse")
        seen.add((date, code))
        if first_seen is not None:
            first_seen[code] = min(first_seen.get(code, date), date)
        if dataset.integer(item["Rank"]) is not None:
            groups[date, race].append(item)
    history = defaultdict(list)
    for (day, _), runners in sorted(groups.items()):
        for row in runners:
            running = row["RunningPos"].split()
            if not running or not running[0].isdigit():
                continue
            fraction = run_style.fraction(running[0], len(runners))
            if fraction is not None:
                history[row["HorseID"]].append([day, round(fraction, 4)])
    return {"horses": dict(history)}


def adjacent(first, runners, day, history):
    if any(type(r.get("draw")) is not int or r["draw"] < 1 for r in runners):
        return "unknown"
    if len({r["draw"] for r in runners}) != len(runners):
        raise ValueError("duplicate stall")
    neighbors = [r for r in runners if abs(r["draw"] - first["draw"]) == 1]
    styles = [run_style.habitual(n["id"], day, history) for n in neighbors]
    if any(x and x["code"] == "F" for x in styles):
        return "front"
    return "other" if styles and all(styles) else "unknown"


def describe(rows):
    n = len(rows)
    wins = sum(row["win"] for row in rows)
    expected = math.fsum(row["p"] for row in rows)
    return dict(n=n, wins=wins, expected=round(expected, 6),
                gap=round((expected - wins) / n, 7) if n else None)


def delta(rows):
    groups = {name: [x for x in rows if x["group"] == name] for name in ("front", "other")}
    if not all(groups.values()):
        return None
    def gap(group):
        return math.fsum(x["p"] - x["win"] for x in groups[group]) / len(groups[group])
    return gap("front") - gap("other")


def compare(rows):
    dates = sorted({row["date"] for row in rows})
    seasons = sorted({row["season"] for row in rows})
    def table(values):
        return {key: describe([r for r in values if r["group"] == key]) for key in ("front", "other", "unknown")}
    by_band = defaultdict(list)
    for r in rows:
        if r["band"] and r["group"] != "unknown":
            by_band[r["season"], r["band"]].append(r)
    paired = [(len(records), delta(records)) for records in by_band.values() if delta(records) is not None]
    common = sum(n for n, _ in paired)
    changes = [delta([x for x in rows if x["date"] != day]) for day in dates]
    defined = [x for x in changes if x is not None]
    return dict(all=describe(rows), groups=table(rows),
                seasons={s: table([r for r in rows if r["season"] == s]) for s in seasons},
                difference=delta(rows), usable_leaveouts=len(defined), day_count=len(dates),
                omit_day=[min(defined), max(defined)] if defined else None,
                matched_strata=len(paired), matched_races=common,
                matched_difference=math.fsum(n * v for n, v in paired) / common if common else None)


def analyse(events, history, days, collect=None):
    groups = {str(d): [] for d in COHORTS}
    count, keys = Counter(), set()
    for event in events:
        day, ps = straight._validate(event)
        key = event["date"], event["race"]
        if key in keys or key[0] not in days or key[0] > END:
            raise ValueError("invalid development race")
        keys.add(key)
        if key[0] < START:
            continue
        field = event["runners"]
        count["all_runners"] += len(field)
        if (event["venue"] != "沙田" or event["track"] != "Turf"
                or event["distance"] not in COHORTS):
            continue
        if ps is None:
            raise ValueError("missing baseline")
        i, = [i for i, r in enumerate(field) if r["rank"] == 1]
        if not math.isclose(ps[i], max(ps), abs_tol=1e-12):
            raise ValueError("baseline rank mismatch")
        top = field[i]
        if event["distance"] == 1000:
            for runner in field:
                count["all_straight_" + adjacent(runner, field, key[0], history)] += 1
        band = straight._group(event, top)
        groups[str(event["distance"])].append(dict(
            date=key[0], season=straight._season(day), p=ps[i], win=int(top["finish"] == 1),
            group=adjacent(top, field, key[0], history), band=band[1] if band else None))
        if collect is not None:
            collect(event['distance'], groups[str(event['distance'])][-1].copy(), top, field, history)
    return dict(coverage=dict(count), by_course={k: compare(v) for k, v in groups.items()},
                eligible_for_promotion=False)


def run(root, collect=None, first_seen=None):
    days, pack, events, _ = dataset.load_inputs(root)
    if (len(days) != 352 or len(events) != 3156 or len(pack) != 3156
            or dataset.monthly_probabilities(events, pack) != 33):
        raise ValueError("development inventory changed")
    with gzip.open(dataset.pinned(root/"work/data/pit_rows_dev.csv.gz"), "rt", encoding="utf-8-sig") as source:
        table = build_style_table(csv.DictReader(source), first_seen)
    result = analyse(events, table, set(days), collect)
    for distance, n, wins in (("1000", 111, 25), ("1200", 357, 104)):
        aggregate = result["by_course"][distance]["all"]
        if aggregate["n"] != n or aggregate["wins"] != wins:
            raise ValueError("baseline mismatch")
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, allow_nan=False))
