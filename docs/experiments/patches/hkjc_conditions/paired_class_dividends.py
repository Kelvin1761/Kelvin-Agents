"""EXP-220. Expense and payout on matched pairs. No selection by price."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

import dataset
import paired_class_drop as study

replay = dataset.replay
POOLS = ("QIN", "QPL", "TCE")


def tickets(event, t, c):
    others = [r["n"] for r in sorted(event["runners"], key=lambda x: x["rank"])
              if r["n"] not in (t["n"], c["n"])]
    if not others or t["n"] == c["n"]:
        raise ValueError("no common anchor")
    sides = []
    for runner in (t, c):
        picks = [others[0], runner["n"]] + others[1:4]
        card = {key: replay.base.historic.bets(key, picks[:2])["banker"] for key in ("QIN", "QPL")}
        if len(picks) == 5:
            card["TCE"] = sorted(replay.ticket_preview.swap_two_orders(picks))
            if len(set(card["TCE"])) != 6:
                raise ValueError("incomplete interchange")
        sides.append(card)
    return sides


def pay(cards, market, table):
    if not cards or any(market not in c for pair in cards for c in pair):
        raise ValueError("incomplete tickets")
    values = [[replay.returns(table, c[market]) for c in pair] for pair in cards]
    return {name: math.fsum(row[ix] for row in values) / len(values)
            for ix, name in enumerate(("target", "control"))}


def describe(rows):
    stats = {}
    for k in ("target", "control"):
        paid = sorted((r[k] for r in rows), reverse=True)
        if any(not math.isfinite(v) or v < 0 for v in paid):
            raise ValueError("bad payout")
        stats[k] = dict(hits=sum(v > 0 for v in paid), paid=math.fsum(paid), largest=paid[0] if paid else None,
                        roi=[math.fsum(paid[n:]) / (len(paid)-n) - 1 if len(paid) > n else None for n in range(3)])
    return dict(n=len(rows), pairs=sum(r["pairs"] for r in rows), **stats)


def evaluate(days, events, pack, raw, supplement):
    groups, audit = defaultdict(list), Counter()
    total, races = 0, 0
    valid_dates = [d for d in days if d >= replay.TARGET_START]
    for event in study.handicap._validate(events):
        day = event["date"]
        if day < replay.TARGET_START:
            continue
        _, probs = study.straight._validate(event)
        if day not in valid_dates or probs is None:
            raise ValueError("invalid prior calendar")
        targets = [r for r in event["runners"] if study.rules._drop(event, r) and study.rules._two_drops(r)]
        cards = [tickets(event, t, c) for t, c in study.pair(event, targets, *study.COMPARISONS["same_two"])]
        if not cards:
            continue
        total += len(cards)
        races += 1
        source = pack[day, event["race"]][1]
        roster = {r["n"]: r["identity"] for r in event["runners"]}
        tables = replay.base.payout_tables(source, raw, supplement, audit, roster=roster)
        for m in POOLS:
            if m not in tables or any(m not in card for pair in cards for card in pair):
                audit["excluded_" + m] += 1
                continue
            value = pay(cards, m, tables[m])
            groups[m].append(dict(value, date=day, season=study.handicap._season(day), pairs=len(cards)))
    if (total, races, len(valid_dates)) != (775, 587, 264):
        raise ValueError("matched cohort changed")
    values, summary = {}, {}
    for m in POOLS:
        rows = groups[m]
        if not rows or len(rows) + audit["excluded_" + m] != races:
            raise ValueError("incomplete paired market")
        seasons = {s: describe([r for r in rows if r["season"] == s]) for s in sorted({r["season"] for r in rows})}
        summary[m] = dict(describe(rows), seasons=seasons)
        for side in ("target", "control", "delta"):
            values[m + "_" + side] = [dict(date=r["date"], diff=(r["target"] - r["control"]
                                                  if side == "delta" else r[side] - 1)) for r in rows]
    intervals = study.calendar_ci(valid_dates, values)
    for m in POOLS:
        missing = []
        for side in ("target", "control"):
            if not summary[m][side]["hits"]:
                intervals[m + "_" + side] = None
                missing.append(side)
        if missing:
            intervals[m + "_delta"] = None
    return dict(eligible_for_promotion=False, audit=dict(audit), results=summary, intervals=intervals)


def run(root, raw, supplement):
    days, pack, events, _ = dataset.load_inputs(root)
    if (len(days) != 352 or len(events) != 3156 or len(pack) != 3156 or
            dataset.monthly_probabilities(events, pack) != 33):
        raise ValueError("changed development inventory")
    return evaluate(days, events, pack, raw, supplement)


if __name__ == "__main__":
    print(json.dumps(run(*map(Path, sys.argv[1:])), sort_keys=True, allow_nan=False))
