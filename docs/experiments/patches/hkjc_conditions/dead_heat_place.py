"""Opt-in post-race payout validation for identity-verified dead heats only.

Returned prices are official HKD-per-10 divided by 10; dead-heat dividends
already contain the official settlement and are never divided a second time.
No selection or model return calculation happens here.
"""
from collections import Counter
import gzip
import json
import math
from pathlib import Path
import re
import dataset
import dead_heat_audit as audit


def tables(html, race, card):
    """Return (market -> {runner_no: units per unit}, market -> exclusion reason).

    Only official winning runners occur as keys; callers must not infer a loss
    from an absent market. Identity and entire roster are verified first.
    """
    details = audit.inspect(html, race, card, include_details=True)
    return _validated_tables(html, details)


def unplaced_tables(html, race, card):
    """Strict opt-in for verified non-numeric finishes; no guessed starters."""
    checked = audit.inspect(html, race, card, audit_unplaced=True)
    if (checked["uncertain"] or checked["withdrawn"] or checked["starters"] != len(card)
            or any(audit._career.classify_finish_status(None, code) != "started_no_finish"
                   for code in checked["unplaced"].values())):
        raise ValueError("ambiguous_starters")
    details = {"positions": {h["n"]: h["pos"] for h in race["horses"] if h["pos"] is not None},
               "uncertain_starters": False, "starters": checked["starters"],
               "withdrawn": checked["extra"]}
    return _validated_tables(html, details)


def _validated_tables(html, details):
    positions = details['positions']
    errors, result = {}, {}
    try:
        pools = audit.historic.parse_html(html)
    except (ValueError, KeyError, TypeError):
        return {}, {'WIN': 'invalid_dividend_table', 'PLA': 'invalid_dividend_table'}
    for market in ('WIN', 'PLA'):
        try:
            if market == 'WIN':
                cutoff = 1
            else:
                if details['uncertain_starters']:
                    raise ValueError('ambiguous_starters')
                if details['starters'] == 6 and details['withdrawn']:
                    raise ValueError('six_starters_with_withdrawal')
                if details['starters'] < 4:
                    raise ValueError('unsupported_field')
                from hkjc_benter_place import places
                cutoff = places(details['starters'])
            expected = {n for n, position in positions.items() if position <= cutoff}
            if len(expected) < cutoff:
                raise ValueError('missing_winners')
            entries = pools.get(market)
            if not isinstance(entries, list) or not entries:
                raise ValueError('missing_pool')
            found = {}
            for entry in entries:
                number = entry['combination']
                price = entry['dividend_hkd_per_10']
                if not isinstance(number, str) or not re.fullmatch(r'\s*[1-9][0-9]*\s*', number):
                    raise ValueError('invalid_combination')
                n = int(number)
                if n in found:
                    raise ValueError('duplicate_dividend')
                if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
                    raise ValueError('invalid_dividend')
                found[n] = float(price) / 10
            if set(found) != expected:
                raise ValueError('dividend_result_mismatch')
            result[market] = found
        except (ValueError, TypeError, KeyError) as exc:
            errors[market] = str(exc) if isinstance(exc, ValueError) else 'invalid_pool_entry'
    return result, errors


def coverage(root, raw, supplement):
    root, raw, supplement = map(Path, (root, raw, supplement))
    src = dataset.pinned(root / 'results/base.jsonl')
    cards = [json.loads(line) for line in src.read_bytes().splitlines()]
    bundle = dataset.pinned(root / 'dev_bundle.tar.gz')
    targets = {}
    for r in cards:
        positions = [h['pos'] for h in r['horses'] if type(h.get('pos')) is int and h['pos'] > 0]
        if len(positions) != len(set(positions)):
            targets[r['date'], r['race']] = r
    counts = Counter(total_duplicate_races=len(targets))
    for key, header, card in dataset.cards_from_bundle(bundle, cards):
        if key not in targets:
            continue
        race = targets[key]
        try:
            if header.get('地點') != race['venue'].replace('AWT', ''):
                raise ValueError('card_venue_mismatch')
            path = raw / f'{key[0]}_{key[1]}.html.gz'
            if not path.is_file():
                path = supplement / path.name
            if path.is_symlink() or path.stat().st_size > 8_000_000:
                raise ValueError('invalid_page')
            with gzip.open(path, 'rt', encoding='utf8') as fh:
                html = fh.read(8_000_001)
            if len(html) > 8_000_000:
                raise ValueError('oversize_page')
            values, errors = tables(html, race, card)
            counts['verified_races'] += 1
            for market in ('WIN', 'PLA'):
                counts[market + ('_complete' if market in values else '_unavailable')] += 1
                if market in errors:
                    counts[market + '_excluded_' + errors[market]] += 1
            if 'WIN' in values and 'PLA' in values:
                counts['both_complete'] += 1
        except (OSError, EOFError, UnicodeError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            counts['unverified_' + reason] += 1
    return dict(counts)


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('root'); p.add_argument('raw'); p.add_argument('supplement')
    args = p.parse_args()
    print(json.dumps(coverage(args.root, args.raw, args.supplement), sort_keys=True))
