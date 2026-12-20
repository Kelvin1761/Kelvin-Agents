"""EXP-129, model-only, chronological comparison using existing HK development scores.

Nothing here opens a sealed evaluation set, places bets or changes calibration files.
The original input is a replay, not a real-time prediction ledger.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, time
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import numpy as np

_spec = importlib.util.spec_from_file_location("hk_paired_aggregate", Path(__file__).with_name("aggregate.py"))
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)
import model_probability as model  # noqa: E402
from exotic_probability import fit_lambdas  # noqa: E402
import ticket_preview  # noqa: E402

TARGET_START = "2021-09-01"
MARKETS = {"QIN": "Q", "QPL": "QP", "TCE": "Trifecta"}
CONTROL = ("banker", "box")
METHODS = ("three", *CONTROL)
HK = ZoneInfo("Asia/Hong_Kong")


def load_pinned(source):
    source = Path(source)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 64 * 1024**2:
        raise ValueError("development source")
    blob = source.read_bytes()
    if hashlib.sha256(blob).hexdigest() != base.historic.SHA:
        raise ValueError("unexpected development scores")
    all_cards = [json.loads(line) for line in blob.splitlines()]
    days = sorted({r["date"] for r in all_cards})
    raw = {(r["date"], r["race"]): r for r in all_cards}
    frozen, reject = base.historic.freeze(source)
    if (len(raw), len(days), len(frozen), sum(reject.values())) != (3323, 352, 3156, 167):
        raise ValueError("development denominator")
    pack = {}
    for row in frozen:
        key = row["date"], row["race"]
        card = raw[key]
        abilities = {h["n"]: float(h["raw"]) for h in card["horses"]}
        if (any(type(i) is not int or i < 1 for i in abilities)
                or set(abilities) != set(row["positions"])
                or any(not math.isfinite(a) for a in abilities.values())
                or len(set(row["picks"])) != 5):
            raise ValueError("runner identity")
        pack[key] = (abilities, row)
    if len(pack) != len(frozen):
        raise ValueError("duplicate race")
    return days, pack, reject


def monthly_fit(pack, cutoff):
    """Fit only on earlier completed months; no current month inputs."""
    train = []
    for (day, number), (scores, race) in sorted(pack.items()):
        if day >= cutoff:
            continue
        ids = sorted(scores)
        train.append({"date": day, "meeting": race["venue"], "race": number,
                      "rows": [{"ability": scores[i], "pos": race["positions"][i]} for i in ids]})
    params = model.params_before(train, cutoff, "hkjc")
    if params["status"] != "ok" or params["fit_until"] >= cutoff or not params["beta_win"] > 0:
        raise ValueError("insufficient development calibration")
    xs = []
    for event in train:
        positions = [r["pos"] for r in event["rows"]]
        xs.append({"x": np.array([r["ability"] for r in event["rows"]]),
                   "n": len(positions), "order": [positions.index(p) for p in (1, 2, 3)]})
    second, third = fit_lambdas(xs, params["beta_win"])
    fit = {"lambda2": second, "lambda3": third, "fit_until": max(r["date"] for r in train)}
    return params, fit


def picks_before(scores, day, params, fit, *, with_order=False):
    if max(fit["fit_until"], params["fit_until"]) >= day[:7] + "-01":
        raise ValueError("not an earlier month")
    ids = sorted(scores)
    x = [scores[i] for i in ids]
    distribution = ticket_preview.distribution(ids, model.win_probs(x, params["beta_win"]),
                                               model.top3_probs(x, params, "hkjc"), fit, day)
    # The no-price API requires a time object. This is a calendar boundary,
    # never taken as evidence of a capture, a publication or a jump time.
    calendar = datetime.combine(date.fromisoformat(day), time.min, tzinfo=HK)
    view = ticket_preview.preview(distribution, quotes={}, start=calendar, sealed=None, fixed=False)
    out = {}
    for market, key in MARKETS.items():
        rows = view["pools"][key]["rows"]
        legs = [tuple(row["numbers"]) for row in rows]
        if (len(legs) != 3 or len(set(legs)) != 3
                or any("price" in row or "ev" in row for row in rows)
                or any(not set(leg) <= set(ids) or len(set(leg)) != (3 if key == "Trifecta" else 2)
                       for leg in legs)):
            raise ValueError("ambiguous ticket")
        out[market] = legs
    if with_order:
        return out, distribution['Trifecta']
    return out


def forecast(pack, *, log=False):
    """Separate the complete prediction pass from dividend processing."""
    results = {}
    fitted = {}
    for (day, number), (scores, _) in sorted(pack.items()):
        if day < TARGET_START:
            continue
        cutoff = day[:7] + "-01"
        if cutoff not in fitted:
            fitted[cutoff] = monthly_fit(pack, cutoff)
            if log:
                print("fitted", len(fitted), "through", fitted[cutoff][1]["fit_until"],
                      "projected", len(results), file=sys.stderr, flush=True)
        results[day, number] = picks_before(scores, day, *fitted[cutoff])
    return results, len(fitted)


def returns(table, tickets):
    if not tickets or len(set(tickets)) != len(tickets):
        raise ValueError("ambiguous strategy stake")
    # One unit per race. A QP race can have several winning tickets.
    return math.fsum(table.get(ticket, 0) / 10 for ticket in tickets) / len(tickets)


def season(day):
    d = date.fromisoformat(day)
    return str(d.year if d.month >= 9 else d.year - 1)


def totals(events):
    return {m: {"n": len(events), "hits": sum(x[m] > 0 for x in events),
                "return": math.fsum(x[m] for x in events), "best": max((x[m] for x in events), default=0)}
            for m in METHODS}


def evaluate(days, pack, projections, raw, supplement, *, log=False):
    counts = Counter()
    summaries = defaultdict(lambda: defaultdict(list))
    matrix = []
    projected = {(d, n) for d, n in pack if d >= TARGET_START}
    if set(projections) != projected or sorted(set(days)) != days or not all(d in days for d, _ in pack):
        raise ValueError("incomplete projections")
    by_day = defaultdict(list)
    for d, n in sorted(projections):
        by_day[d].append(n)
    for day in days:
        if day < TARGET_START:
            continue
        daily = defaultdict(list)
        for number in by_day[day]:
            key = day, number
            source = pack[key][1]
            tables = base.payout_tables(source, raw, supplement, counts)
            counts["forecast"] += 1
            if log and counts["forecast"] % 250 == 0:
                print("checked", counts["forecast"], file=sys.stderr, flush=True)
            for market in MARKETS:
                if market not in tables:
                    counts["unpriced_or_unmatched_" + market] += 1
                    continue
                strategies = base.historic.bets(market, source["picks"])
                strategies["three"] = projections[key][market]
                event = {m: returns(tables[market], strategies[m]) for m in METHODS}
                daily[market].append(event)
                summaries[season(day)][market].append(event)
                summaries["all"][market].append(event)
                first = source["picks"][0]
                if all((leg[0] == first if market == "TCE" else first in leg)
                       for leg in strategies["three"]):
                    counts["three_banker_" + market] += 1
        row = []
        for market in MARKETS:
            sub = totals(daily[market])
            for control in CONTROL:
                row.extend((len(daily[market]), sub["three"]["return"], sub[control]["return"]))
        matrix.append(row)
    report = {s: {m: totals(races[m]) for m in MARKETS} for s, races in summaries.items()}
    for m in MARKETS:
        if report["all"][m]["three"]["n"] + counts["unpriced_or_unmatched_" + m] != len(projected):
            raise ValueError("incomplete payout accounting")
    return {"counts": dict(counts), "summary": report, "matrix": matrix}


def run(source, raw, supplement, *, log=False):
    days, pack, reject = load_pinned(source)
    projections, n_fit = forecast(pack, log=log)
    report = evaluate(days, pack, projections, raw, supplement, log=log)
    report.update(eligible=len(pack), warmup=len(pack)-len(projections), rejected=dict(reject),
                  n_months=n_fit, all_days=len(days), eligible_for_promotion=False)
    return report


if __name__ == "__main__":
    print(json.dumps(run(*map(Path, sys.argv[1:]), log=True), allow_nan=False, sort_keys=True))
