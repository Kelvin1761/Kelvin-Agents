#!/usr/bin/env python3
"""Dev-only market residual; g-j impute missing values and add an indicator."""
import argparse, collections, json, os, sys, time
from pathlib import Path
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
import numpy as np
from scipy.special import logsumexp
P=Path(__file__).resolve().parent
S=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
parser=argparse.ArgumentParser()
parser.add_argument('--arm', required=True, choices=list('abcdefghij'))
parser.add_argument('--boot', type=int, default=2000)
parser.add_argument('--features', type=Path, default=S/'hkjc-rating-manage-20261218-features.jsonl')
args=parser.parse_args()
if args.boot < 1: parser.error('--boot must be positive')
features={}
for line in args.features.open():
 r=json.loads(line); assert '2020-09-01' <= r['date'] <= '2024-07-31'
 features[(r['date'],r['meeting'],r['race'],str(r['n']))]=r['arms'][args.arm]
rows=collections.defaultdict(list)
for line in (S/'benter-miss-hyp-20261216/hkjc_rows.jsonl').open():
 r=json.loads(line); assert '2020-09-01' <= r['date'] <= '2024-07-31'; rows[(r['date'],r['meeting'],r['race'])].append(r)
base={}
for line in (S/'hkjc-1213-fix-20261216/colab/results/base.jsonl').open():
 r=json.loads(line); assert '2020-09-01' <= r['date'] <= '2024-07-31'
 if 'horses' in r: base[(r['date'],r['meeting'],r['race'])]=r
races=[]; eligible_days=set()
for k,hs in sorted(rows.items()):
 if k not in base: continue
 ns=[str(h['n']) for h in hs]; bn=[str(h['n']) for h in base[k]['horses']]
 if len(set(ns))!=len(ns) or len(set(bn))!=len(bn) or set(ns)!=set(bn): continue
 eligible_days.add(k[0])
 vals=[features.get((*k,n)) for n in ns]
 if args.arm not in 'ghij' and any(v is None for v in vals): continue
 missing=np.array([v is None for v in vals],dtype=float)
 x=np.array([0. if v is None else v for v in vals],dtype=float)
 if args.arm in 'ghi': x=x-x.mean()
 x=np.column_stack((x,missing)) if args.arm in 'ghij' else x[:,None]
 pi=1/np.array([float(h['sp']) for h in hs]); pi/=sum(pi)
 races.append((k[0],next(i for i,h in enumerate(hs) if h['actual']),np.log(pi),x))
if not races: raise SystemExit(f'arm {args.arm}: no complete-case races; unavailable')
days=sorted(eligible_days); N=len(races); D=len(days); K=max(len(r[2]) for r in races)
if D<=20: raise SystemExit('insufficient race days')
mask=np.zeros((N,K),bool); winner=np.zeros(N,int); did=np.zeros(N,int); market=np.zeros((N,K,1)); feat=np.zeros((N,K,2 if args.arm in 'ghij' else 1))
for i,(day,win,pi,x) in enumerate(races):
 n=len(pi); mask[i,:n]=True; winner[i]=win; did[i]=days.index(day); market[i,:n,0]=pi; feat[i,:n,:]=x
def fit(indices, features, offsets, weights, ridge=0., iterations=18):
    nr=len(indices); b=weights.shape[0]; p=features.shape[2]; theta=np.zeros((b,p)); ix=np.arange(nr); m=mask[indices]; win=winner[indices]; feat=features[indices]; off=offsets[indices]
    W=weights[:,did[indices]]; penalty=np.broadcast_to(np.asarray(ridge), (b,))
    for it in range(iterations):
        z=np.einsum('nkp,bp->bnk',feat,theta,optimize=True)+off[None,:,:]; z=np.where(m[None,:,:],z,-1e100); z-=z.max(axis=2,keepdims=True); prob=np.exp(z); prob/=prob.sum(axis=2,keepdims=True)
        mu=np.einsum('bnk,nkp->bnp',prob,feat,optimize=True); fw=feat[ix,win,:]; grad=np.einsum('bn,bnp->bp',W,mu-fw,optimize=True)+penalty[:,None]*theta
        second=np.einsum('bnk,nkp,nkq->bnpq',prob,feat,feat,optimize=True); cov=second-mu[:,:,:,None]*mu[:,:,None,:]; hess=np.einsum('bn,bnpq->bpq',W,cov,optimize=True)+np.eye(p)[None,:,:]*(penalty[:,None,None]+1e-7)
        try: step=np.linalg.solve(hess,grad[...,None])[...,0]
        except np.linalg.LinAlgError: raise RuntimeError('singular regression')
        step=np.clip(step,-2,2); theta-=step
        if np.max(np.abs(step))<1e-7: break
    return theta

def predict(indices,features,offsets,theta):
    z=np.einsum('nkp,bp->bnk',features[indices],theta,optimize=True)+offsets[indices][None,:,:]; z=np.where(mask[indices][None,:,:],z,-1e100)
    return logsumexp(z,axis=2)-z[:,np.arange(len(indices)),winner[indices]]

zero=np.zeros((N,K)); reps=args.boot; rng=np.random.default_rng(20261217)
allw=np.vstack([np.ones((1,D)),np.array([np.bincount(rng.integers(0,D,size=D),minlength=D) for _ in range(reps)])])
out=np.full((reps+1,N),np.nan); co=np.full_like(out,np.nan); starttime=time.time()
for bs in range(0,reps+1,32):
 W=allw[bs:bs+32]
 for start in range(20,D,7):
  train=np.flatnonzero(did<start); test=np.flatnonzero((did>=start)&(did<start+7))
  basepred=predict(test,market,zero,fit(train,market,zero,W))
  t=fit(train,feat,market[:,:,0],W,ridge=1.)
  out[bs:bs+len(W),test]=predict(test,feat,market[:,:,0],t)-basepred
  co[bs:bs+len(W),test]=t[:,0,None]
 print('batch',min(bs+32,reps+1),'elapsed',round(time.time()-starttime,1),file=sys.stderr,flush=True)
idx=np.flatnonzero(np.isfinite(out[0])); weights=allw[1:,did[idx]]; den=weights.sum(axis=1)
boots=(weights*out[1:,idx]).sum(axis=1)/den; cb=(weights*co[1:,idx]).sum(axis=1)/den
res=dict(arm=args.arm,bootstrap=reps,n_races=len(idx),n_days=len(set(did[idx])),delta=float(out[0,idx].mean()),delta_ci=np.quantile(boots,[.025,.975]).tolist(),coef=float(co[0,idx].mean()),coef_ci=np.quantile(cb,[.025,.975]).tolist(),seconds=round(time.time()-starttime,1))
print(json.dumps(res),flush=True)
