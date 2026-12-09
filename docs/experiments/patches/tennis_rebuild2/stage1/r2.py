"""Exploratory 2022 warm-up / 2023 development; monthly frozen fits."""
import json, math
from collections import defaultdict
from datetime import timedelta
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit
from scipy.sparse import coo_matrix
from run import ROOT, data, History, predict, ll
from kernel import distribution

FEATURES = ['point_logit','elo_logit','sets7','games7','sets14','games14',
            'location_change','surface_change','rank_log','rank_change','age',
            'round','h2h']

def joint_fit(rows, asof):
    players=sorted({m[k] for m in rows for k in ('w','l')})
    surfaces=sorted({m['surface'] for m in rows})
    pi={p:i for i,p in enumerate(players)}; si={s:i for i,s in enumerate(surfaces)}
    n=len(players); width=1+2*n+len(surfaces)
    ii=[]; jj=[]; vv=[]; ys=[]; ns=[]; weights=[]
    for m in rows:
        for server, receiver, (y, total) in ((m['w'],m['l'],m['wp']),(m['l'],m['w'],m['lp'])):
            i=len(ys)
            for j in (0,1+pi[server],1+n+pi[receiver],1+2*n+si[m['surface']]):
                ii.append(i); jj.append(j); vv.append(1.)
            ys.append(y); ns.append(total); weights.append(2**(-(asof-m['date']).days/365))
    if not rows: return lambda player, opponent, surface: .64
    X=coo_matrix((vv,(ii,jj)),shape=(len(ys),width)).tocsr()
    y=np.array(ys); total=np.array(ns); weight=np.array(weights)
    penalty=np.full(width,40.); penalty[0]=0.; penalty[1+2*n:]=100.
    def objective(b):
        z=X@b; prob=expit(z)
        return (np.sum(weight*(total*np.logaddexp(0,z)-y*z)) + .5*np.dot(penalty*b,b),
                X.T@(weight*(total*prob-y))+penalty*b)
    b=np.zeros(width); b[0]=logit(.64)
    fit=minimize(objective,b,jac=True,method='L-BFGS-B',options={'maxiter':300,'ftol':1e-10})
    if not fit.success: raise RuntimeError(f'joint fit {asof}: {fit.message}')
    b=fit.x
    def serve(p, q, s):
        return float(expit(b[0]+(b[1+pi[p]] if p in pi else 0)+(b[1+n+pi[q]] if q in pi else 0)+(b[1+2*n+si[s]] if s in si else 0)))
    return serve

def winprob(a,b): return sum(p for (x,y,_,_),p in distribution(a,b).items() if x>y)
def num(x, default=0.):
    try:
        v=float(x); return v if math.isfinite(v) else default
    except (ValueError,TypeError): return default

def price(row,prefix):
    a=num(row.get(prefix+'W')); b=num(row.get(prefix+'L'))
    return (a,b) if a>1 and b>1 else None

def feats(m,h,history,joint):
    w,l,s,d=m['w'],m['l'],m['surface'],m['date']; raw=m['raw']; odds=m['odds']
    pa,pb=joint(w,l,s),joint(l,w,s); jp=winprob(pa,pb)
    ha,hb=predict(h,w,l,s,d); hp=winprob(ha,hb)
    ep=expit((h.elo[(w,s)]-h.elo[(l,s)])*math.log(10)/400)
    def fatigue(player,days,what):
        return sum(x[what] for x in history[player] if 0<(d-x['date']).days<=days)
    def previous(player,key): return history[player][-1][key] if history[player] else None
    def transition(player,key,current):
        p=previous(player,key); return float(p is not None and p!=current)
    rw=num(odds['WRank'],200); rl=num(odds['LRank'],200)
    def rankchange(player,rank):
        prev=previous(player,'rank'); return math.log(prev/rank) if prev and rank>0 else 0.
    aw=num(raw.get('winner_age'),27); al=num(raw.get('loser_age'),27)
    rnd={'1st Round':1,'2nd Round':2,'3rd Round':3,'4th Round':4,'Quarterfinals':5,'Semifinals':6,'The Final':7}.get(odds['Round'],0)
    h2h=sum((1 if x['won'] else -1) for x in history[w] if x['opponent']==l)
    x=[logit(np.clip(jp,.001,.999)),logit(np.clip(ep,.001,.999))]
    for days in (7,14):
        x.extend(fatigue(w,days,k)-fatigue(l,days,k) for k in ('sets','games'))
    x.extend([transition(w,'location',odds['Location'])-transition(l,'location',odds['Location']),
              transition(w,'surface',s)-transition(l,'surface',s),math.log(rl/rw) if rw>0 and rl>0 else 0,
              rankchange(w,rw)-rankchange(l,rl),aw-al,rnd*(math.log(rl/rw) if rw>0 and rl>0 else 0),h2h])
    return jp,hp,float(ep),x

def residual_fit(rows):
    if len(rows)<30: return lambda x,offset: expit(offset)
    X=np.array([r['x'] for r in rows]); o=np.array([r['offset'] for r in rows])
    # Winners are always first: exact mirrored observations enforce orientation symmetry.
    scale=np.maximum(np.sqrt(np.mean(X*X,axis=0)),1e-6); X=X/scale
    def objective(b):
        z=o+X@b
        return float(np.logaddexp(0,-z).sum()+.5*100*np.dot(b,b)), X.T@(expit(z)-1)+100*b
    fit=minimize(objective,np.zeros(X.shape[1]),jac=True,method='L-BFGS-B')
    if not fit.success: raise RuntimeError(f'residual fit: {fit.message}')
    return lambda x,offset: float(expit(offset+np.dot(np.array(x)/scale,fit.x)))

def run(matches, include_2022=False):
    if any(m['date'].year not in (2022,2023) for m in matches): raise ValueError('outside dev window')
    months=sorted({m['date'].replace(day=1) for m in matches}); h=History(); history=defaultdict(list); train=[]; out=[]
    for month in months:
        past=[m for m in matches if m['date']<month]
        joint=joint_fit(past,month); residual=residual_fit(train)
        days=sorted({m['date'] for m in matches if m['date'].replace(day=1)==month})
        for day in days:
            batch=[m for m in matches if m['date']==day]; new=[]
            for m in batch:
                jp,hp,ep,x=feats(m,h,history,joint); prices={k:price(m['odds'],k) for k in ('PS','B365','Avg','Max')}
                if prices['PS']:
                    a,b=prices['PS']; market=b/(a+b); off=logit(market)
                    rec={'date':str(day),'joint':jp,'heuristic':hp,'elo':ep,'blend':(jp+ep)/2,'market':market,'residual':residual(x,off),'x':x,'offset':off,'prices':prices}
                    new.append(rec)
                    if day.year==2023 or include_2022: out.append(rec)
            train.extend(new)
            for m in batch:
                h.update(m)
                for player,other,won,prefix in ((m['w'],m['l'],True,'W'),(m['l'],m['w'],False,'L')):
                    history[player].append({'date':day,'sets':len(m['score']),'games':sum(a+b for a,b in m['score']), 'location':m['odds']['Location'],'surface':m['surface'],'rank':num(m['odds'][prefix+'Rank'],0),'opponent':other,'won':won})
        print(month, len(past),len(out),flush=True)
    return out

def evaluate(out):
    keys=('joint','heuristic','elo','blend','market','residual'); rng=np.random.default_rng(20261208)
    losses={k:np.array([ll(r[k],1) for r in out]) for k in keys}
    days=sorted({r['date'] for r in out}); indices=[np.array([i for i,r in enumerate(out) if r['date']==d]) for d in days]
    delta=losses['residual']-losses['market']; sums=np.array([delta[ix].sum() for ix in indices]); counts=np.array([len(ix) for ix in indices]); samples=rng.integers(0,len(days),size=(4000,len(days)))
    boot=sums[samples].sum(axis=1)/counts[samples].sum(axis=1)
    comparisons={}
    for a,b in (('joint','heuristic'),('blend','elo'),('blend','market')):
        diff=losses[a]-losses[b]; ds=np.array([diff[ix].sum() for ix in indices])
        comparisons[a+'_minus_'+b]={'estimate':float(diff.mean()), 'ci95':np.quantile(ds[samples].sum(axis=1)/counts[samples].sum(axis=1),[.025,.975]).tolist()}
    bookmaker={}
    for source in ('B365','Avg','Max'):
        rows=[r for r in out if r['prices'][source]]
        bookmaker[source]={'n':len(rows),'devig_logloss':float(np.mean([ll(r['prices'][source][1]/sum(r['prices'][source]),1) for r in rows]))}
    roi={}
    for model in ('joint','blend','residual'):
        for threshold in (0,.02,.05):
            bets=[]
            for r in out:
                p=r['prices']['Max']
                if not p: continue
                for prob,odds,won in ((r[model],p[0],1),(1-r[model],p[1],0)):
                    if prob*odds-1>threshold: bets.append(odds-1 if won else -1.)
            roi[f'{model}_{threshold}']={'bets':len(bets),'roi':float(np.mean(bets)) if bets else None}
    return {'n':len(out),'logloss':{k:float(v.mean()) for k,v in losses.items()},'delta_residual_market':{'estimate':float(delta.mean()),'ci95':np.quantile(boot,[.025,.975]).tolist()},'monthly':{month:{'n':len(ix),'logloss':{k:float(v[ix].mean()) for k,v in losses.items()}} for month in sorted({r['date'][:7] for r in out}) for ix in [[i for i,r in enumerate(out) if r['date'][:7]==month]]},'price_coverage':{k:sum(bool(r['prices'][k]) for r in out) for k in ('PS','B365','Avg','Max')},'roi_max':roi,'bookmakers':bookmaker,'comparisons':comparisons}

def main():
    matches,counts=data(); out=run(matches); result=evaluate(out); result['counts']=dict(counts)
    (ROOT/'r2_results.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    (ROOT/'r2_predictions.jsonl').write_text(''.join(json.dumps(r,sort_keys=True)+'\n' for r in out))
    print(json.dumps(result,indent=2))
if __name__=='__main__': main()
