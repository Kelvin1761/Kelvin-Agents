"""Frozen r3 protocol: 2022-03 onward and 2023 only, no later data."""
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import date
import numpy as np
from r2 import run
from run import ROOT, ODDS, data, ll

REPS = 4000

def choose(row, model, source):
    prices = row['prices'][source]
    if not prices:
        return None
    p = row[model]
    edges = [p * prices[0] - 1, (1-p) * prices[1] - 1]
    side = int(edges[1] > edges[0])
    return side if edges[side] > .02 and not math.isclose(edges[side], .02, rel_tol=0, abs_tol=1e-12) else None

def grouped_ci(values, groups, seed):
    if not values:
        return None
    grouped = defaultdict(list)
    for value, group in zip(values, groups):
        grouped[group].append(value)
    sums = np.array([sum(v) for v in grouped.values()])
    counts = np.array([len(v) for v in grouped.values()])
    rng = np.random.default_rng(seed)
    ix = rng.integers(0, len(sums), size=(REPS, len(sums)))
    denom = counts[ix].sum(axis=1)
    return {'estimate': float(sums.sum()/counts.sum()),
            'ci95': (np.quantile(sums[ix].sum(axis=1)/denom, [.025,.975]).tolist()
                     if len(sums)>1 else None),
            'groups': len(sums)}

def evaluate(rows):
    delta = [ll(r['residual'],1)-ll(r['market'],1) for r in rows]
    result = {'n':len(rows), 'logloss':{k:float(np.mean([ll(r[k],1) for r in rows])) for k in ('residual','market')},
              'delta_residual_minus_market':grouped_ci(delta,[r['date'] for r in rows],20261208), 'strategies':{}}
    for model in ('residual','market'):
        for selection in ('PS','B365','Max'):
            chosen = [(r,choose(r,model,selection)) for r in rows]
            chosen = [(r,side) for r,side in chosen if side is not None]
            # Cross-price settlement is a sensitivity analysis on Max-selected bets.
            for settlement in (('PS','B365','Max') if selection == 'Max' else (selection,)):
                vals=[]; weeks=[]; missing=0
                for r,side in chosen:
                    price = r['prices'][settlement]
                    if not price:
                        missing+=1; continue
                    vals.append(price[side]-1 if side==0 else -1.)
                    y,w,_=date.fromisoformat(r['date']).isocalendar()
                    weeks.append((y,w))
                result['strategies'][f'{model}_select_{selection}_settle_{settlement}']={
                    'selected':len(chosen), 'settled':len(vals), 'missing_price':missing,
                    'roi':grouped_ci(vals,weeks,20261208)}
    return result

def main():
    comments={}
    for year in (2022,2023):
        with (ODDS/f'atp_{year}.csv').open(newline='', encoding='utf-8-sig') as f:
            counts=Counter(row['Comment'] for row in csv.DictReader(f) if row['Best of']=='3')
        comments[str(year)]=dict(counts)
    matches,counts=data()
    all_rows=run(matches,include_2022=True)
    rows=[r for r in all_rows if r['date'] >= '2022-03-01']
    periods={year:[r for r in rows if r['date'].startswith(year)] for year in ('2022','2023')}
    periods.update({month:[r for r in rows if r['date'].startswith(month)] for month in sorted({r['date'][:7] for r in rows})})
    result={'protocol':'README Stage 1 r3', 'replicates':REPS, 'comment_counts_bo3':comments,
            'matching_counts':dict(counts), 'periods':{k:evaluate(v) for k,v in periods.items() if v}}
    (ROOT/'r3_results.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    (ROOT/'r3_predictions.jsonl').write_text(''.join(json.dumps(r,sort_keys=True)+'\n' for r in rows))
    print(json.dumps({k:v for k,v in result['periods'].items() if len(k)==4},indent=2))

if __name__=='__main__': main()
