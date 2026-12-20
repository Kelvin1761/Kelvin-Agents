"""Pinned dev replay of selected-race all-ups; mechanical nominal returns only."""
from collections import Counter, defaultdict
import gzip
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
import re
import sys

import importlib.util

_spec = importlib.util.spec_from_file_location("hk_paired_aggregate", Path(__file__).with_name("aggregate.py"))
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / ".agents/skills/hkjc_racing/hkjc_daily_auto"))
from hkjc_benter_place import places as paid_places  # noqa: E402

CONTRASTS = (('triple', 'singles'), ('triple', 'doubles'))
MARKETS = ('WIN', 'PLA', 'MIX')
STRATEGIES = ('singles', 'doubles', 'triple', 'seven')


def select_days(cards, *, calendar=None):
    """Only card rank inputs enter selection; result fields are never inspected."""
    groups = defaultdict(list)
    for card in cards:
        groups[card['date']].append(card)
    if calendar is not None and set(groups) != set(calendar):
        raise ValueError('development dates disagree')
    chosen, excluded = {}, Counter()
    for day, rows in sorted(groups.items()):
        try:
            numbers = [row['race'] for row in rows]
            venues = {('沙田' if row['venue'] in ('沙田', '沙田AWT') else row['venue']) for row in rows}
            if (len(rows) < 3 or any(type(n) is not int for n in numbers)
                    or set(numbers) != set(range(1, len(rows) + 1)) or len(set(numbers)) != len(rows)
                    or len(venues) != 1 or not next(iter(venues))):
                raise ValueError('invalid schedule')
            if calendar is not None and set(numbers) != set(calendar[day]):
                raise ValueError('inconsistent fixture coverage')
            ranks = []
            for row in rows:
                # declared_gap validates unique runner identifiers, field and ranks.
                ranks.append((-base.declared_gap(row), row['race'], row['picks'][0]))
            chosen[day] = sorted(ranks)[:3]
        except (KeyError, ValueError, TypeError, OverflowError):
            chosen[day] = None
            excluded['invalid_card_or_schedule'] += 1
    return chosen, excluded


def receipt_place_count(receipt):
    """Paid count from a separately verified historical source, never a forecast input."""
    places = receipt.get("verified_paid_count", paid_places(receipt['declared']))
    if type(places) is not int or places not in (2, 3):
        raise ValueError("historical place count mismatch")
    return places


def _verified_place_count(race, active, html, roster, found, receipts):
    """Historical payout only. Caller supplies a separately checked official receipt."""
    default = paid_places(active)
    if receipts is None or roster is None:
        return default
    receipt = receipts.get((race['date'], race['race'], race['venue']))
    if receipt is None:
        return default
    if (hashlib.sha256(html.encode('utf8')).hexdigest() != receipt['page_digest']
            or set(roster) != set(race['positions'])
            or receipt['starters'] != active
            or found != receipt['paid']
            or set(receipt['withdrawn']) & set(roster)
            or len(receipt['withdrawn']) != len(set(receipt['withdrawn']))
            or receipt['declared'] != active + len(receipt['withdrawn'])):
        raise ValueError('historical place receipt mismatch')
    # Exact historical settlement only. Withdrawal timing can change how many
    # are paid, even with the same number of declared and actual starters.
    places = receipt_place_count(receipt)
    if len(found) != places:
        raise ValueError("historical place count mismatch")
    return places


def dividend_tables(race, raw, supplement, *, withdrawal_audit=None, roster=None, receipts=None):
    name = f"{race['date']}_{race['race']}.html.gz"
    path = Path(raw) / name
    if not path.is_file():
        path = Path(supplement) / name
    if path.is_symlink() or path.stat().st_size > 8_000_000:
        raise ValueError('invalid result source')
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        html = f.read(8_000_001)
    if len(html) > 8_000_000:
        raise ValueError('oversize')
    # Count withdrawals on this page only. Never infer a withdrawal from another race.
    per_page = Counter()
    pools = (base.historic.html_result(html, race) if withdrawal_audit is None else
             base.historic.html_result(html, race, withdrawal_audit=per_page, roster=roster))
    if withdrawal_audit is not None:
        for key, count in per_page.items():
            withdrawal_audit[key] += count
    out = {}
    try:
        win = base.historic.payouts(pools, 'WIN', race['finish'])
        out['WIN'] = {t[0]: value / 10 for t, value in win.items()}
    except (ValueError, KeyError, TypeError):
        if withdrawal_audit is not None:
            withdrawal_audit['excluded_invalid_WIN_pool'] += 1
    try:
        # Shared place primitive; frozen positions must cover the same actual
        # starters as the official performance table (html_result checks it).
        active = len(race['positions'])
        if active < 4:
            raise ValueError('unsupported field')
        found = {}
        entries = pools['PLA']
        if not isinstance(entries, list) or not entries:
            raise ValueError('missing PLA')
        for entry in entries:
            value = entry['dividend_hkd_per_10']
            number = entry['combination']
            if (not isinstance(number, str) or not re.fullmatch(r'\s*\d+\s*', number)
                    or type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
                raise ValueError('invalid PLA')
            n = int(number)
            if n in found:
                raise ValueError('duplicate PLA')
            found[n] = value / 10
        if active == 6 and per_page['verified_withdrawal_races'] and (
                roster is None or not receipts
                or not receipts.get((race['date'], race['race'], race['venue']))):
            withdrawal_audit["six_withdrawal_without_receipt"] += 1
            raise ValueError("declared field not verified")
        places = _verified_place_count(race, active, html, roster, found, receipts)
        expected = {n for n, p in race['positions'].items() if p <= places}
        if len(expected) != places or set(found) != expected:
            if withdrawal_audit is not None and active == 6 and len(found) == 3:
                withdrawal_audit['six_starters_three_place_dividends'] += 1
            raise ValueError('PLA result mismatch')
        if withdrawal_audit is not None and places != paid_places(active):
            withdrawal_audit['verified_declared_places'] += 1
        out['PLA'] = found
    except (ValueError, KeyError, TypeError):
        if withdrawal_audit is not None:
            withdrawal_audit['excluded_invalid_PLA_pool'] += 1
    return out


def basket(values):
    if len(values) != 3 or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values):
        raise ValueError('invalid three-leg returns')
    doubles = [a * b for a, b in combinations(values, 2)]
    triple = math.prod(values)
    return {'singles': math.fsum(values) / 3, 'doubles': math.fsum(doubles) / 3,
            'triple': triple, 'seven': math.fsum([*values, *doubles, triple]) / 7}


def mixed_orders(win, place):
    """Values follow pre-frozen gap order. Products ignore rolling breakage."""
    if len(win) != 3 or len(place) != 3:
        raise ValueError('three legs required')
    def assign(take_win):
        return basket([win[i] if i in take_win else place[i] for i in range(3)])
    one = [assign({i}) for i in range(3)]
    return {'gap_win_rest_place':one[0],
            'gaps_win_rest_place':assign({0, 1}),
            'one_win_equal':{m:math.fsum(o[m] for o in one)/3 for m in STRATEGIES},
            'split_every_leg':basket([(w+p)/2 for w,p in zip(win,place)])}


def season(day):
    return str(int(day[:4]) if int(day[5:7]) >= 9 else int(day[:4]) - 1)


def stats(events):
    out = {}
    for method in STRATEGIES:
        values = [x[method] for x in events]
        capital = peak = drawdown = 0.0
        for value in values:
            capital += value - 1
            peak = max(peak, capital)
            drawdown = max(drawdown, peak - capital)
        n, total = len(values), math.fsum(values)
        biggest = max(values, default=0)
        out[method] = {'days': n, 'stake': n, 'return': total, 'mean_return': total / n if n else None,
                       'nonzero_days': sum(v > 0 for v in values),
                       'profitable_days': sum(v > 1 for v in values),
                       'biggest_return': biggest, 'max_drawdown_units': drawdown,
                       'roi_excluding_biggest_day': ((total - biggest) / (n - 1) - 1) if n > 1 else None}
    return out


def evaluate(cards, chosen, frozen, raw, supplement, excluded=None, *, withdrawal_audit=None, rosters=None, receipts=None, verified_ties=None, mixed=False):
    if rosters is not None and withdrawal_audit is None:
        raise ValueError('identity verification needs audit')
    index = {(r['date'], r['race']): r for r in frozen}
    ties = verified_ties or {}
    if set(ties) & set(index):
        raise ValueError('duplicate race resolution')
    pick = {key: r['picks'][0] for key, r in index.items()}
    pick.update({key: record[0] for key, record in ties.items()})
    if len(index) != len(frozen):
        raise ValueError('duplicate frozen race')
    inventory = defaultdict(list)
    for card in cards:
        inventory[card['date']].append(card['race'])
    all_days = sorted(inventory)
    if set(chosen) != set(all_days):
        raise ValueError('selection day mismatch')
    counts = Counter(excluded or {})
    groups = defaultdict(lambda: defaultdict(list))
    matrix = []
    for day in all_days:
        outcomes = {}
        selected = chosen[day]
        if selected is not None:
            # Never price a malformed ticket, even if each individual horse
            # agrees with the immutable selection for its own race.
            field = inventory[day]
            if (not isinstance(selected, (list, tuple)) or len(selected) != 3
                    or any(type(n) is not int for n in field)
                    or sorted(field) != list(range(1, len(field) + 1))
                    or any(not isinstance(leg, (list, tuple)) or len(leg) != 3
                           or type(leg[1]) is not int or leg[1] not in field
                           or type(leg[2]) is not int or leg[2] < 1 for leg in selected)
                    or len({leg[1] for leg in selected}) != 3):
                raise ValueError('three distinct scheduled races required')
            races = [((day, number), horse) for _, number, horse in selected]
            if any(pick.get(key) != horse for key, horse in races):
                counts['selected_not_eligible'] += 1
            else:
                returns = {m: [] for m in ('WIN', 'PLA')}
                for key, horse in races:
                    try:
                        if key in ties:
                            result = ties[key][1]
                            counts['verified_dead_heat_races'] += 1
                        else:
                            race = index[key]
                            result = (dividend_tables(race, raw, supplement) if withdrawal_audit is None else
                                      dividend_tables(race, raw, supplement, withdrawal_audit=withdrawal_audit,
                                                      roster=None if rosters is None else rosters[key],
                                                      receipts=receipts))
                    except (OSError, EOFError, UnicodeError, ValueError, KeyError, TypeError) as exc:
                        if withdrawal_audit is not None:
                            withdrawal_audit["excluded_" + str(exc)] += 1
                        result = {}
                    for market in ('WIN', 'PLA'):
                        returns[market].append(result[market].get(horse, 0) if market in result else None)
                for market, values in returns.items():
                    if any(v is None for v in values):
                        counts['incomplete_' + market] += 1
                    else:
                        outcomes[market] = basket(values)
                if 'WIN' in outcomes and 'PLA' in outcomes:
                    outcomes['MIX'] = {m: (outcomes['WIN'][m] + outcomes['PLA'][m]) / 2 for m in STRATEGIES}
                    if mixed:
                        for name, outcome in mixed_orders(returns['WIN'], returns['PLA']).items():
                            groups['all'][name].append(outcome)
                            groups[season(day)][name].append(outcome)
        row = []
        for market in MARKETS:
            outcome = outcomes.get(market)
            if outcome:
                groups['all'][market].append(outcome)
                groups[season(day)][market].append(outcome)
            for alternative, control in CONTRASTS:
                row.extend((int(outcome is not None), outcome[alternative] if outcome else 0,
                            outcome[control] if outcome else 0))
        matrix.append(row)
    return {'days': len(all_days), 'counts': dict(counts),
            'complete_days': {m: len(groups['all'][m]) for m in MARKETS},
            'summary': {s: {m: stats(rows) for m, rows in markets.items()} for s, markets in groups.items()},
            'matrix': matrix, 'eligible_for_promotion': False,
            'note': 'Nominal mechanical replay, equal total stake per basket, ignores breakage, limits, timing and execution; field and selection use reconstructed starters only, no authenticated pre-race calendar.'}


def run(source, raw, supplement, *, verify_withdrawals=False):
    source = Path(source)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 64 * 1024**2:
        raise ValueError('development source')
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != base.historic.SHA:
        raise ValueError('development hash mismatch')
    cards = [json.loads(line) for line in data.splitlines()]
    # Cross-check the development calendar using only dates and race numbers.
    inventory = Path(__file__).resolve().parent.parent / "hkjc_conditions" / "dataset.py"
    spec = importlib.util.spec_from_file_location("wc_hk_dev_inputs", inventory)
    dataset = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dataset)
    expected = dataset.fixture_inventory(source.parent.parent / 'work/data/pit_rows_dev.csv.gz')
    chosen, excluded = select_days(cards, calendar=expected)
    frozen, rejected = base.historic.freeze(source)
    if len(cards) != 3323 or len(chosen) != 352 or len(frozen) != 3156 or sum(rejected.values()) != 167:
        raise ValueError('development denominator mismatch')
    audit = Counter() if verify_withdrawals else None
    result = evaluate(cards, chosen, frozen, raw, supplement, excluded, withdrawal_audit=audit)
    if audit is not None:
        result["withdrawal_audit"] = dict(audit)
    result['rejected_races'] = dict(rejected)
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('raw', type=Path)
    parser.add_argument('supplement', type=Path)
    parser.add_argument('--verify-withdrawals', action='store_true')
    args = parser.parse_args()
    print(json.dumps(run(args.source, args.raw, args.supplement, verify_withdrawals=args.verify_withdrawals), allow_nan=False, sort_keys=True))
