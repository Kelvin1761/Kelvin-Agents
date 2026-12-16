#!/usr/bin/env python3
"""EXP-20261216-15: dev-only, day-forward joint probability research."""
import importlib.util
import itertools
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import logsumexp

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/scripts'))
import model_probability as mp
spec = importlib.util.spec_from_file_location('b2', ROOT / 'docs/experiments/patches/hkjc_harville_exp/run.py')
b2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b2)
OUT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-exotic-prob-20261216')


def project_top3(raw, f):
    raw, f = np.asarray(raw), np.asarray(f)
    lower, upper = f + 1e-4, np.full_like(f, 1 - 1e-4)
    if np.any(lower > upper) or lower.sum() > 3 or upper.sum() < 3:
        raise ValueError('infeasible interior target')
    clipped = np.clip(raw, lower, upper)
    lo, hi = 0., 1.
    while np.clip(clipped * hi, lower, upper).sum() < 3:
        hi *= 2
    for _ in range(100):
        mid = (lo + hi) / 2
        if np.clip(clipped * mid, lower, upper).sum() < 3: lo = mid
        else: hi = mid
    p = np.clip(clipped * ((lo + hi) / 2), lower, upper)
    if abs(p.sum() - 3) > 1e-10: raise ValueError('projection')
    return p


def joint(f, g2, g3):
    n = len(f)
    order = np.array(list(itertools.permutations(range(n), 3)))
    w2, w3 = f ** g2, f ** g3
    i, j, k = order.T
    p = f[i] * w2[j] / (w2.sum() - w2[i]) * w3[k] / (w3.sum() - w3[i] - w3[j])
    return order, p


def ipf(order, base, f, target, tol=1e-9, max_iter=10000):
    p = base.copy()
    # Projection can land exactly on a feasible boundary: enforce its structural zeros.
    for i in range(len(f)):
        if target[i] <= f[i] + 1e-12:
            p[(order[:, 0] != i) & np.any(order == i, axis=1)] = 0
        if target[i] >= 1 - 1e-12:
            p[~np.any(order == i, axis=1)] = 0
    if p.sum() <= 0: raise ValueError('empty IPF support')
    p /= p.sum()
    # Cyclic exact KL projections onto each binary marginal constraint.
    for _ in range(max_iter):
        for mask, desired in [(order[:, 0] == i, f[i]) for i in range(len(f))] + [(np.any(order == i, axis=1), target[i]) for i in range(len(f))]:
            current = p[mask].sum()
            if abs(current-desired) < 1e-14: continue
            if current <= 0 or current >= 1 or desired <= 0 or desired >= 1:
                raise ValueError('IPF boundary or zero mass')
            p[mask] *= desired / current
            p[~mask] *= (1 - desired) / (1 - current)
        win = np.bincount(order[:, 0], weights=p, minlength=len(f))
        top = np.bincount(order.ravel(), weights=np.repeat(p, 3), minlength=len(f))
        if max(np.max(abs(win-f)), np.max(abs(top-target))) < tol: return p
    raise RuntimeError('IPF did not converge')


def fit_lambdas(train, beta):
    def objective(g, place):
        total = 0.
        for r in train:
            x = r['x'] * beta
            valid = np.ones(r['n'], dtype=bool)
            valid[r['order'][:place]] = False
            total += logsumexp(g*x[valid]) - g*x[r['order'][place]]
        return total
    out = []
    for place in (1, 2):
        opt = minimize_scalar(objective, args=(place,), bounds=(0, 2), method='bounded', options={'xatol': 1e-9})
        if not opt.success: raise RuntimeError(opt.message)
        out.append(float(opt.x))
    return out


def score(order, p, actual, n):
    pairs = list(itertools.combinations(range(n), 2))
    triples = list(itertools.combinations(range(n), 3))
    q = np.array([p[((order[:,0]==a)&(order[:,1]==b))|((order[:,0]==b)&(order[:,1]==a))].sum() for a,b in pairs])
    qp = np.array([p[np.any(order==a,axis=1)&np.any(order==b,axis=1)].sum() for a,b in pairs])
    tri = np.array([p[np.all(np.isin(order, (a,b,c)),axis=1)].sum() for a,b,c in triples])
    if max(abs(q.sum()-1),abs(qp.sum()-3),abs(tri.sum()-1)) > 1e-8: raise ValueError('mass')
    winpair = tuple(sorted(actual[:2])); wintri = tuple(sorted(actual))
    tce = p[np.all(order==actual,axis=1)].sum()
    # Each market has its own combination distribution; apply the same floor
    # and normalization to every arm, solely for the log-loss calculation.
    def floored(values):
        values = np.maximum(values, 1e-9)
        return values / values.sum()
    qlog, trilog, tcelog = floored(q), floored(tri), floored(p)
    triggered = bool(np.any(q < 1e-9) or np.any(tri < 1e-9) or np.any(p < 1e-9))
    probs = [qlog[pairs.index(winpair)], trilog[triples.index(wintri)], tcelog[np.all(order==actual,axis=1)].sum()]
    y = np.array([int(a in actual and b in actual) for a,b in pairs])
    return [-float(np.log(x)) for x in probs] + [float(np.mean((qp-y)**2))], triggered


def main():
    start = time.monotonic(); races, rejects = b2.load(); days = sorted({r['date'] for r in races}); results=[]; fits=[]
    model_races = [dict(date=r['date'], meeting=r['key'][0], race=r['key'][1], rows=[dict(ability=float(x),pos=(r['order'].index(i)+1 if i in r['order'] else 4)) for i,x in enumerate(r['x'])]) for r in races]
    evaldays = [d for d in days if b2.season(d) >= 2021]
    for di,d in enumerate(evaldays):
        train=[r for r in races if r['date']<d]; model_train=[r for r in model_races if r['date']<d]
        if len({r['date'] for r in train}) < mp.WARMUP_DAYS: raise RuntimeError('warmup')
        pars=mp.fit_params(model_train,'hkjc'); g2,g3=fit_lambdas(train,pars['beta_win'])
        fits.append(dict(date=d,fit_until=max(r['date'] for r in train),n=len(train),lambda2=g2,lambda3=g3,**pars))
        for r in (r for r in races if r['date']==d):
            f=mp.win_probs(r['x'],pars['beta_win']); target=project_top3(mp.top3_probs(r['x'],pars,'hkjc'),f)
            order,a=joint(f,1,1); _,b=joint(f,g2,g3); c=ipf(order,b,f,target)
            scores = {name: score(order, p, r['order'], r['n']) for name, p in [('a',a),('b',b),('c',c)]}
            results.append(dict(date=d,meeting=r['key'][0],race=r['key'][1], **{name: value[0] for name,value in scores.items()}, floor={name: value[1] for name,value in scores.items()}))
        elapsed=time.monotonic()-start
        print(f'{di+1}/{len(evaldays)} days {elapsed:.1f}s',flush=True)
        if di==4 and elapsed/(di+1)*len(evaldays)>3600: raise RuntimeError('estimated runtime exceeds 60 minutes')
    rng=np.random.default_rng(20261216); groups={'all':results}
    for r in results: groups.setdefault(str(b2.season(r['date'])),[]).append(r)
    summary={}
    for name,rs in groups.items():
        grouped=defaultdict(list)
        for r in rs: grouped[r['date']].append(r)
        dayvalues=np.array([np.r_[np.sum([np.array(r['a']) for r in v],axis=0),np.sum([np.array(r['b']) for r in v],axis=0),np.sum([np.array(r['c']) for r in v],axis=0),len(v)] for v in grouped.values()])
        sampled=dayvalues[rng.integers(0,len(dayvalues),(2000,len(dayvalues)))].sum(axis=1)
        means={arm:np.mean([r[arm] for r in rs],axis=0).tolist() for arm in ('a','b','c')}
        ci={}
        for label,i,j in [('b-a',4,0),('c-a',8,0),('c-b',8,4)]:
            ci[label]=np.percentile((sampled[:,i:i+4]-sampled[:,j:j+4])/sampled[:,-1,None],[2.5,97.5],axis=0).tolist()
        summary[name]=dict(races=len(rs),days=len(grouped),means=means,ci=ci,floor_races={arm:sum(r['floor'][arm] for r in rs) for arm in ('a','b','c')})
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'results.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in results)); (OUT/'fits.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in fits))
    (OUT/'summary.json').write_text(json.dumps(dict(rejected=dict(rejects),metrics=['Q_logloss','tri_logloss','tce_logloss','QP_brier'],groups=summary,seconds=time.monotonic()-start),indent=2)+'\n')
    print(json.dumps(summary),flush=True)
if __name__=='__main__': main()
