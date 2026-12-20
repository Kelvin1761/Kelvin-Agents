"""EXP-141, retrospective influence diagnostics on development runners only."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

import class_replay as base

GROUPS = ('drop', 'drop_two')


def influence(rows):
    if not rows:
        raise ValueError('no observations')
    values = sorted([r[-1] for r in rows], reverse=True)
    if any(x is None or not math.isfinite(x) or x < 0 for x in values):
        raise ValueError('missing or invalid return')
    total, n = math.fsum(values), len(values)
    grouped = {}
    for col, name in enumerate(('date', 'horse', 'trainer')):
        sums = defaultdict(list)
        for r in rows:
            if not r[col]:
                raise ValueError('unknown cluster')
            sums[r[col]].append(r[-1])
        best = max(sums.values(), key=lambda seq: math.fsum(seq) - len(seq))
        grouped[name] = {'clusters':len(sums), 'max_starts':max(map(len,sums.values())),
                         'best_n':len(best), 'best_net':math.fsum(best)-len(best),
                         'without_best':(total-math.fsum(best))/(n-len(best))-1 if len(best)<n else None}
    by_day = defaultdict(list)
    for r in rows:
        by_day[r[0]].append(r[-1])
    wealth = peak = drawdown = losing = worst = 0
    for _, bets in sorted(by_day.items()):
        wealth += math.fsum(bets)-len(bets)
        peak = max(peak,wealth)
        drawdown = max(drawdown,peak-wealth)
        losing = losing+1 if not any(bets) else 0
        worst = max(worst, losing)
    return dict(n=n, hits=sum(v>0 for v in values), total=total, roi=total/n-1,
                winning_dates=sum(any(v) for v in by_day.values()), dates=len(by_day),
                day_end_drawdown=drawdown, longest_active_dates_without_win=worst,
                top5_share=math.fsum(values[:5])/total if total else None,
                without={str(c):math.fsum(values[c:])/(n-c)-1 for c in (1,2,3,5,10) if c<n},
                influences=grouped)


def run(root, raw, supplement):
    days, pack, events, _ = base.dataset.load_inputs(root)
    calendar = [day for day in days if day>=base.dataset.replay.TARGET_START]
    rows = defaultdict(list)
    grouped = defaultdict(list)
    audit = Counter()
    for event in events:
        selected = [(r, g) for r in event['runners'] for g in base.group(event, r) if g in GROUPS]
        if not selected:
            continue
        day, no = event['date'],event['race']
        roster = {r['n']:r['identity'] for r in event['runners']}
        pools = base.official.three_leg.dividend_tables(
            pack[day,no][1], raw, supplement, withdrawal_audit=audit, roster=roster,
            receipts=base.official.RECEIPTS)
        for r, g in selected:
            value = pools['WIN'].get(r['n'], 0.)
            rows[g].append((day,r['id'],r['trainer'],value))
            grouped[day,g].append(value)
    if [len(rows[g]) for g in GROUPS] != [1639,1154] or len(calendar) != 264:
        raise ValueError('unpaired data')
    # Weight every runner separately: n is runner starts, not number of races.
    matrix = []
    for day in calendar:
        row = []
        for g in GROUPS:
            bets = grouped[day,g]
            row.extend((len(bets), math.fsum(bets), len(bets)))
        matrix.append(row)
    return dict(matrix=matrix, summary={g:influence(rows[g]) for g in GROUPS}, eligible_for_promotion=False)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('drop_stress.py DEV_ROOT RAW SUPPLEMENT')
    print(json.dumps(run(*map(Path,sys.argv[1:])), allow_nan=False, sort_keys=True))
