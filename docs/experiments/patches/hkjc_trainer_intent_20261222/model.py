#!/usr/bin/env python3
"""Dev-only trainer-intent walk-forward. No result database or engine access."""
import copy
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from features import NAMES

LO, HI = '2020-09-01', '2024-07-31'

def season(day):
    import datetime
    d = datetime.date.fromisoformat(day)
    if not LO <= day <= HI:
        raise ValueError('outside dev: '+day)
    # HKJC season starts in September; August is not a racing season.
    if d.month == 8:
        raise ValueError('August is outside registered season')
    return d.year if d.month >= 9 else d.year - 1

def key(r, n):
    return (r['date'], r['meeting'], int(r['race']), int(n))

def load_features(path):
    out = {}
    with open(path, encoding='utf8') as f:
        for line in f:
            r = json.loads(line); season(r['date']); k = key(r, r['n'])
            if k in out: raise ValueError('duplicate feature '+str(k))
            out[k] = r
    return out

def load_base(path, features):
    rows = []; seen = set(); used = set()
    with open(path, encoding='utf8') as f:
        for line in f:
            r = json.loads(line); season(r['date'])
            rk = (r['date'],r['meeting'],int(r['race']))
            if rk in seen: raise ValueError('duplicate race '+str(rk))
            seen.add(rk)
            for h in r['horses']:
                k = key(r,h['n'])
                if k in used or k not in features: raise ValueError('missing or duplicate runner '+str(k))
                used.add(k)
                flags = dict(features[k]['flags'])
                # top_jockey comes from features.py (engine definition, dev results); the replay's own flag was dead.
                h['_intent'] = {'trainer': features[k]['trainer'], 'flags': flags}
            rows.append(r)
    extra = set(features)-used
    if extra: raise ValueError(f'{len(extra)} unmatched feature rows')
    return rows

def eligible(r):
    return [h for h in r['horses'] if h.get('pos') and isinstance(h.get('raw'), (int,float))]

def fit_calibration(races):
    X=[]; y=[]
    for r in races:
        hs=eligible(r)
        if len(hs)<4: continue
        raw=np.array([h['raw'] for h in hs]); field=math.log(3/(len(hs)-3))
        X.extend(np.column_stack((np.ones(len(hs)),raw-raw.mean(),np.full(len(hs),field))))
        y.extend(int(h['pos']<=3) for h in hs)
    if not y or len(set(y))<2: return None
    X=np.asarray(X); y=np.asarray(y)
    res=minimize(lambda b: (np.logaddexp(0,X@b)-y*(X@b)).sum()+1e-6*np.dot(b[1:],b[1:]), np.array([0.,0.,1.]), jac=lambda b: X.T@(expit(X@b)-y)+2e-6*np.r_[0.,b[1:]], method='BFGS')
    if not np.all(np.isfinite(res.x)) or (not res.success and np.linalg.norm(res.jac,ord=np.inf)>1e-3): raise ValueError('calibration failed: '+str(res.message))
    return res.x

def residual_rows(races):
    """Each season gets calibration fitted strictly on earlier seasons."""
    out=[]
    for s in sorted({season(r['date']) for r in races}):
        cal=fit_calibration([r for r in races if season(r['date'])<s])
        if cal is None: continue
        for r in races:
            if season(r['date']) != s: continue
            hs=eligible(r)
            if len(hs)<4: continue
            raw=np.array([h['raw'] for h in hs]); field=math.log(3/(len(hs)-3))
            p=expit(cal[0]+cal[1]*(raw-raw.mean())+cal[2]*field)
            for h, q in zip(hs,p):
                out.append((h['_intent'],float(h['pos']<=3)-float(q)))
    return out

def shrink(groups):
    """Normal-normal method of moments; noise variance and between-trainer variance from training data."""
    vals=[v for g in groups.values() for v in g]
    if not vals: return 0., {}, 0.
    mean=float(np.mean(vals)); noise=float(np.var(vals,ddof=1)) if len(vals)>1 else 0.
    gs=[v for v in groups.values() if v]
    if len(gs)<2: tau=0.
    else:
        # weighted between-group variation minus its expected sampling variance
        n=np.array([len(g) for g in gs],float); m=np.array([np.mean(g) for g in gs]);
        denom=n.sum()-np.dot(n,n)/n.sum()
        tau=max(0.,float((np.sum(n*(m-mean)**2)-(len(gs)-1)*noise)/denom)) if denom>0 else 0.
    effects={k: mean+(len(v)*tau/(len(v)*tau+noise) if len(v)*tau+noise>0 else 0.)*(float(np.mean(v))-mean) for k,v in groups.items() if v}
    return mean,effects,tau

def fit_actions(rows):
    models={}
    for name in NAMES:
        groups=defaultdict(list); unknown=[]
        for x,res in rows:
            if x['flags'].get(name)==1:
                (groups[x['trainer']] if x.get('trainer') else unknown).append(res)
        # Unknown trainers contribute to the pooled effect but not a trainer deviation.
        if unknown: groups[None]=unknown
        mean,eff,tau=shrink(groups); eff.pop(None,None)
        models[name]=(mean,eff,tau)
    return models

def fit_count(rows, actions):
    positive=[n for n in NAMES if actions[n][0]>0]
    groups=defaultdict(list)
    for x,res in rows:
        count=sum(x['flags'].get(n)==1 for n in positive)
        if count: groups[x.get('trainer')].append((count,res))
    pairs=[pair for group in groups.values() for pair in group]
    if not pairs: return positive,0.,{},0.
    denom=sum(c*c for c,_ in pairs)
    mean=sum(c*r for c,r in pairs)/denom
    noise=sum((r-mean*c)**2 for c,r in pairs)/max(1,len(pairs)-1)
    summaries={t:(sum(c*c for c,_ in g),sum(c*r for c,r in g)/sum(c*c for c,_ in g)) for t,g in groups.items()}
    weights=np.array([v[0] for v in summaries.values()],float)
    slopes=np.array([v[1] for v in summaries.values()],float)
    divisor=weights.sum()-np.dot(weights,weights)/weights.sum()
    tau=max(0.,float((np.sum(weights*(slopes-mean)**2)-(len(weights)-1)*noise)/divisor)) if divisor>0 else 0.
    effects={t:mean+(w*tau/(w*tau+noise) if w*tau+noise>0 else 0.)*(s-mean) for t,(w,s) in summaries.items() if t is not None}
    return positive,float(mean),effects,tau

def scores(r, actions, count_model):
    vals=[]
    for h in r['horses']:
        x=h['_intent']; t=x.get('trainer'); flags=x['flags']
        t1=sum(actions[n][1].get(t,actions[n][0]) for n in NAMES if flags.get(n)==1)
        count=sum(flags.get(n)==1 for n in count_model[0]); t2=count*count_model[2].get(t,count_model[1])
        vals.append((t1,t2))
    v=np.asarray(vals,float)
    return v-v.mean(axis=0)

def fit_beta(races, scores_by_key, arm):
    X=[]; y=[]
    for r in races:
        hs=eligible(r)
        if len(hs)<4: continue
        keys=[key(r,h['n']) for h in hs];
        if any(k not in scores_by_key for k in keys): continue
        raw=np.array([h['raw'] for h in hs]); sc=np.array([scores_by_key[k][arm] for k in keys]); field=math.log(3/(len(hs)-3))
        X.extend(np.column_stack((np.ones(len(hs)),raw-raw.mean(),np.full(len(hs),field),sc)))
        y.extend(int(h['pos']<=3) for h in hs)
    if not X or np.std(np.asarray(X)[:,3])<1e-12: return 0.
    X=np.asarray(X); y=np.asarray(y)
    res=minimize(lambda b: np.logaddexp(0,X@b).sum()-y@(X@b)+1e-6*np.dot(b[1:],b[1:]),np.zeros(4),jac=lambda b: X.T@(expit(X@b)-y)+2e-6*np.r_[0.,b[1:]],method='BFGS')
    if not np.all(np.isfinite(res.x)) or abs(res.x[1])<1e-8 or (not res.success and np.linalg.norm(res.jac,ord=np.inf)>1e-3): raise ValueError('unstable beta fit: '+str(res.message))
    return float(res.x[3]/res.x[1])

def build(races):
    seasons=sorted({season(r['date']) for r in races}); historical_scores={}; diagnostics={}; outs=[[],[]]
    for s in seasons:
        train=[r for r in races if season(r['date'])<s]
        residuals=residual_rows(train); actions=fit_actions(residuals); cm=fit_count(residuals,actions)
        betas=[fit_beta(train,historical_scores,i) for i in range(2)]
        diagnostics[str(s)]={'beta':betas,'positive_actions':cm[0], 'action_effects':{k:{'pooled':v[0],'trainer':v[1],'tau2':v[2]} for k,v in actions.items()},'count_pooled':cm[1],'count_tau2':cm[3]}
        for r in (r for r in races if season(r['date'])==s):
            sc=scores(r,actions,cm)
            for h,v in zip(r['horses'],sc): historical_scores[key(r,h['n'])]=v.tolist()
            for i in range(2):
                c=copy.deepcopy(r); c['arm']='trainer_intent_T'+str(i+1)
                for h,v in zip(c['horses'],sc):
                    h['raw']+=betas[i]*float(v[i]); h.pop('_intent',None)
                c['picks']=[h['n'] for h in sorted(c['horses'],key=lambda h:(-h['raw'],h['n']))]
                outs[i].append(c)
    for s in seasons:
        season_rows=residual_rows([r for r in races if season(r['date'])<=s])
        # Use only this season's outcomes, preserving calibration trained on earlier seasons.
        count=sum(len(eligible(r)) for r in races if season(r['date'])==s and len(eligible(r))>=4)
        isolated=season_rows[-count:] if count and s>min(seasons) else []
        diagnostic=fit_actions(isolated)
        diagnostics[str(s)]['isolated_season_effects']={k:{'pooled':v[0], 'trainer':v[1], 'tau2':v[2]} for k,v in diagnostic.items()}
    return outs,diagnostics,historical_scores

def main(base, feature_path, out):
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    races=load_base(base,load_features(feature_path))
    if len(races)!=3323: raise ValueError(f'incomplete baseline: {len(races)} rows, expected 3323')
    coverage={'races':len(races),'runners':0,'trainer_known':0,'actions':{n:{'known':0,'yes':0} for n in NAMES}}
    for race in races:
        for h in race['horses']:
            x=h['_intent']; coverage['runners']+=1; coverage['trainer_known']+=bool(x.get('trainer'))
            for name in NAMES:
                val=x['flags'].get(name); coverage['actions'][name]['known']+=val is not None; coverage['actions'][name]['yes']+=val==1
    (out/'coverage.json').write_text(json.dumps(coverage,ensure_ascii=False,indent=2))
    top=coverage['actions']['top_jockey']
    quality={'status':'INVALID_DATA' if top['yes']==0 else 'REQUIRES_REVIEW', 'reasons':['top_jockey has no positive observations; registered action cannot be evaluated'] if top['yes']==0 else [], 'top_jockey':top}
    (out/'quality.json').write_text(json.dumps(quality,ensure_ascii=False,indent=2))
    outputs,diag,score=build(races)
    for name,rows in zip(('T1','T2'),outputs):
        with (out/(name+'.jsonl')).open('w') as f:
            for r in rows: f.write(json.dumps(r,ensure_ascii=False)+'\n')
    (out/'fits.json').write_text(json.dumps(diag,ensure_ascii=False,indent=2))
    with (out/'scores.jsonl').open('w') as f:
        for k,v in score.items(): f.write(json.dumps({'key':k,'scores':v},ensure_ascii=False)+'\n')
if __name__=='__main__': main(*sys.argv[1:])
