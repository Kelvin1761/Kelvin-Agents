"""EXP-20261220-191. Change only the field basis, not rankings or their historical provenance."""
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import sys

import coverage_replay
import dead_heat_place
import roster_replay as replay
import selection_coverage as coverage

triple = replay.three_leg


def project(cards, rosters, calendar):
    """Keep only model and reconstructed roster fields before choosing. No rank outcomes."""
    projected, seen = [], set()
    for card in cards:
        key = card["date"], card["race"]
        if key in seen or key not in rosters:
            raise ValueError("ambiguous fixture")
        seen.add(key)
        ids = rosters[key]
        runners = [{"n": item["n"], "raw": item["raw"]} for item in card["horses"]]
        if (len(ids) != len(set(ids.values())) or len(ids) != len(runners)
                or set(ids) != {r["n"] for r in runners}):
            raise ValueError("scored roster mismatch")
        projected.append({"date": key[0], "race": key[1], "venue": card["venue"],
                          "field": len(ids), "horses": runners, "picks": list(card["picks"])})
    if seen != set(rosters):
        raise ValueError("additional roster")
    chosen, excluded = triple.select_days(projected, calendar=calendar)
    raw = json.dumps(chosen, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return projected, chosen, excluded, hashlib.sha256(raw).hexdigest()


def verify_nonfinish(card, horse, roster, raw, supplement):
    key = card["date"], card["race"]
    if horse != card["picks"][0] or horse not in roster:
        raise ValueError("wrong selected horse")
    path = raw / f"{key[0]}_{key[1]}.html.gz"
    if not path.is_file():
        path = supplement / path.name
    if path.is_symlink() or not 0 < path.stat().st_size <= 8_000_000:
        raise ValueError("invalid page")
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        html = stream.read(8_000_001)
    if len(html) > 8_000_000:
        raise ValueError("oversize page")
    template = {n: {"HKJC馬匹ID": identity, "烙號": identity.split("_")[-1]}
                for n, identity in roster.items()}
    tables, errors = dead_heat_place.unplaced_tables(html, card, template)
    row = {"horse": horse}
    values = {}
    for market in coverage.MARKETS:
        if market in errors or market not in tables:
            continue
        winners = tables[market]
        # Only after fully verifying both the roster and that market's paid set.
        row[market] = {"hit": horse in winners, "result_verified": True, "payout_verified": True}
        values[market] = winners.get(horse, 0.0)
    return row, values, errors


def summarize(chosen, reference, evidence, returns):
    cohorts = {"old": [], "extra": [], "combined": []}
    seasons = defaultdict(list)
    for day, rows in sorted(chosen.items()):
        if not rows:
            continue
        add = "old" if reference[day] else "extra"
        keys = [(day, race) for _, race, _ in rows]
        if len(set(keys)) != 3 or len(rows) != 3:
            raise ValueError("invalid triple")
        bets = {}
        for market in coverage.MARKETS:
            values = []
            for key, (_, _, horse) in zip(keys, rows):
                hit, priced, _, _ = coverage._leg(evidence, key, horse, market)
                if priced != (market in returns.get(key, {})):
                    raise ValueError("price evidence mismatch")
                if priced:
                    value = returns[key][market]
                    if hit != (value > 0):
                        raise ValueError("win status mismatch")
                    values.append(value)
            if len(values) == 3:
                bets[market] = triple.basket(values)
        if len(bets) == len(coverage.MARKETS):
            cohorts[add].append(bets)
            cohorts["combined"].append(bets)
            seasons[triple.season(day)].append(bets)
    def aggregate(events):
        return {market: triple.stats([event[market] for event in events]) for market in coverage.MARKETS}
    return {key: aggregate(events) for key, events in cohorts.items()}, {
        season: aggregate(events) for season, events in seasons.items()}


def verified_panel(root, raw, supplement):
    _, pack, cards, reference, _, rosters = replay.read(root)
    calendar = replay.dataset.fixture_inventory(root / 'work/data/pit_rows_dev.csv.gz')
    projected, chosen, excluded, digest = project(cards, rosters, calendar)
    if any(rows and chosen[day] != rows for day, rows in reference.items()):
        raise ValueError("prior selections changed")
    if sum(bool(rows) for rows in reference.values()) != 290:
        raise ValueError("baseline scope changed")
    index = {(row["date"], row["race"]): row for row in cards}
    withheld = {key for key, card in index.items() if any(h["pos"] is None for h in card["horses"])}
    safe = {day: [item for item in (rows or []) if (day, item[1]) not in withheld]
            for day, rows in chosen.items()}
    evidence, returns, counts, tie_audit = coverage_replay.verified_results(
        cards, safe, pack, rosters, raw, supplement)
    for day, rows in chosen.items():
        for _, number, horse in rows or ():
            key = day, number
            if key not in withheld:
                continue
            if key in evidence:
                raise ValueError("overlapping checks")
            counts["selected"] += 1
            counts["selected_nonfinish_race"] += 1
            if any(h["n"] == horse and h["pos"] is None for h in index[key]["horses"]):
                counts["selected_nonfinish_horse"] += 1
            try:
                record, values, errors = verify_nonfinish(index[key], horse, rosters[key], raw, supplement)
            except (ValueError, EOFError, OSError, TypeError, UnicodeError, KeyError) as exc:
                reason = "unknown_starters" if str(exc) == "ambiguous_starters" else "invalid_source"
                counts[reason] += 1
                continue
            counts["verified_nonfinish_race"] += 1
            counts.update("unavailable_" + market for market in errors)
            evidence[key], returns[key] = record, values
    if counts["selected"] != 3 * sum(bool(rows) for rows in chosen.values()):
        raise ValueError("selected leg count mismatch")
    report = coverage.evaluate(projected, chosen, evidence, calendar=calendar)
    cohorts, seasons = summarize(chosen, reference, evidence, returns)
    if report["overall"]["jointly_priced"] != cohorts["combined"]["WIN"]["singles"]["days"]:
        raise ValueError("complete market scope mismatch")
    report.update(returns=cohorts, returns_by_season=seasons, checked_legs=dict(counts),
                  selection_digest=digest, calendar_days=len(chosen),
                  schedule_exclusions=dict(excluded), tie_checks=tie_audit)
    return report, chosen, evidence, returns


def run(root, raw, supplement):
    return verified_panel(root, raw, supplement)[0]


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("roster_sensitivity.py DEV_ROOT PUBLIC_RESULTS SUPPLEMENT")
    print(json.dumps(run(*map(Path, sys.argv[1:])), sort_keys=True, allow_nan=False))
