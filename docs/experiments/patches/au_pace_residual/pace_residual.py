#!/usr/bin/env python3
import os, sys, json, math, collections, re, hashlib, subprocess
from pathlib import Path
from datetime import datetime, time
from zoneinfo import ZoneInfo
import numpy as np
from scipy.special import logsumexp, zeta
from scipy.optimize import minimize
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'.agents/skills/au_racing/au_wong_choi_auto/scripts'),str(ROOT/'.agents/skills/shared_racing/scripts'),str(ROOT/'.agents/skills/shared_racing')]
import au_early_prices as early, devig
P=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev/job/au_dev_replay_rerun.json')
OUT=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-pace-resid-20261218')
SYD=ZoneInfo('Australia/Sydney')
races=json.loads(P.read_text())['races']
pace_pairs=[(x['features']['pace_map_score'],x['draw']) for r in races for x in r['rows'] if isinstance(x.get('draw'),(int,float)) and isinstance(x.get('features',{}).get('pace_map_score'),(int,float))]
pace_same=sum(abs(float(p)-float(d)-60)<1e-6 for p,d in pace_pairs)
assert len(races)==4213 and all('2026-08-05'<=r['date']<='2026-11-23' and r['meeting'][:10]==r['date'] for r in races)
assert len({(r['date'],r['meeting'],r['race']) for r in races})==len(races)
index=early.odds_index(); cache={}; exclusions=collections.Counter(); rows=[]
for r in races:
    rr=r['rows']; m=r['meeting']; day=r['date']; wins=[i for i,x in enumerate(rr) if x.get('pos')==1]
    if len(wins)!=1 or len(rr)<3 or len({str(x['n']) for x in rr})!=len(rr) or sum(x.get('pos',999)<=3 for x in rr)<3:
        exclusions['invalid_result']+=1; continue
    try:
        ability=np.array([float(x['ability']) for x in rr]); pace=np.array([float(x['features']['pace_map_score']) for x in rr]); pf=np.array([float(x['features']['pace_figure_score']) for x in rr]); barrier=np.array([float(x['barrier']) for x in rr])
        if not all(np.isfinite(a).all() for a in (ability,pace,barrier,pf)) or np.std(barrier)==0: raise ValueError()
    except (ValueError,TypeError,KeyError): exclusions['missing_features']+=1; continue
    if m not in cache:
        path=index.get(m); prices={}; capture=None; directory=path.parent if path else None
        if path:
            try:
                snaps=json.loads(path.read_text()).get('snapshots',[]); choices=[]
                for s in snaps:
                    try:
                        dt=datetime.fromisoformat(s['captured_at'].replace('Z','+00:00')); dt=dt if dt.tzinfo else dt.replace(tzinfo=SYD)
                        if dt.astimezone(SYD).date().isoformat()==day and early.before_cutoff(dt,day): choices.append((dt,s))
                    except (KeyError,ValueError,TypeError): pass
                if choices:
                    dt,s=max(choices,key=lambda x:x[0]); capture=dt.isoformat()
                    prices={str(k):{str(n):q.get('Sportsbet-FixedWin') for n,q in (v or {}).items()} for k,v in (s.get('races') or {}).items()}
            except (ValueError,OSError,TypeError): pass
        cache[m]=(prices,capture,directory)
    prices,capture,directory=cache[m]; start=None
    if directory:
        cards=list(directory.glob('* Race '+str(r['race'])+' Racecard.md'))
        if len(cards)==1:
            try:
                match=re.search(r'(?im)^\s*(?:start time|race start|jump time|開跑時間)\s*:\s*(\d{1,2}):(\d{2})(?:\s*(am|pm))?',cards[0].read_text(encoding='utf-8')[:1500])
                if match:
                    h,mi=int(match[1]),int(match[2]); ap=(match[3] or '').lower(); h=h+12 if ap=='pm' and h<12 else 0 if ap=='am' and h==12 else h; start=time(h,mi)
            except (OSError,ValueError): pass
    if start and start<time(10,40): exclusions['start_before_1040']+=1; continue
    if not capture: exclusions['no_same_day_snapshot']+=1; continue
    quotes=prices.get(str(r['race']),{})
    if quotes and set(quotes)!={str(x['n']) for x in rr}: exclusions['odds_field_mismatch']+=1; continue
    try:
        odds=[float(quotes[str(x['n'])]) for x in rr]
        if any(not math.isfinite(q) or q<=1 for q in odds): raise ValueError()
        pi=np.array(devig.power(odds).probabilities)
    except (KeyError,TypeError,ValueError): exclusions['missing_price_or_devig_failure']+=1; continue
    try: distance=float(re.search(r'\d+(?:\.\d+)?',str(rr[0]['distance'])).group())
    except (AttributeError,KeyError,ValueError): distance=None
    starts=[x.get('career_starts') for x in rr]; going=str(rr[0].get('going','')).lower()
    seg=[any(v==0 for v in starts),len(rr)<=8,distance is not None and distance<=1200,going.startswith(('soft','heavy'))]
    rows.append(dict(pf=pf, day=day,meeting=m,race=r['race'],w=wins[0],a=ability-ability.mean(),pace=pace,draw=(barrier-barrier.mean())/barrier.std(),lp=np.log(pi),seg=seg,capture=capture,start=start.isoformat() if start else None,unknown_debut=any(v is None for v in starts),unknown_distance=distance is None,unknown_going=not bool(going)))
print('prepared',len(rows),'excluded',dict(exclusions),flush=True)
days=sorted({x['day'] for x in rows}); assert len(days)>20
# Arrays with runner padding and each race's day index.
N=len(rows); K=max(len(x['a']) for x in rows); X=np.zeros((N,K,4)); mask=np.zeros((N,K),bool); winner=np.zeros(N,int); did=np.zeros(N,int); seg=np.zeros((N,4),bool)
for i,r in enumerate(rows):
    n=len(r['a']); mask[i,:n]=True; X[i,:n,:]=np.column_stack([r['a'],r['pace'],r['draw'],r['lp']]); winner[i]=r['w']; did[i]=days.index(r['day']); seg[i]=r['seg']
# Batched Newton solves weighted conditional logits. L2 means 0.5 * sum(coeff^2), only residual slopes penalised.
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


from scipy.stats import rankdata
D=len(days); blocks=list(range(20,D,7)); reps=2000
rng=np.random.default_rng(20261217)
allw=np.vstack([np.ones((1,D)),np.array([np.bincount(rng.integers(0,D,size=D),minlength=D) for _ in range(reps)],float)])
F=np.zeros((N,K,2)); group=np.zeros(N,bool)
for i,r in enumerate(rows):
    v=r['pf']; n=len(v); F[i,:n,0]=v; F[i,:n,1]=(rankdata(v,method='average')-1)/(n-1); group[i]=np.any(v==60)
zero=np.zeros((N,K)); market=X[:,:,3:4]
delta=np.full((reps+1,N,2),np.nan); coef=np.full_like(delta,np.nan)
for bs in range(0,reps+1,32):
    weights=allw[bs:bs+32]; B=len(weights)
    for start in blocks:
        tr=np.flatnonzero(did<start); te=np.flatnonzero((did>=start)&(did<min(start+7,D)))
        base=predict(te,market,zero,fit(tr,market,zero,weights))
        for arm in range(2):
            f=F[:,:,arm:arm+1]; t=fit(tr,f,X[:,:,3],weights,ridge=1.)
            delta[bs:bs+B,te,arm]=predict(te,f,X[:,:,3],t)-base
            coef[bs:bs+B,te,arm]=t[:,0,None]
    print('bootstrap',min(bs+32,reps+1),flush=True)
results=[]
for arm in range(2):
 for label,sel in [('all',np.ones(N,bool)),('any_neutral60',group),('no_neutral60',~group)]:
    idx=np.flatnonzero(np.isfinite(delta[0,:,arm]) & sel); di=did[idx]; bw=allw[1:,di]; den=bw.sum(axis=1); good=den>0
    mean=float(delta[0,idx,arm].mean()); c=float(coef[0,idx,arm].mean())
    boot=(bw[good]*delta[1:,idx,arm][good]).sum(axis=1)/den[good]; cb=(bw[good]*coef[1:,idx,arm][good]).sum(axis=1)/den[good]
    ci=np.quantile(boot,[.025,.975]); cci=np.quantile(cb,[.025,.975]); p=(1+np.count_nonzero(boot-mean<=mean))/(len(boot)+1)
    results.append(dict(arm=arm,group=label,n_races=len(idx),n_days=len(set(di)),delta_ll=mean,ci95=ci.tolist(),coefficient=c,coefficient_ci95=cci.tolist(),p_one_sided=p,pass_rule=bool(ci[1]<0 and cci[0]>0)))
p0,p1=results[0]['p_one_sided'],results[3]['p_one_sided']
for rank,i in enumerate(sorted([0,3],key=lambda i:results[i]['p_one_sided'])):
 results[i]['holm_p']=min(1.,max(2*min(p0,p1),results[i]['p_one_sided']))
for j,i in enumerate([0,3],1):
 threshold=.025*(j**-1.6)/float(zeta(1.6,1)); results[i]['lord_threshold']=threshold; results[i]['lord_reject']=results[i]['p_one_sided']<=threshold
 # second threshold adjusts if first is rejected
 if j==2 and results[0]['lord_reject']:
  results[i]['lord_threshold']+=.025/float(zeta(1.6,1)); results[i]['lord_reject']=results[i]['p_one_sided']<=results[i]['lord_threshold']
vals=np.concatenate([r['pf'] for r in rows]); result=dict(source=str(P),source_sha256=hashlib.sha256(P.read_bytes()).hexdigest(),priced_races=N,priced_days=D,excluded=dict(exclusions),neutral60=int((vals==60).sum()),runners=len(vals),bootstrap=reps,seed=20261217,results=results)
(OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
