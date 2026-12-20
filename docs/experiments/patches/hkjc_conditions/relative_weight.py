"""EXP-214/215. Reconstructed actual weights only, never pre-race inputs."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

import class_probability as baseline
import dataset
import handicap

sys.path.insert(0, str(Path(__file__).resolve().parents[4] /
                       ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
from hkjc_auto_orchestrator import _parse_racecard_meta


def read_card(event, raw):
    """Use the engine parser. Historical cards encode result weights without separate claims."""
    _, info = _parse_racecard_meta(raw)
    for r in event["runners"]:
        meta = info.get(str(r["n"]))
        if not meta or meta["horse_code"] != r["id"] or meta["hkjc_horse_id"] != r["identity"]:
            raise ValueError("card identity mismatch")
        wt, claim = meta["weight"], meta["jockey_claim"]
        if wt is not None and (type(wt) is not int or wt <= 0 or type(claim) is not int or claim < 0):
            raise ValueError("invalid card weight")
        r["load"], r["claim"] = wt, claim


def relative(field):
    if len(field) < 2 or any(r.get("load") is None for r in field):
        return {}
    if any(type(r["load"]) is not int or r["load"] <= 0 for r in field):
        raise ValueError("invalid load")
    n, total = len(field), sum(r["load"] for r in field)
    return {r["id"]: (r["load"] * n - total, n - 1) for r in field}


def direction(diff):
    return "lighter" if diff < 0 else ("heavier" if diff else "equal")


def collect(events):
    handicap._validate(events)
    counts, index, rows = Counter(), {}, []
    for event in sorted(events, key=lambda x: (x["date"], x["race"])):
        field = event["runners"]
        race = (event["date"], event["race"])
        current = relative(field)
        day = event["date"]
        if len({r["identity"] for r in field}) != len(field) or any((day, r["identity"]) in index for r in field):
            raise ValueError("duplicate start")
        if handicap._date(day) >= handicap.EVAL_START:
            if (any(r["p"] is None for r in field) or sum(r["finish"] == 1 for r in field) != 1 or
                    not math.isclose(math.fsum(r["p"] for r in field), 1., abs_tol=1e-6)):
                raise ValueError("invalid field probabilities or finish")
            for r in field:
                counts["starts"] += 1
                if r["load"] is not None:
                    counts["loads"] += 1
                    counts["claims"] += int(r["claim"] > 0)
                    counts["result_diff"] += int(r["weight"] != r["load"])
                if not baseline._drop(event, r):
                    continue
                counts["drop"] += 1
                prior = r["prev"]
                old = index.get((prior["date"], r["identity"]))
                if not current:
                    counts["absent_current_loads"] += 1
                    continue
                if old is None:
                    counts["absent_prior_card"] += 1
                    continue
                if old["relative"] is None:
                    counts["absent_prior_loads"] += 1
                    continue
                if old["grade"] is None:
                    counts["ambiguous_prior_grade"] += 1
                    continue
                if old["id"] != r["id"] or old["grade"] != prior["grade"]:
                    raise ValueError("previous race conflict")
                a, b = current[r["id"]]
                c, d = old["relative"]
                rows.append(dict(day=day, race=race, season=handicap._season(day), grade=event["grade"],
                                 rank="first" if r["rank"] == 1 else "next_two" if r["rank"] <= 3 else "rest",
                                 relative=direction(a * d - c * b), absolute=direction(r["load"] - old["load"]),
                                 claimed=r["claim"] > 0, double=baseline._two_drops(r),
                                 same_jockey=r["jockey"] == prior["jockey"] if r["jockey"] and prior["jockey"] else None,
                                 same_trainer=r["trainer"] == prior["trainer"] if r["trainer"] and prior["trainer"] else None,
                                 p=r["p"], win=int(r["finish"] == 1)))
        for r in field:
            index[day, r["identity"]] = dict(load=r["load"], relative=current.get(r["id"]),
                                               grade=event["grade"], id=r["id"])
    return rows, dict(counts)

def split(rows, columns):
    groups = defaultdict(list)
    for row in rows:
        groups["/".join(str(row[k]) for k in columns)].append(row)
    return {k: dict(n=len(g), races=len({r["race"] for r in g}), wins=sum(r["win"] for r in g),
                    expected=math.fsum(r["p"] for r in g)) for k, g in groups.items()}


def contrast(rows, columns):
    """Residual win rate of relatively lighter horses minus heavier in shared strata."""
    groups = defaultdict(lambda: ([], []))
    for row in rows:
        if row["relative"] == "equal" or any(row[k] is None for k in columns):
            continue
        groups[tuple(row[k] for k in columns)][int(row["relative"] == "heavier")].append(row)
    pairs = [(a, b) for a, b in groups.values() if a and b]
    def mean(g):
        return math.fsum(x["win"] - x["p"] for x in g) / len(g)
    n = sum(len(a) + len(b) for a, b in pairs)
    return dict(strata=len(pairs), n=n, lighter=sum(len(a) for a, b in pairs),
                heavier=sum(len(b) for a, b in pairs),
                races=len({row["race"] for a, b in pairs for row in a + b}),
                diff=math.fsum((len(a) + len(b)) * (mean(a) - mean(b)) for a, b in pairs) / n if n else None)


def describe(rows):
    days = sorted({r["day"] for r in rows})
    results = {"n": len(rows), "days": len(days), "races": len({r["race"] for r in rows}),
               "splits": {key: split(rows, [key, "relative"] if key != "relative" else [key])
                          for key in ["relative", "absolute", "claimed", "double", "same_jockey", "same_trainer", "season"]}}
    base = ["season", "grade", "rank"]
    for group, columns in [("common", base), ("jockey", base + ["same_jockey"]),
                           ("trainer", base + ["same_trainer"]), ("within", ["race"])]:
        block = contrast(rows, columns)
        if group in ("common", "within"):
            values = [contrast([r for r in rows if r["day"] != d], columns)["diff"] for d in days]
            defined = [v for v in values if v is not None]
            block["omit_one_day"] = [min(defined), max(defined)] if defined else None
        results[group] = block
    return results


def run(root):
    days, pack, events, _ = dataset.load_inputs(root, inspect_card=read_card)
    if (len(days) != 352 or len(events) != 3156 or len(pack) != 3156
            or dataset.monthly_probabilities(events, pack) != 33):
        raise ValueError("changed development inventory")
    rows, counts = collect(events)
    if counts["starts"] != 28237 or counts["drop"] != len(rows) + sum(
            n for k, n in counts.items() if k.startswith(("absent_", "ambiguous_"))):
        raise ValueError("inconsistent coverage")
    # hkjc_history_replay_build reconstructs 負磅 from actual_wt, not declarations.
    if counts["claims"] or counts["result_diff"] or counts["loads"] != counts["starts"]:
        raise ValueError("unexpected reconstructed-weight provenance")
    return dict(eligible_for_promotion=False, observed_before_race=False,
                source="reconstructed_actual_wt", claim_coverage=None, counts=counts, result=describe(rows))


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, allow_nan=False))
