#!/usr/bin/env python3
"""Synthetic power under independent uniform market; dev features only.

200 simulations; paired day bootstrap with expanding 20-day warmup, refit
at seven-day intervals, matching EXP-20261218-04. No forward data is read.
"""
import json
import os
import sys
from pathlib import Path
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
import numpy as np
from scipy.special import logsumexp

DEV = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-rating-manage-20261218-features.jsonl')
SEED = 20261218

def dev_features(path=DEV):
    values = {'f': [], 'j': []}
    with path.open() as handle:
        for line in handle:
            row = json.loads(line)
            if not '2020-09-01' <= row['date'] <= '2024-07-31':
                raise ValueError('non-dev input')
            for arm in values:
                values[arm].append(row['arms'][arm])
    return values

def fit(x, win, days, weights, end, ridge, valid):
    # Batched independent weighted conditional logit fits.
    xx = x[:end * 9]; ww = weights[:, days[:end * 9]] * valid[:end * 9]
    yy = win[:end * 9]; b = np.zeros((len(weights), x.shape[-1]))
    products = (xx[:, :, :, None] * xx[:, :, None, :]).reshape(len(xx), xx.shape[1], -1)
    for _ in range(18):
        z = np.einsum('nkp,bp->bnk', xx, b)
        p = np.exp(z - logsumexp(z, axis=2, keepdims=True))
        mu = np.einsum('bnk,nkp->bnp', p, xx)
        grad = np.einsum('bn,bnp->bp', ww, mu - xx[np.arange(len(xx)), yy]) + ridge*b
        second = np.einsum('bnk,nkr->bnr', p, products).reshape(len(weights), len(xx), x.shape[-1], x.shape[-1])
        h = np.einsum('bn,bnpq->bpq', ww, second - mu[:,:,:,None]*mu[:,:,None,:])
        h += np.eye(x.shape[-1])[None,:,:]*(ridge + 1e-7)
        step = np.clip(np.linalg.solve(h, grad[...,None])[...,0], -2, 2)
        b -= step
        if np.max(np.abs(step)) < 1e-7: break
    return b

def one(rng, pool, arm, reps):
    n, k = 60*9, 12
    raw = rng.choice(pool, size=(n,k))
    missing = np.equal(raw, None)  # noqa: E711
    valid = ~missing.any(axis=1) if arm == 'f' else np.ones(n, dtype=bool)
    x0 = np.where(missing, 0., raw).astype(float)
    x = np.stack((x0, missing.astype(float)), axis=2) if arm == 'j' else x0[:,:,None]
    beta = -.47059 if arm == 'j' else .70999
    logits = beta*x0
    p = np.exp(logits-logsumexp(logits, axis=1, keepdims=True))
    win = (rng.random(n)[:,None] > np.cumsum(p,axis=1)).sum(axis=1).clip(max=k-1)
    days = np.repeat(np.arange(60),9)
    weights = np.vstack([np.ones(60), np.array([np.bincount(rng.integers(0,60,60),minlength=60) for _ in range(reps)])])
    out = np.empty((reps+1,n)); co = np.empty_like(out)
    for start in range(20,60,7):
        b = fit(x,win,days,weights,start,1.,valid)
        sl = slice(start*9,min(start+7,60)*9)
        z = np.einsum('nkp,bp->bnk',x[sl],b)
        out[:,sl] = logsumexp(z,axis=2)-z[:,np.arange(len(win[sl])),win[sl]]-np.log(k)
        co[:,sl] = b[:,0,None]
    idx = np.flatnonzero(valid & (days >= 20)); w = weights[1:,days[idx]]; den = w.sum(axis=1)
    delta = (w*out[1:,idx]).sum(axis=1)/den
    coeff = (w*co[1:,idx]).sum(axis=1)/den
    dci = np.quantile(delta,[.025,.975]); cci = np.quantile(coeff,[.025,.975])
    return bool(dci[1] < 0 and (cci[1] < 0 if arm == 'j' else cci[0] > 0))

def main():
    rng = np.random.default_rng(SEED); values = dev_features(); result = {}
    for arm in ('f','j'):
        pool = np.asarray(values[arm], dtype=object)
        wins = 0
        for i in range(200):
            wins += one(rng,pool,arm,200)
            if (i + 1) % 25 == 0:
                print(f'{arm}: {i + 1}/200', file=sys.stderr, flush=True)
        result[arm] = {'pass':wins,'simulations':200,'power':wins/200,'dev_pool':len(pool),
                       'dev_missing_fraction':sum(v is None for v in values[arm])/len(values[arm])}
    print(json.dumps({'seed':SEED,'days':60,'races_per_day':9,'runners':12,'bootstrap':200,
                      'assumption':'uniform market, independent sampled dev runner features; f complete races only', 'arms':result},indent=2))
if __name__ == '__main__': main()
