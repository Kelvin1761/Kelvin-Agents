"""EXP-140. Descriptive payouts are isolated from the probability study."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

import class_probability as model
import dataset
import roster_replay as official
from compare_conditions import periods


def group(event, runner):
    if event['date'] < dataset.replay.TARGET_START:
        return
    if runner['rank'] == 1 and event['track'] == 'Turf' and event['venue'] == '沙田' and event['distance'] in (1000, 1200):
        yield 'top1_' + str(event['distance'])
    if model._drop(event, runner):
        yield 'drop'
        if model._two_drops(runner):
            yield 'drop_two'
    elif (event['grade'] and runner.get('prev') and event['grade'] == runner['prev'].get('grade')
          and model._two_drops(runner)):
        yield 'same_two'


def probability(days, pack, events):
    if len(events) != 3156 or dataset.monthly_probabilities(events, pack) != 33:
        raise ValueError('incomplete development events')
    report = model.analyse(events)
    daily = report.pop('daily')
    eligible = [d for d in days if d >= dataset.replay.TARGET_START]
    if len(eligible) != 264 or set(daily) - set(eligible):
        raise ValueError('invalid dates')
    matrix = [daily.get(d, [0]*6) for d in eligible]
    if sum(row[0] for row in matrix) != 1014 or any(r[0:2] != r[3:5] for r in matrix):
        raise ValueError('unpaired comparisons')
    return dict(report, matrix=matrix, eligible_for_promotion=False)


def payouts(pack, events, raw, supplement):
    audit = Counter()
    values = defaultdict(list)
    denom = Counter()
    for event in events:
        day = event['date']
        selections = [(r['n'], label) for r in event['runners'] for label in group(event, r)]
        if not selections:
            continue
        race = pack[day, event['race']][1]
        roster = {r['n']:r['identity'] for r in event['runners']}
        try:
            pools = official.three_leg.dividend_tables(
                race, raw, supplement, withdrawal_audit=audit, roster=roster, receipts=official.RECEIPTS)
        except (OSError, EOFError, UnicodeError, ValueError, KeyError, TypeError):
            audit['unmatched_page'] += 1
            pools = {}
        for n, label in selections:
            denom[label] += 1
            for market in ('WIN', 'PLA'):
                if market in pools:
                    for period in periods(day):
                        values[period, label, market].append(pools[market].get(n, 0))
    if denom != {'top1_1000':111, 'top1_1200':357, 'drop':1639, 'drop_two':1154, 'same_two':8571}:
        raise ValueError('incomplete membership')
    summary = defaultdict(lambda: defaultdict(dict))
    for (period, name, market), returns in sorted(values.items()):
        n = len(returns)
        total = math.fsum(returns)
        largest = max(returns)
        summary[period][name][market] = dict(runner_starts=n, stake=n, paid=total, hits=sum(v>0 for v in returns),
            roi=total/n - 1, largest=largest, without_largest=(total-largest)/(n-1)-1 if n>1 else None)
    return dict(coverage=denom, summary=summary, audit=audit, eligible_for_promotion=False)


if __name__ == '__main__':
    if len(sys.argv) not in (2, 4):
        raise SystemExit('class_replay.py DEV_ROOT [RAW SUPPLEMENT]')
    days, pack, events, counts = dataset.load_inputs(Path(sys.argv[1]))
    result = (probability(days, pack, events) if len(sys.argv) == 2
              else payouts(pack, events, Path(sys.argv[2]), Path(sys.argv[3])))
    print(json.dumps(result, allow_nan=False, sort_keys=True))
