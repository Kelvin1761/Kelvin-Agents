"""Count non-numeric positions on excluded development cards. No pricing or model changes."""
from collections import Counter
import gzip
import json
from pathlib import Path
import sys

import dataset
import dead_heat_audit as audit
import roster_replay


def run(root, raw, supplement):
    root, raw, supplement = map(Path, (root, raw, supplement))
    src = dataset.pinned(root / 'results/base.jsonl')
    cards = [json.loads(r) for r in src.read_bytes().splitlines()]
    bundle = dataset.pinned(root / 'dev_bundle.tar.gz')
    calendar = dataset.fixture_inventory(root / 'work/data/pit_rows_dev.csv.gz')
    chosen, _ = roster_replay.three_leg.select_days(cards, calendar=calendar)
    affected = {}
    for race in cards:
        key = race["date"], race["race"]
        if chosen[key[0]] is None and len(race['horses']) != race['field']:
            if key in affected:
                raise ValueError("duplicate card")
            affected[key] = race
    totals, gaps, counts = Counter(), Counter(), Counter()
    totals.update(races=len(affected), days=len({k[0] for k in affected}),
                  nulls=sum(h['pos'] is None for r in affected.values() for h in r["horses"]))
    for key, header, card in dataset.cards_from_bundle(bundle, cards):
        if key not in affected:
            continue
        race = affected[key]
        path = raw / f"{key[0]}_{key[1]}.html.gz"
        if not path.is_file():
            path = supplement / path.name
        try:
            if header.get('地點') != race['venue'].replace('AWT', ''):
                raise ValueError('wrong_card')
            if path.is_symlink() or not 0 < path.stat().st_size <= 8_000_000:
                raise ValueError('wrong_file')
            with gzip.open(path, 'rt', encoding='utf8') as fh:
                html = fh.read(8_000_001)
            if len(html) > 8_000_000:
                raise ValueError('oversize')
            info = audit.inspect(html, race, card, audit_unplaced=True)
        except (OSError, EOFError, UnicodeError, TypeError, KeyError, ValueError) as exc:
            reason = str(exc) if type(exc) is ValueError and str(exc).replace("_","").isalpha() else type(exc).__name__
            gaps[reason] += 1
            continue
        counts.update(info["unplaced"].values())
        totals["verified_races"] += 1
        totals["verified_nulls"] += len(info["unplaced"])
        totals["uncertain_races"] += info["uncertain"]
        totals["additional_withdrawal_rows"] += info["extra"]
        totals["tie_races"] += info["ties"]
    assert totals["verified_races"] + sum(gaps.values()) == totals["races"]
    return {"totals": dict(totals), "codes": dict(counts), "gaps": dict(gaps)}


if __name__ == '__main__':
    print(json.dumps(run(*sys.argv[1:]), sort_keys=True))
