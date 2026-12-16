#!/usr/bin/env python3
"""Dev-only B1 walk-forward experiment; never consumes holdout."""
import json, sys, time
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
import run as pre
sys.path.insert(0, str(pre.ROOT / '.agents/skills/shared_racing'))
from eval_metrics import race_metrics

DIMS = ('stability','trainer_signal','sectional','race_shape','horse_health','trackwork','distance_fit','form_line','class_advantage')
W0 = np.array([pre.MATRIX_WEIGHTS.get(k, 0.) for k in DIMS])
FREE = np.array([i for i,k in enumerate(DIMS) if k not in ('trackwork','form_line')])
BUDGET = float(W0[FREE].sum())
LAMBDAS = (0., .01, .1, 1.)

def season(d):
    return int(d[:4]) - (int(d[5:7]) < 9)

def build(rows):
    xs, raws, starts, wins = [], [], [], []
    n = 0
    for r in rows:
        h = r['horses']; winners = [i for i,x in enumerate(h) if x.get('pos') == 1]
        if len(winners) != 1: continue
        mat = np.array([[float(x['m'][k]) for k in DIMS] if not x['debut'] else [0.]*len(DIMS) for x in h])
        xs.append(mat[:,FREE]); raws.extend(float(x['raw']) for x in h)
        starts.append(n); wins.append(n+winners[0]); n += len(h)
    if not starts: raise ValueError('no eligible races')
    return np.concatenate(xs), np.asarray(raws), np.array(starts), np.array(wins)

def objective(params, data, lam):
    X, raw, starts, win = data
    w, beta = params[:-1], params[-1]
    adjusted = raw + X @ (w-W0[FREE])
    z = beta * adjusted
    mx = np.maximum.reduceat(z, starts)
    repeats = np.diff(np.r_[starts, len(z)])
    ex = np.exp(z-np.repeat(mx, repeats)); denom = np.add.reduceat(ex, starts)
    p = ex / np.repeat(denom, repeats)
    loss = np.sum(mx + np.log(denom) - z[win]) / len(starts)
    residual = p.copy(); residual[win] -= 1
    gradw = beta * (X.T @ residual) / len(starts) + 2*lam*(w-W0[FREE])
    gradb = adjusted @ residual / len(starts)
    return float(loss + lam*np.sum((w-W0[FREE])**2)), np.r_[gradw, gradb]

def fit(data, lam):
    t = time.monotonic()
    res = minimize(objective, np.r_[W0[FREE], .1], args=(data,lam), jac=True, method='SLSQP',
        bounds=[(0., BUDGET)]*len(FREE)+[(1e-6,10.)],
        constraints=[{'type':'eq','fun':lambda p: np.sum(p[:-1])-BUDGET,'jac':lambda p: np.r_[np.ones(len(FREE)),0.]}],
        options={'maxiter':500,'ftol':1e-9})
    elapsed=time.monotonic()-t
    if not res.success or abs(sum(res.x[:-1])-BUDGET)>1e-6: raise RuntimeError(f'fit failed {res.message}')
    return res.x, elapsed

def select(rows):
    days = sorted({r['date'] for r in rows}); a=len(days)//3; b=2*len(days)//3
    if a < 1 or b <= a or b >= len(days): raise ValueError('insufficient days for CV')
    folds=[]
    for tr, va in ((days[:a],days[a:b]),(days[:b],days[b:])):
        st=set(tr); sv=set(va)
        folds.append((build([r for r in rows if r['date'] in st]),build([r for r in rows if r['date'] in sv])))
    scores={}; duration=[]
    for lam in LAMBDAS:
        losses=[]
        for train,valid in folds:
            p,t=fit(train,lam); duration.append(t); losses.append(objective(p,valid,0)[0])
        scores[lam]=sum(losses)/len(losses)
    best=min(LAMBDAS,key=lambda l:(scores[l],-l))
    return best,scores,duration

def rescore(row,w):
    hs=[]
    for h in row['horses']:
        x=dict(h)
        if not h['debut']: x['raw']=float(h['raw'])+sum((w[i]-W0[i])*float(h['m'][k]) for i,k in enumerate(DIMS))
        hs.append(x)
    picks=[h['n'] for h in sorted(hs,key=lambda h:(-h['raw'],h['n']))]
    pos={h['n']:h['pos'] for h in hs if h.get('pos')}
    m=race_metrics(picks,[n for n,p in pos.items() if p<=3],actual_pos=pos)
    keys=('gold','gold_strict','good_positional','champion','top3_capture_at5','ndcg_at5','competitive_recall_at5')
    return dict(row,horses=hs,picks=picks,**{k:m.get(k) for k in keys},mean_top3_model_rank=m.get('top3_mean_model_rank'))

def main(base,out):
    print(json.dumps(pre.inspect(base)),flush=True)
    rows=[json.loads(line) for line in open(base)]; rows.sort(key=lambda r:(r['date'],r['meeting'],r['race']))
    days=sorted({r['date'] for r in rows}); byday=defaultdict(list)
    for r in rows: byday[r['date']].append(r)
    output=[]; fits=[]; prior=[]; seasonal=False; previous=None; count=0; w=W0.copy()
    for day in days:
        s=season(day)
        if s>=2021:
            if s!=previous: count=0
            if count==0 or (not seasonal and count%20==0):
                lam,scores,times=select(prior); p,t=fit(build(prior),lam); times.append(t)
                if max(times)>120: seasonal=True
                w=W0.copy(); w[FREE]=p[:-1]
                fits.append(dict(day=day,train_end=prior[-1]['date'],n_train=len(prior),lam=lam,cv=scores,seconds=times,beta=p[-1],weights=dict(zip(DIMS,w.tolist())),seasonal=seasonal))
                print(json.dumps(fits[-1]),flush=True)
            output.extend(rescore(r,w) for r in byday[day]); count+=1
        else: output.extend(byday[day])
        prior.extend(byday[day]); previous=s
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    (out/'candidate.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in output))
    (out/'fits.json').write_text(json.dumps(fits,indent=2))

if __name__=='__main__': main(sys.argv[1],sys.argv[2])
