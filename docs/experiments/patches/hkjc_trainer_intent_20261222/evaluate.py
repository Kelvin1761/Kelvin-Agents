#!/usr/bin/env python3
"""Dev-only diagnostics and Holm adjustment; odds read exclusively from dev package."""
import csv, gzip, json, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.special import expit, logit
from scipy.optimize import minimize
import model
ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT/'.agents/skills/hkjc_racing/hkjc_reflector/scripts'),str(ROOT/'.agents/skills/shared_racing/scripts')]
import hkjc_replay_compare_v5 as v5
import market_ruler as market

def odds_index(path):
    out={}; duplicate=set()
    with gzip.open(path,'rt',encoding='utf8',newline='') as f:
        for r in csv.DictReader(f):
            day=r['Date'][:10]
            if day >= '2024-08-01': raise ValueError('dev package contains post-dev result')
            if day < model.LO: continue
            try: k=(day,r['Venue'],int(float(r['RaceNo'])),int(float(r['Rank']))); value=float(r['Odds'])
            except (KeyError,TypeError,ValueError): continue
            if k in out: duplicate.add(k)
            out[k]=value
    for k in duplicate: out.pop(k,None)
    return out

def holm(base, candidates):
    B=v5.load(base); Cs=[v5.load(c) for c in candidates]
    scored=v5.dev_scored_keys(B, sorted(B)); days=sorted({B[k]['date'] for k in scored}); group=defaultdict(list)
    for i,k in enumerate(scored): group[B[k]['date']].append(i)
    effects=[]
    for C in Cs:
        d=[]; ns=[]
        for s in (2021,2022,2023):
            ks=[k for k in B if model.season(B[k]['date'])<s]; pb=v5.fit([B[k] for k in ks]); pc=v5.fit([C[k] for k in ks])
            for k in (k for k in scored if model.season(B[k]['date'])==s):
                lb,n=v5.ll(B[k],pb); lc,_=v5.ll(C[k],pc); d.append((k,lc-lb,n))
        lookup={k:(x,n) for k,x,n in d}; effects.append(np.array([lookup[k][0] for k in scored])); ns=np.array([lookup[k][1] for k in scored])
    rng=np.random.default_rng(0); samples=[[] for _ in Cs]
    for _ in range(v5.BOOTSTRAP):
        idx=np.concatenate([group[days[j]] for j in rng.integers(0,len(days),len(days))])
        for i,d in enumerate(effects): samples[i].append(d[idx].sum()/ns[idx].sum())
    raw=[(1+int((np.asarray(x)>=0).sum()))/(len(x)+1) for x in samples]
    order=np.argsort(raw); adjusted=[None]*len(raw); previous=0.
    for rank,i in enumerate(order):
        previous=max(previous,min(1.,(len(raw)-rank)*raw[i])); adjusted[i]=previous
    return {'method':'paired race-day bootstrap 2000; one-sided empirical p (improvement); plus-one correction; Holm family of two','raw_p':raw,'holm_p':adjusted,'delta_logloss':[float(d.sum()/ns.sum()) for d in effects]}

def describe(base, scores, odds):
    scores={tuple(x['key']):x['scores'] for x in map(json.loads,open(scores))}; records=[]
    for r in map(json.loads,open(base)):
        if model.season(r['date']) not in (2021,2022,2023): continue
        hs=[h for h in r['horses'] if h.get('pos')]; prices=[odds.get((r['date'],str(r.get('venue') or '').replace('AWT',''),int(r['race']),int(h['pos']))) for h in hs]
        q=None
        if len(hs)>=4 and all(p is not None and p>1 for p in prices):
            p=1/np.array(prices); p/=p.sum(); q=market.harville_top3(p)
        surface='沙田泥地' if r.get('awt') else ('跑馬地' if '馬地' in r.get('venue','') else '沙田草地' if '沙田' in r.get('venue','') else '未知')
        for j,h in enumerate(hs):
            records.append({'date':r['date'],'surface':surface,'scores':scores[model.key(r,h['n'])], 'placed':int(h['pos']<=3),'market':float(q[j]) if q is not None else None})
    output={}
    for arm in range(2):
        threshold=float(np.quantile([r['scores'][arm] for r in records],.9))
        selected=[r for r in records if r['scores'][arm]>=threshold]
        groups={}
        for surface in ('全部','沙田草地','沙田泥地','跑馬地','未知'):
            rows=[r for r in selected if surface=='全部' or r['surface']==surface]; matched=[r for r in rows if r['market'] is not None]
            groups[surface]={'runners':len(rows),'place_rate':float(np.mean([r['placed'] for r in rows])) if rows else None,'market_matched':len(matched),'place_rate_matched':float(np.mean([r['placed'] for r in matched])) if matched else None,'market_place_rate':float(np.mean([r['market'] for r in matched])) if matched else None}
        output['T'+str(arm+1)]={'top_decile_threshold':threshold,'tie_policy':'include all tied at threshold','groups':groups}
    return output

def conditional_market(base, score_path, odds):
    """Signal conditional on raw and market place probability, evaluated out of season."""
    scores={tuple(x['key']):x['scores'] for x in map(json.loads,open(score_path))}
    rows=[]
    for r in map(json.loads,open(base)):
        hs=[h for h in r['horses'] if h.get('pos')]
        prices=[odds.get((r['date'],str(r.get('venue') or '').replace('AWT',''),int(r['race']),int(h['pos']))) for h in hs]
        if len(hs)<4 or not all(p is not None and p>1 for p in prices): continue
        p=1/np.array(prices); p/=p.sum(); q=market.harville_top3(p)
        raw=np.array([h['raw'] for h in hs],float); vals=np.array([scores[model.key(r,h['n'])] for h in hs])
        for i,h in enumerate(hs):
            rows.append((r['date'],int(h['pos']<=3),[1.,float(raw[i]-raw.mean()),float(v5.field_logit(len(hs))),float(logit(q[i]))],vals[i]))
    result={}
    for arm in range(2):
        byseason={}; evalrows=[]
        for season in (2021,2022,2023):
            tr=[r for r in rows if model.season(r[0])<season]; te=[r for r in rows if model.season(r[0])==season]
            if not tr or not te: byseason[str(season)]={'status':'insufficient data'}; continue
            X=np.array([r[2] for r in tr]); y=np.array([r[1] for r in tr]); extra=np.array([r[3][arm] for r in tr]); scale=float(np.std(extra))
            def fit(z):
                f=lambda b: float((np.logaddexp(0,z@b)-y*(z@b)).sum()+1e-6*np.dot(b[1:],b[1:]))
                result=minimize(f,np.zeros(z.shape[1]),jac=lambda b: z.T@(expit(z@b)-y)+2e-6*np.r_[0.,b[1:]],method='BFGS')
                if not np.all(np.isfinite(result.x)) or (not result.success and np.linalg.norm(result.jac,ord=np.inf)>1e-3): raise ValueError('market fit failed: '+str(result.message))
                return result.x
            b=fit(X); use=scale>1e-12
            c=fit(np.column_stack([X,extra/scale])) if use else b
            testx=np.array([r[2] for r in te]); testy=np.array([r[1] for r in te]); test_extra=np.array([r[3][arm] for r in te]); z0=testx@b; z1=np.column_stack([testx,test_extra/scale])@c if use else z0
            dl=(np.logaddexp(0,z1)-testy*z1)-(np.logaddexp(0,z0)-testy*z0)
            evalrows.extend((r[0],float(d)) for r,d in zip(te,dl))
            byseason[str(season)]={'train_runners':len(tr),'test_runners':len(te),'signal_coefficient_per_unit':float(c[-1]/scale) if use else None,'signal_training_sd':scale,'delta_logloss_per_runner':float(dl.mean()),'note':'signal unavailable in training' if not use else 'coefficient conditional on market and baseline; descriptive'}
        groups=defaultdict(list)
        for day,d in evalrows: groups[day].append(d)
        days=sorted(groups); rng=np.random.default_rng(0); boot=[]
        for _ in range(2000 if days else 0):
            samples=[v for j in rng.integers(0,len(days),len(days)) for v in groups[days[j]]]
            boot.append(float(np.mean(samples)))
        result['T'+str(arm+1)]={'seasons':byseason,'matched_runners':len(evalrows),'delta_logloss_per_runner':float(np.mean([r[1] for r in evalrows])) if evalrows else None,'day_bootstrap_95ci':list(map(float,np.percentile(boot,[2.5,97.5]))) if boot else None,'note':'negative delta indicates signal improves on raw plus market; market used only for this diagnostic'}
    return result

def correlations(fits):
    out={}
    for name in model.NAMES:
        out[name]={}
        for a,b in [('2020','2021'),('2021','2022'),('2022','2023')]:
            x=fits[a]['isolated_season_effects'][name]['trainer']; y=fits[b]['isolated_season_effects'][name]['trainer']; common=sorted(set(x)&set(y))
            xx=np.array([x[t]-fits[a]['isolated_season_effects'][name]['pooled'] for t in common]); yy=np.array([y[t]-fits[b]['isolated_season_effects'][name]['pooled'] for t in common])
            c=float(np.corrcoef(xx,yy)[0,1]) if len(common)>=3 and np.std(xx)>0 and np.std(yy)>0 else None
            out[name][a+'-'+b]={'n':len(common),'correlation':c,'note':'independent outcome seasons, pooled residual baselines differ; descriptive only'}
    return out

def main(base, outdir, csvpath):
    out=Path(outdir); cand=[str(out/'T1.jsonl'),str(out/'T2.jsonl')]; odds=odds_index(csvpath); market._HK_ODDS=odds
    print('Holm family',flush=True); (out/'holm.json').write_text(json.dumps(holm(base,cand),ensure_ascii=False,indent=2))
    fits=json.loads((out/'fits.json').read_text()); (out/'correlations.json').write_text(json.dumps(correlations(fits),ensure_ascii=False,indent=2))
    (out/'market_signal_residual.json').write_text(json.dumps(conditional_market(base,out/'scores.jsonl',odds),ensure_ascii=False,indent=2))
    (out/'top_decile_surfaces.json').write_text(json.dumps(describe(base,out/'scores.jsonl',odds),ensure_ascii=False,indent=2))
    for name,cp in zip(('T1','T2'),cand):
        print('market ruler',name,flush=True)
        # Assigning _HK_ODDS above prevents market_ruler from scanning any database.
        b=market.load_hkjc(base); c=market.load_hkjc(cp)
        res=market.evaluate(b,c,price_key='sp',score_window=('2021-09-01','2024-07-31'))
        (out/(name+'_market.json')).write_text(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=='__main__': main(*sys.argv[1:])
