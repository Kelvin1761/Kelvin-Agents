"""Dev-only equal-stake Trifecta replay; anonymous paired day sums, never activation."""
from collections import Counter, defaultdict
from itertools import permutations
import json
import math
from pathlib import Path
import sys

import preview_replay as replay

CONTRASTS = (('swap_two', 'top_three_box'), ('swap_two', 'first_one'))
METHODS = ('swap_two', 'top_three_box', 'first_one')


def cards(picks):
    if (not isinstance(picks, (list, tuple)) or len(picks) != 5 or len(set(picks)) != 5
            or any(type(n) is not int or n < 1 for n in picks)):
        raise ValueError('invalid five-rank card')
    one = picks[0]
    all_orders = list(permutations(picks, 3))
    result = {'first_one': [t for t in all_orders if t[0] == one],
              'swap_two': sorted(replay.ticket_preview.swap_two_orders(picks), key=all_orders.index),
              'top_three_box': list(permutations(picks[:3], 3))}
    if [len(result[m]) for m in METHODS] != [6, 6, 12]:
        raise ValueError('invalid ticket counts')
    return result


def summary(events):
    out = {}
    for method in METHODS:
        returns = [event[method] for event in events]
        wealth = peak = drawdown = 0.0
        losing = worst = 0
        for value in returns:
            wealth += value - 1
            peak = max(peak, wealth)
            drawdown = max(drawdown, peak - wealth)
            losing = losing + 1 if value == 0 else 0
            worst = max(worst, losing)
        out[method] = {'n': len(returns), 'hits': sum(v > 0 for v in returns),
                       'stake': len(returns), 'return': math.fsum(returns),
                       'profit': math.fsum(returns) - len(returns),
                       'largest_payout': max(returns, default=0),
                       'max_drawdown_units': drawdown, 'longest_zero_return_run': worst}
    return out


def evaluate(days, pack, raw, supplement, *, rosters=None):
    projected = {(day, number) for day, number in pack if day >= replay.TARGET_START}
    if sorted(set(days)) != days or any(day not in days for day, _ in pack):
        raise ValueError('incomplete projections')
    by_day = defaultdict(list)
    for day, number in sorted(projected):
        by_day[day].append(number)
    counts, orders = Counter(), Counter()
    opportunity_seasons = defaultdict(Counter)
    events = defaultdict(list)
    matrix = []
    for day in days:
        if day < replay.TARGET_START:
            continue
        daily = []
        for number in by_day[day]:
            key = day, number
            race = pack[key][1]
            ticket_sets = cards(race['picks'])
            counts['forecast'] += 1
            rank = {n: i + 1 for i, n in enumerate(race['picks'])}
            finish = race['finish']
            if len(finish) != 3 or len(set(finish)) != 3:
                raise ValueError('invalid finish')
            counts['all_known_finishers'] += 1
            counts['all_top_five_podium'] += int(all(n in rank for n in finish))
            counts['all_top_three_podium'] += int(set(finish) == set(race['picks'][:3]))
            opportunity_seasons[replay.season(day)]['known_finishers'] += 1
            opportunity_seasons[replay.season(day)]['top_three_podium'] += int(set(finish) == set(race['picks'][:3]))
            counts['all_rank_one_first'] += int(finish[0] == race['picks'][0])
            counts['all_rank_one_two_first_two_any_order'] += int(set(finish[:2]) == set(race['picks'][:2]))
            orders['-'.join(str(rank[n]) if n in rank else 'other' for n in finish)] += 1
            if rosters is None:
                tables = replay.base.payout_tables(race, raw, supplement, counts)
            else:
                tables = replay.base.payout_tables(race, raw, supplement, counts, roster=rosters[key])
            if 'TCE' not in tables:
                counts['unpriced_or_unmatched_TCE'] += 1
                continue
            event = {m: replay.returns(tables['TCE'], ticket_sets[m]) for m in METHODS}
            daily.append(event)
            events[replay.season(day)].append(event)
            events['all'].append(event)
        row = []
        for alternative, control in CONTRASTS:
            row.extend((len(daily), math.fsum(e[alternative] for e in daily),
                        math.fsum(e[control] for e in daily)))
        matrix.append(row)
    if counts['forecast'] != len(projected) or len(events['all']) + counts['unpriced_or_unmatched_TCE'] != len(projected):
        raise ValueError('incomplete payout accounting')
    return {'counts': dict(counts), 'finish_rank_order': dict(orders),
            'opportunity_seasons': {s: dict(c) for s, c in opportunity_seasons.items()},
            'summary': {season: summary(rows) for season, rows in events.items()}, 'matrix': matrix}


def run(source, raw, supplement):
    days, pack, rejected = replay.load_pinned(source)
    result = evaluate(days, pack, raw, supplement)
    if len(result['matrix']) != 264:
        raise ValueError('unexpected development day denominator')
    result.update(eligible=len(pack), warmup=sum(day < replay.TARGET_START for day, _ in pack), rejected=dict(rejected), eligible_for_promotion=False, contrast_order=CONTRASTS)
    return result


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('usage: python trifecta_bankers.py DEV_SCORES RAW_RESULTS_DIR SUPPLEMENT_DIR')
    print(json.dumps(run(*map(Path, sys.argv[1:])), allow_nan=False, sort_keys=True))
