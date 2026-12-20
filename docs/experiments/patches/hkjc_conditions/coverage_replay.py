"""EXP-20261220-187. Local development only; emit coverage counts, never tickets."""
from collections import Counter
import json
from pathlib import Path
import sys

import roster_replay as replay
import selection_coverage as coverage


def verified_results(cards, chosen, pack, rosters, raw, supplement):
    """Identity-checked regular and tie evidence. No changes to the selection."""
    ties, tie_audit = replay.confirmed_ties(cards, pack, chosen, rosters, raw, supplement)
    lookup = {(card['date'], card['race']): card for card in cards}
    if len(lookup) != len(cards) or set(pack) & set(ties):
        raise ValueError("ambiguous fixture")
    counts, checks, evidence, returns = Counter(), Counter(), {}, {}
    for day, selections in chosen.items():
        for _, number, horse in selections or []:
            key = day, number
            counts["selected"] += 1
            if key in ties:
                top, values = ties[key]
                card = lookup[key]
                race = {**card, "positions": {r["n"]: r["pos"] for r in card["horses"]}}
                counts["verified_tie"] += 1
                places = replay.three_leg.paid_places(len(race["positions"])) if "PLA" in values else None
            elif key in pack:
                _, race = pack[key]
                top = race["picks"][0]
                try:
                    values = replay.three_leg.dividend_tables(
                        race, raw, supplement, withdrawal_audit=checks, roster=rosters[key],
                        receipts=replay.RECEIPTS)
                except (EOFError, OSError, UnicodeError, ValueError, TypeError, KeyError) as exc:
                    counts["unverified_" + type(exc).__name__] += 1
                    continue
                active = len(race["positions"])
                # The validated full pool is evidence of actual paid places.
                # With no pool, only >=7 verified starters fixes the three-place
                # rule without depending on an unverified original declaration.
                places = len(values["PLA"]) if "PLA" in values else 3 if active >= 7 else None
                counts["verified_regular"] += 1
            else:
                counts["outside_verified_finish"] += 1
                continue
            if type(top) is not int or horse != top:
                raise ValueError("selected horse changed")
            checked, row = coverage.from_verified_race(
                race, horse, values, results_verified=True, place_count=places)
            if checked != key or key in evidence:
                raise ValueError("mismatched result identity")
            evidence[key] = row
            returns[key] = {market: table.get(horse, 0.0) for market, table in values.items()}
    return evidence, returns, counts, tie_audit


def run(root, raw, supplement):
    _, pack, cards, chosen, excluded, rosters = replay.read(root)
    evidence, _, counts, tie_audit = verified_results(cards, chosen, pack, rosters, raw, supplement)
    calendar = replay.dataset.fixture_inventory(root / 'work/data/pit_rows_dev.csv.gz')
    result = coverage.evaluate(cards, chosen, evidence, calendar=calendar)
    result.update(checked_legs=dict(counts), calendar_days=len(chosen),
                  schedule_exclusions=dict(excluded), tie_checks=tie_audit)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("coverage_replay.py DEV_ROOT PUBLIC_RESULTS SUPPLEMENT")
    print(json.dumps(run(*map(Path, sys.argv[1:])), sort_keys=True, allow_nan=False))
