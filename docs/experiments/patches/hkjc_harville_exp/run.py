#!/usr/bin/env python3
"""EXP-20261216-12: strictly earlier-day HKJC dev-only experiment."""
import hashlib, json, math, sys, time
from collections import Counter
from pathlib import Path
import numpy as np
from scipy.optimize import minimize, minimize_scalar
from scipy.special import expit, logsumexp

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/scripts'))
from market_ruler import harville_top3
SOURCE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/results/base.jsonl')
EXPECTED = '2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc'
OUT = Path(__file__).resolve().parent

def season(d):
    return int(d[:4]) if int(d[5:7]) >= 9 else int(d[:4]) - 1

def load():
    data = SOURCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != EXPECTED: raise ValueError('SHA256 mismatch')
    races, rejects, seen = [], Counter(), set()
    for line in data.splitlines():
        r = json.loads(line); d = r['date']; h = r['horses']; key = (r['meeting'], r['race'])
        if not '2020-09-01' <= d <= '2024-07-31': raise ValueError('outside dev')
        if key in seen: raise ValueError('duplicate race')
        seen.add(key)
        if len(h) != r['field'] or len(h) < 4: rejects['field mismatch or N<4'] += 1; continue
        if len({x['n'] for x in h}) != len(h): rejects['duplicate horse'] += 1; continue
        if any(not isinstance(x['pos'], int) or isinstance(x['pos'], bool) or x['pos'] < 1 for x in h): rejects['missing/invalid position'] += 1; continue
        if any(sum(x['pos'] == k for x in h) != 1 for k in (1,2,3)): rejects['nonunique top three'] += 1; continue
        try: raw = np.array([float(x['raw']) for x in h])
        except (ValueError, TypeError): rejects['invalid raw'] += 1; continue
        if not np.isfinite(raw).all(): rejects['invalid raw'] += 1; continue
        order = [next(i for i,x in enumerate(h) if x['pos'] == k) for k in (1,2,3)]
        races.append(dict(date=d, key=key, n=len(h), ids=[x['n'] for x in h], x=raw-raw.mean(), order=order))
    return sorted(races, key=lambda x:(x['date'],x['key'])), rejects

def fit(train):
    m=max(r['n'] for r in train); size=len(train)
    x=np.zeros((size,m)); mask=np.zeros((size,m),bool); y=np.zeros((size,m)); orders=np.array([r['order'] for r in train]); n=np.array([r['n'] for r in train]); rows=np.arange(size)
    for i,r in enumerate(train):
        x[i,:r['n']]=r['x']; mask[i,:r['n']]=True; y[i,orders[i]]=1
    fld=np.log(3/(n-3)); X=np.column_stack((np.ones(mask.sum()),x[mask],np.broadcast_to(fld[:,None],x.shape)[mask])); yy=y[mask]
    def logistic(t):
        z=X@t; return np.logaddexp(0,z).sum()-yy@z, X.T@(expit(z)-yy)
    opt=minimize(logistic,[0,.1,1],jac=True,method='BFGS',options={'gtol':1e-6})
    if not opt.success and np.linalg.norm(opt.jac)>1e-4: raise RuntimeError(f'logistic: {opt.message} {opt.jac}')
    def conditional(b, valid, target):
        scores=np.where(valid,b*x,-np.inf); lse=logsumexp(scores,axis=1)
        return float(np.sum(lse-b*x[rows,target]))
    def solve(valid,target,bounds):
        a=minimize_scalar(lambda b:conditional(b,valid,target),bounds=bounds,method='bounded',options={'xatol':1e-9})
        if not a.success: raise RuntimeError(a.message)
        return float(a.x)
    beta=solve(mask,orders[:,0],(0,5))
    m2=mask.copy(); m2[rows,orders[:,0]]=False
    m3=m2.copy(); m3[rows,orders[:,1]]=False
    # Optimise gamma directly; scaling by beta leaves MLE in its specified bounds.
    def gamma(valid,target):
        a=minimize_scalar(lambda g:conditional(beta*g,valid,target),bounds=(0,2),method='bounded',options={'xatol':1e-9})
        if not a.success: raise RuntimeError(a.message)
        return float(a.x)
    return opt.x, beta, gamma(m2,orders[:,1]), gamma(m3,orders[:,2])

def top3(x,b,g2,g3):
    p=np.exp(b*x-logsumexp(b*x)); n=len(p); q=p.copy()
    w2=np.exp(g2*b*x-np.max(g2*b*x)); w3=np.exp(g3*b*x-np.max(g3*b*x))
    for i in range(n):
        a=w2.copy(); a[i]=0; a/=a.sum()
        for j in range(n):
            if i==j: continue
            prob=p[i]*a[j]; q[j]+=prob
            z=w3.copy(); z[i]=z[j]=0; z/=z.sum(); q+=prob*z
    if not np.isclose(q.sum(),3,atol=1e-10): raise ValueError('mass')
    return q

def metrics(p,y):
    p=np.clip(p,1e-12,1-1e-12); y=np.asarray(y); bins=np.minimum((p*10).astype(int),9)
    ece=sum(abs(y[bins==i].mean()-p[bins==i].mean())*np.sum(bins==i) for i in range(10) if np.any(bins==i))/len(y)
    return dict(ll=float(np.mean(-y*np.log(p)-(1-y)*np.log1p(-p))), ece=float(ece), brier=float(np.mean((p-y)**2)))

def main():
    start=time.monotonic(); races,rejects=load(); days=sorted({r['date'] for r in races}); predictions=[]; params=[]; sanity=0
    for d in days:
        if season(d)<2021: continue
        train=[r for r in races if r['date']<d]; today=[r for r in races if r['date']==d]
        t,b,g2,g3=fit(train); params.append(dict(date=d,train_races=len(train),a=t[0],alpha=t[1],field_gamma=t[2],beta=b,gamma2=g2,gamma3=g3))
        for r in today:
            q=top3(r['x'],b,g2,g3); ordinary=top3(r['x'],b,1,1); p=np.exp(b*r['x']-logsumexp(b*r['x'])); sanity=max(sanity,float(np.max(np.abs(ordinary-harville_top3(p)))))
            base=expit(t[0]+t[1]*r['x']+t[2]*math.log(3/(r['n']-3)))
            predictions.append(dict(date=d,meeting=r['key'][0],race=r['key'][1],n=r['n'],ids=r['ids'],y=[int(i in r['order']) for i in range(r['n'])],base=base.tolist(),candidate=q.tolist(),ordinary=ordinary.tolist()))
        elapsed=time.monotonic()-start
        completed=len(params); remaining=sum(season(day)>=2021 for day in days)-completed
        if completed==5 and elapsed/completed*(completed+remaining)>1800: raise RuntimeError('estimated runtime >30 minutes')
        if completed%25==0: print(f'{completed} days, {elapsed:.1f}s',flush=True)
    if sanity>1e-8: raise ValueError(f'Harville mismatch {sanity}')
    (OUT/'predictions.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in predictions))
    (OUT/'fits.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in params))
    groups={'all':predictions}
    for r in predictions:
        groups.setdefault(str(season(r['date'])),[]).append(r); groups.setdefault('N='+str(r['n']),[]).append(r)
    result={}
    for name,rs in groups.items():
        y=np.array(sum((r['y'] for r in rs),[])); result[name]={'races':len(rs),'horses':len(y)}
        for arm in ('base','candidate','ordinary'): result[name][arm]=metrics(np.array(sum((r[arm] for r in rs),[])),y)
    byday={}
    for r in predictions:
        y=np.array(r['y']); b=np.clip(r['base'],1e-12,1-1e-12); c=np.clip(r['candidate'],1e-12,1-1e-12); o=np.clip(r['ordinary'],1e-12,1-1e-12)
        ll=lambda p:-y*np.log(p)-(1-y)*np.log1p(-p)
        v=byday.setdefault(r['date'],np.zeros(3)); v+=np.array([(ll(c)-ll(b)).sum(),(ll(c)-ll(o)).sum(),len(y)])
    arr=np.array(list(byday.values())); rng=np.random.default_rng(20261216); sample=rng.integers(0,len(arr),(2000,len(arr))); sums=arr[sample].sum(axis=1)
    ci=np.percentile(sums[:,:2]/sums[:,2,None],[2.5,97.5],axis=0)
    summary=dict(input_races=len(races)+sum(rejects.values()),eligible=len(races),rejected=dict(rejects),evaluation_days=len(byday),sanity_max_error=sanity,groups=result,bootstrap_ci=ci.tolist(),seconds=time.monotonic()-start,params_by_season={str(s):{'days':len(p),'gamma2_mean':float(np.mean([x['gamma2'] for x in p])),'gamma2_min':float(min(x['gamma2'] for x in p)),'gamma2_max':float(max(x['gamma2'] for x in p)),'gamma3_mean':float(np.mean([x['gamma3'] for x in p])),'gamma3_min':float(min(x['gamma3'] for x in p)),'gamma3_max':float(max(x['gamma3'] for x in p))} for s in (2021,2022,2023) if (p:=[x for x in params if season(x['date'])==s])})
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False)+'\n'); print(json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=='__main__': main()
