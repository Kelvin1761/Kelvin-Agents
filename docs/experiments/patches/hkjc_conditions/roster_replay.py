"""Cross-check every numbered starter against the entire frozen development roster."""
from collections import Counter
import json
from pathlib import Path
import sys

import dataset

sys.path.insert(0, str(dataset.PAIR))
import three_leg
import trifecta_bankers


# HKJC original meeting report and withdrawal checked separately. The entire
# archived HTML (including the WV row) must match, not just the payout count.
RECEIPTS = {('2023-09-20', 1, '跑馬地'): {
    'url': 'https://racing.hkjc.com/zh-hk/local/information/archive/localresults?RaceNo=1&Racecourse=HV&racedate=2023%2F09%2F20',
    'page_digest': '07a913158d66a2579ddd01b02b7ec8aa1cef83ee476a64e5859054b870484a38',
    'declared': 7, 'starters': 6, 'withdrawn': [6], 'paid': {3: 1.25, 4: 1.55, 2: 1.35},
    'verified_paid_count': 3
}, ('2023-09-20', 3, '跑馬地'): {
    # H073 was withdrawn the previous day. Official PLA paid exactly two.
    'url': 'https://racing.hkjc.com/zh-hk/local/information/localresults?RaceNo=3&Racecourse=HV&racedate=2023%2F09%2F20',
    'page_digest': '28109f52acd4139619790ca5bcb3f8e305d70ee3aa31e298fefc76ffbe85107d',
    'declared': 7, 'starters': 6, 'withdrawn': [4], 'paid': {5: 1.9, 3: 3.4},
    'verified_paid_count': 2
}}


def read(root):
    source = dataset.pinned(root / 'results/base.jsonl')
    cards = [json.loads(r) for r in source.read_bytes().splitlines()]
    bundle = dataset.pinned(root / 'dev_bundle.tar.gz')
    expected = dataset.fixture_inventory(root / 'work/data/pit_rows_dev.csv.gz')
    chosen, excluded = three_leg.select_days(cards, calendar=expected)
    rosters = {}
    for key, header, card in dataset.cards_from_bundle(bundle, cards):
        roster = {n: item['HKJC馬匹ID'] for n, item in card.items()}
        if any(roster[n].split('_')[-1] != item['烙號'] for n, item in card.items()):
            raise ValueError('identity mismatch')
        rosters[key] = roster
    days, pack, _ = dataset.replay.load_pinned(source)
    if any(set(rosters[key]) != set(scores) for key, (scores, _) in pack.items()):
        raise ValueError('mismatched starter card')
    return days, pack, cards, chosen, excluded, rosters


def confirmed_ties(cards, pack, chosen, rosters, raw, supplement):
    import gzip
    import dead_heat_place
    selected = {(d, no) for d, rows in chosen.items() for _, no, _ in (rows or [])}
    result, counts = {}, Counter()
    for race in cards:
        key = race['date'], race['race']
        if key in pack or key not in selected:
            continue
        positions = [h['pos'] for h in race['horses'] if type(h.get('pos')) is int and h['pos'] > 0]
        if len(positions) == len(set(positions)):
            continue
        counts['selected_tie_candidates'] += 1
        template = {n:{'HKJC馬匹ID':identity, '烙號':identity.split('_')[-1]}
                    for n,identity in rosters[key].items()}
        path = raw / f'{key[0]}_{key[1]}.html.gz'
        if not path.is_file():
            path = supplement / path.name
        try:
            if path.is_symlink() or path.stat().st_size > 8_000_000:
                raise ValueError('invalid page')
            with gzip.open(path, 'rt', encoding='utf8') as f:
                html = f.read(8_000_001)
            if len(html)>8_000_000:
                raise ValueError('oversize')
            values, errors = dead_heat_place.tables(html, race, template)
        except (ValueError, OSError, EOFError, UnicodeError, TypeError, KeyError):
            counts['unverified'] += 1
            continue
        result[key] = (race['picks'][0], values)
        counts['verified'] += 1
        for market in errors:
            counts['missing_' + market] += 1
    return result, counts


def run(root, raw, supplement, mode):
    days, pack, cards, chosen, excluded, rosters = read(root)
    if mode in ('three', 'verified-place', 'ties'):
        ties, counts = confirmed_ties(cards, pack, chosen, rosters, raw, supplement) if mode == 'ties' else ({}, {})
        audit = Counter()
        result = three_leg.evaluate(cards, chosen, [r for _, r in pack.values()],
                                    raw, supplement, excluded, withdrawal_audit=audit, rosters=rosters,
                                    receipts=RECEIPTS if mode != 'three' else None,
                                    verified_ties=ties, mixed=mode == 'ties')
        if counts:
            result['ties'] = dict(counts)
        result['withdrawal_audit'] = dict(audit)
    elif mode == 'trifecta':
        result = trifecta_bankers.evaluate(days, pack, raw, supplement, rosters=rosters)
    else:
        raise ValueError('unknown comparison')
    result['eligible_for_promotion'] = False
    result['identity'] = 'all-numbered-starters-v1'
    return result


if __name__ == '__main__':
    if len(sys.argv) != 5:
        raise SystemExit('roster_replay.py DEV_ROOT RAW SUPPLEMENT three|trifecta|verified-place|ties')
    print(json.dumps(run(*map(Path, sys.argv[1:4]), sys.argv[4]), allow_nan=False, sort_keys=True))
