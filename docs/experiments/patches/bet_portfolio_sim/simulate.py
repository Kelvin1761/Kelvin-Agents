#!/usr/bin/env python3
"""Standalone NumPy day-block portfolio simulation; no production imports."""
import argparse
from collections import defaultdict
from datetime import date
import json
import math
import numpy as np


def joint(p, q, rho):
    if not (0 < p < 1 and 0 < q < 1 and -1 <= rho <= 1):
        raise ValueError('invalid probabilities or correlation')
    v = p*q + rho*math.sqrt(p*(1-p)*q*(1-q))
    if v < max(0, p+q-1)-1e-12 or v > min(p,q)+1e-12:
        return None
    return {'joint': v, 'fair_odds': 1/v if v > 0 else None}


def power(days):
    n = sum(len(d) for d in days)
    if len(days) < 2 or n < 2:
        return None
    mean = sum(sum(d) for d in days) / n
    # Variance of daily totals centred on each day's number of bets.
    residual = np.array([sum(d)-len(d)*mean for d in days])
    variance = float(np.var(residual, ddof=1) / (n / len(days)))
    if variance <= 0:
        return None
    return {str(e): math.ceil((1.95996398454+0.84162123357)**2 * variance / e**2)
            if e else None for e in [-.1, -.05, 0, .05, .1]}


def simulate(days, span, horizon, stake, trials, seed, cap=None):
    rng = np.random.default_rng(seed)
    # One loop per calendar day / bet position, vectorised across trials.
    wealth = np.full(trials, 100.0); peak = wealth.copy(); dd = np.zeros(trials)
    run = np.zeros(trials, dtype=int); longest = run.copy()
    total = np.zeros(trials); wager = np.zeros(trials); ruined = np.zeros(trials, dtype=bool)
    for _ in range(horizon):
        selected = rng.integers(0, span, size=trials)
        for j in range(max(map(len, days))):
            returns = np.zeros(trials); active = np.zeros(trials, dtype=bool)
            for i, day in enumerate(days):
                if j < len(day):
                    mask = selected == i
                    returns[mask] = min(day[j], cap) if cap is not None and day[j] > 1 else day[j]
                    active |= mask
            active &= ~ruined
            can = active & (wealth + 1e-10 >= stake)
            ruined |= active & ~can
            pnl = stake*(returns-1)*can
            total += pnl; wager += stake*can; wealth += pnl
            peak = np.maximum(peak, wealth); dd = np.maximum(dd, peak-wealth)
            run = np.where(can & (returns < 1), run+1, np.where(can, 0, run))
            longest = np.maximum(longest, run)
            ruined |= can & (wealth + 1e-10 < stake)
    roi = np.divide(total, wager, out=np.full(trials, np.nan), where=wager>0)
    def quant(x):
        return [float(v) for v in np.nanpercentile(x, [5,50,95])] if not np.all(np.isnan(x)) else None
    return {'roi': quant(roi), 'drawdown_u': quant(dd), 'losing_streak': quant(longest),
            'ruin_probability': float(ruined.mean()), 'no_bet_trials': int(np.isnan(roi).sum())}


def main():
    p = argparse.ArgumentParser(); p.add_argument('input', nargs='?', default='/content/au_fixed_q_anonymized.json'); p.add_argument('--trials', type=int, default=10000)
    p.add_argument('--seed', type=int, default=20261222); p.add_argument('--output', default='/content/smoke.json')
    p.add_argument('--p1', type=float); p.add_argument('--p2', type=float)
    a = p.parse_args()
    if a.trials < 1: p.error('trials must be positive')
    with open(a.input, encoding='utf8') as f: rows = json.load(f)
    grouped = defaultdict(lambda: defaultdict(list))
    for row in rows:
        d = date.fromisoformat(row['date']); odds = float(row['odds']); g = float(row['gross_return'])
        if not math.isfinite(odds) or odds <= 1 or not math.isfinite(g) or not 0 <= g <= odds:
            raise ValueError('invalid bet')
        grouped[row['category']][d].append(g)
    out = {'trials': a.trials, 'seed': a.seed, 'categories': {}}
    for category, byday in sorted(grouped.items()):
        ds = sorted(byday); days = [byday[d] for d in ds]; n = sum(map(len, days))
        span = (ds[-1]-ds[0]).days+1
        entry = {'start': str(ds[0]), 'end': str(ds[-1]), 'bets': n, 'bet_days': len(ds), 'calendar_days': span}
        out['categories'][category] = entry
        if n < 2 or len(days) < 2:
            entry['unavailable'] = '少於兩注或兩個有注日'; continue
        entry['power_bets'] = power(days); entry['risk'] = {}
        for horizon in (30,90,365):
            for stake in (.25,.5,1):
                key = f'{horizon}d_{stake}u'
                entry['risk'][key] = {str(cap): simulate(days, span, horizon, stake, a.trials, a.seed, cap)
                                      for cap in (None,10)}
    if (a.p1 is None) != (a.p2 is None): p.error('both p1 and p2 required')
    if a.p1 is not None:
        out['correlation'] = {str(r): joint(a.p1,a.p2,r) for r in (0,.1,.2,.3)}
    with open(a.output,'w',encoding='utf8') as f: json.dump(out,f,ensure_ascii=False,indent=2,allow_nan=False)

if __name__ == '__main__': main()
