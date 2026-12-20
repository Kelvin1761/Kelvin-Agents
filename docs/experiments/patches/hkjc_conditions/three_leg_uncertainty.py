"""EXP-176. Retrospective all-up calibration on the fixed common sample only."""
from datetime import date
from itertools import combinations
from pathlib import Path
import json
import math

import numpy as np

import confidence_days as plan
import confidence_check as audit

METRICS = ('leg', 'any_given_pair', 'all_three', 'no_hits')
SEED = 20261220176
DRAWS = 131072


def moments(values):
    if (len(values) != 3 or any(type(p) not in (int,float) or not 0 <= p <= 1 for p in values)):
        raise ValueError('expected three valid probabilities or indicators')
    return (math.fsum(values)/3, math.fsum(x*y for x,y in combinations(values,2))/3,
            math.prod(values), math.prod(1-p for p in values))


def series(dates, x):
    """Lag-one correlation without joining over excluded cards or season breaks."""
    if len(dates) != len(x) or dates != sorted(set(dates)):
        raise ValueError('date alignment')
    days = [date.fromisoformat(d) for d in dates]
    pairs = [(a,b) for d,e,a,b in zip(days,days[1:],x,x[1:])
             if (e-d).days <= 14 and math.isfinite(a) and math.isfinite(b)]
    r = None
    if len(pairs) > 2 and all(np.std(v)>0 for v in zip(*pairs)):
        r = float(np.corrcoef(np.asarray(pairs).T)[0,1])
    return {'pairs':len(pairs), 'lag_one':r}


def intervals(difference):
    if difference.shape != (352,8):
        raise ValueError('sample shape')
    present = np.isfinite(difference)
    if (not np.all(present == present[:,[0]]) or present[:,0].sum() != 209
            or not np.all(np.isnan(difference[~present]))
            or np.any(np.abs(difference[present]) > 1)):
        raise ValueError('unexpected missing day, missing item or invalid residual')
    matrix = np.column_stack([present[:,0], np.where(present, difference, 0.)])
    rng = np.random.default_rng(SEED)
    ci = {}
    for width in (1,8):
        values = sum(np.roll(matrix,-j,axis=0) for j in range(width))
        rows = []
        for _ in range(DRAWS // 512):
            starts = rng.integers(352, size=(512,352//width))
            freq = np.bincount((starts+352*np.arange(512)[:,None]).ravel(),
                               minlength=512*352).reshape(512,352)
            sums = freq @ values
            if np.any(sums[:,0] <= 0):
                raise ValueError('empty resample')
            rows.append(sums[:,1:]/sums[:,[0]])
        ci[str(width)] = np.quantile(np.concatenate(rows), [.025/8,1-.025/8], axis=0).T.tolist()
    return ci


def run(root, raw, supplement, settlement):
    import roster_replay
    paired = plan.run(root,settlement)
    retained = audit.paired_days(paired)[:,6:,:]
    days, pack, cards, chosen, _, rosters = roster_replay.read(root)
    ties, receipt_counts = roster_replay.confirmed_ties(cards, pack, chosen, rosters, raw, supplement)
    used_ties = 0
    by_key = {(r['date'],r['race']):r for r in cards}
    fits = {}
    observed = np.full((len(days),2,4),np.nan)
    predicted = np.full_like(observed,np.nan)
    pair_error = np.full((len(days),2),np.nan)
    for index,day in enumerate(days):
        if not retained[index,0,0]:
            continue
        month = day[:7]+'-01'
        if month not in fits:
            fits[month] = plan.fit_prior(pack,month)
        probs = [[],[]]
        outcomes = [[],[]]
        for leg in chosen[day]:
            _, race, pick = leg
            card = by_key[day,race]
            forecast = plan.predict(card,leg,fits[month])
            key = day, race
            if key in pack:
                scores, actual = pack[key]
                if pick not in scores or pick != actual['picks'][0] or set(scores) != set(actual['positions']):
                    raise ValueError('leg identity mismatch')
                position = actual['positions'][pick]
            else:
                # The common sample includes confirmed dead heats. Keep them
                # out of fitting. Use the result position, never the payout.
                if key not in ties or ties[key][0] != pick or set(ties[key][1]) != {'WIN','PLA'}:
                    raise ValueError('unverified tie')
                scores = {h['n']:h['raw'] for h in card['horses']}
                if set(scores) != set(rosters[key]):
                    raise ValueError('tie roster mismatch')
                [position] = [h['pos'] for h in card['horses'] if h['n']==pick]
                used_ties += 1
            if type(position) is not int or position < 1:
                raise ValueError('invalid selected position')
            for market, places in enumerate((1,plan.three_leg.paid_places(len(scores)))):
                probs[market].append(forecast[market])
                outcomes[market].append(int(position <= places))
        for market in range(2):
            y, p = outcomes[market],probs[market]
            obs = moments(y)
            actual_zero = retained[index,market*3:market*3+3,2] == 0
            if not np.array_equal(np.asarray(obs[:3]) == 0,actual_zero):
                raise ValueError('settlement not aligned with hit indicators')
            observed[index,market] = obs
            predicted[index,market] = moments(p)
            errors = [v-q for v,q in zip(y,p)]
            pair_error[index,market] = math.fsum(a*b for a,b in combinations(errors,2))/3
    difference = observed - predicted
    ci = intervals(difference.reshape(len(days),8))
    report = {'scope':'retrospective_proxy_only', 'eligible_for_promotion':False,
              'counts':paired['counts'], 'seed':SEED, 'draws':DRAWS, 'markets':{},
              'tie_receipts':dict(receipt_counts), 'ties_in_sample':used_ties}
    for i, market in enumerate(plan.MARKETS):
        measures = {}
        for j, metric in enumerate(METRICS):
            measures[metric] = {
                'observed':float(np.nanmean(observed[:,i,j])),
                'expected':float(np.nanmean(predicted[:,i,j])),
                'sum_observed':float(np.nansum(observed[:,i,j])),
                'difference':float(np.nanmean(difference[:,i,j])),
                'ci':{k:v[i*4+j] for k,v in ci.items()},
                **series(days,difference[:,i,j])}
        report['markets'][market] = {'measures':measures,'mean_pair_error':float(np.nanmean(pair_error[:,i]))}
    return report


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('raw',type=Path)
    parser.add_argument('supplement',type=Path)
    parser.add_argument('settlement',type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.root,args.raw,args.supplement,args.settlement),allow_nan=False,sort_keys=True))
