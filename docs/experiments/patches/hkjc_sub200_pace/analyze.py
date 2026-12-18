#!/usr/bin/env python3
"""Dev-only HKJC sub200 study; chronological sectional archive required."""
import collections, gzip, json, os, time
from pathlib import Path
os.environ.setdefault('OPENBLAS_NUM_THREADS','1'); os.environ.setdefault('OMP_NUM_THREADS','1')
import numpy as np
from scipy.special import logsumexp
S=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
rows=collections.defaultdict(list)
for line in (S/'benter-miss-hyp-20261216/hkjc_rows.jsonl').open():
 r=json.loads(line); assert '2020-09-01'<=r['date']<='2024-07-31'; rows[(r['date'],r['meeting'],r['race'])].append(r)
base={}
for line in (S/'hkjc-1213-fix-20261216/colab/results/base.jsonl').open():
 r=json.loads(line); assert '2020-09-01'<=r['date']<='2024-07-31'
 if 'horses' in r: base[(r['date'],r['meeting'],r['race'])]=r
last=max(k[0] for k in rows); last_race=max(k[2] for k in rows if k[0]==last)
history=collections.defaultdict(list); idmap={}; pace_history=collections.defaultdict(list); pending=[]; day=''; previous=''; found=False
p='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/sectionals.jsonl.gz'
with gzip.open(p,'rt') as f:
 for line in f:
  r=json.loads(line); date=r['date']; assert date>=previous; previous=date
  assert date<=last, 'archive incomplete or out of order before final dev race'
  if date<'2020-09-01': continue
  if date!=day:
   for group,value in pending: pace_history[group].append(value)
   pending=[]; day=date
  hs=r['horses']; vals={}
  for h in hs:
   try:
    hid=h['horse_id']; idmap[(date,int(r['race_no']),int(h['horse_no']))]=hid
    sections=h.get('sections') or []; s=sections[-1]['sub200']; v=float(s[1])
    if len(s)==2 and v>0 and abs(sum(s)-sections[-1]['time'])<=.02: vals[hid]=v
   except (KeyError,IndexError,TypeError,ValueError): pass
  mean=np.mean(list(vals.values())) if len(vals)>=6 else 0; sd=np.std(list(vals.values())) if len(vals)>=6 else 0
  group=(r['distance'],r['venue'],r['surface']); leader=next((h for h in hs if len(h.get('sections') or [])>=2 and str(h['sections'][-2].get('pos'))=='1'),None); pace=None
  try:
   sec=leader['sections']; raw=sum(float(x['time']) for x in sec[:-1])/(r['distance']-400); prior=pace_history[group]
   if len(prior)>=20 and np.std(prior)>0: pace=(np.mean(prior)-raw)/np.std(prior)
   pending.append((group,raw))
  except (TypeError,KeyError,ValueError,ZeroDivisionError): pass
  for h in hs:
   hid=h.get('horse_id')
   if hid: history[hid].append((date,(mean-vals[hid])/sd if hid in vals and sd>0 else None,pace))
  if date==last and int(r['race_no'])==last_race: found=True; break
assert found, 'final dev race missing'
races=[]; coverage=np.zeros(3,int); total=0
for k,hs in sorted(rows.items()):
 b=base[k]; ns=[str(h['n']) for h in hs]; bn=[str(h['n']) for h in b['horses']]
 if len(set(ns))!=len(ns) or len(set(bn))!=len(bn) or set(ns)!=set(bn): continue
 features=[]
 for h in hs:
  hid=idmap.get((k[0],k[2],int(h['n']))); hist=[v for v in history.get(hid,[]) if v[0]<k[0]]; assert all(v[0]<k[0] for v in hist)
  prev=hist[-1] if hist else None; sub=prev[1] if prev else None; pp=prev[2] if prev else None; valid=[v[1] for v in hist[-3:] if v[1] is not None]; avg=float(np.mean(valid)) if valid else None
  coverage+=np.array([sub is not None,avg is not None,sub is not None and pp is not None]); total+=1
  features.append((sub or 0,avg or 0,pp or 0,(sub*pp if sub is not None and pp is not None else 0)))
 pi=1/np.array([float(h['sp']) for h in hs]); pi/=sum(pi); races.append((k[0],next(i for i,h in enumerate(hs) if h['actual']),np.log(pi),np.array(features)))
days=sorted({r[0] for r in races}); N=len(races); D=len(days); K=max(len(r[2]) for r in races); mask=np.zeros((N,K),bool); winner=np.zeros(N,int); did=np.zeros(N,int); market=np.zeros((N,K,1)); a=np.zeros((N,K,1)); b=np.zeros((N,K,1)); c=np.zeros((N,K,3))
for i,(day,win,pi,x) in enumerate(races):
 n=len(pi); mask[i,:n]=True; winner[i]=win; did[i]=days.index(day); market[i,:n,0]=pi; a[i,:n,0]=x[:,0]; b[i,:n,0]=x[:,1]; c[i,:n,:]=x[:,[3,0,2]]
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


zero=np.zeros((N,K)); reps=int(os.environ.get('REPS','2000')); rng=np.random.default_rng(20261217); allw=np.vstack([np.ones((1,D)),np.array([np.bincount(rng.integers(0,D,size=D),minlength=D) for _ in range(reps)]).reshape(reps,D)]); out=np.full((reps+1,N,3),np.nan); co=np.full_like(out,np.nan); starttime=time.time()
print('coverage',coverage.tolist(),total,'races',N,'days',D,flush=True)
for bs in range(0,reps+1,32):
 W=allw[bs:bs+32]
 for start in range(20,D,7):
  train=np.flatnonzero(did<start); test=np.flatnonzero((did>=start)&(did<start+7)); basepred=predict(test,market,zero,fit(train,market,zero,W))
  for j,feat in enumerate((a,b,c)):
   t=fit(train,feat,market[:,:,0],W,ridge=1.); out[bs:bs+len(W),test,j]=predict(test,feat,market[:,:,0],t)-basepred; co[bs:bs+len(W),test,j]=t[:,0,None]
 print('batch',min(bs+32,reps+1),'elapsed',round(time.time()-starttime,1),flush=True)
res=[]
for j in range(3):
 idx=np.flatnonzero(np.isfinite(out[0,:,j])); weights=allw[1:,did[idx]]; den=weights.sum(axis=1); boots=(weights*out[1:,idx,j]).sum(axis=1)/den; cb=(weights*co[1:,idx,j]).sum(axis=1)/den
 res.append(dict(n_races=len(idx),n_days=len(set(did[idx])),delta=float(out[0,idx,j].mean()),delta_ci=np.quantile(boots,[.025,.975]).tolist(),coef=float(co[0,idx,j].mean()),coef_ci=np.quantile(cb,[.025,.975]).tolist()))
print(json.dumps(res),flush=True)
