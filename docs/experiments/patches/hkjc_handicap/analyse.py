#!/usr/bin/env python3
"""EXP-25 dev-only diagnostics; see protocol.md."""
import collections, datetime as dt, gzip, json, re, sys
from pathlib import Path
import numpy as np
from scipy.optimize import minimize_scalar
ROOT=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/early90-dev4')
PACK=ROOT/'pack/corpus'; START='2020-09-01'; END='2024-07-31'
sys.path.insert(0,str(Path(__file__).resolve().parents[4]/'.agents/skills/shared_racing/scripts'))
from market_ruler import harville_top3

def num(v):
    try: return float(v)
    except (TypeError,ValueError): return None

def cards(path):
    text=path.read_text(); out={}
    for block in re.split(r'\n(?=馬號\s*:)',text)[1:]:
        def get(k):
            m=re.search(r'^'+k+r'\s*:\s*(.*?)\s*$',block,re.M); return m.group(1) if m else None
        n=num(get('馬號'))
        if n is not None: out[int(n)]=(get('HKJC馬匹ID'),num(get('負磅')),num(get('評分')))
    return out

def season(d): return int(d[:4])-(d[5:]<'09-01')

def flag_a(runs, date, wt, rating):
    if wt is None or rating is None: return None
    today=dt.date.fromisoformat(date); recent=[]
    for run in runs:
        try: d=dt.datetime.strptime(run['date'],'%d/%m/%Y').date()
        except (KeyError,ValueError,TypeError): continue
        if not 0<(today-d).days<=365: continue
        pos=num(run.get('pos'))
        if pos is not None and 1<=pos<=3: recent.append((d,run))
    if not recent: return None
    recent.sort(key=lambda x:x[0],reverse=True)
    if len(recent)>1 and recent[0][0]==recent[1][0]: return None
    prev=recent[0][1]; w=num(prev.get('actual_wt')); rt=num(prev.get('rating'))
    if w is None or rt is None: return None
    return wt<=w-8 and rating>=rt-5

def estimate(train):
    def loss(b):
        s=0.
        for r in train:
            z=np.array([h['raw'] for h in r['hs']])*b
            for ix in np.argsort([h['pos'] for h in r['hs']])[:3]:
                m=np.max(z); s+=m+np.log(np.exp(z-m).sum())-z[ix]; z[ix]=-np.inf
        return s
    res=minimize_scalar(loss,bounds=(0,2),method='bounded'); return float(res.x)

def stats(rows,key):
    v=[x for x in rows if x[key] is not None]
    return len(v),len({x['race'] for x in v}),len({x['date'] for x in v}),float(np.mean([x['y'] for x in v])) if v else None,float(np.mean([x[key] for x in v])) if v else None

def boot(rows,key):
    days=sorted(set(x['date'] for x in rows)); ix={d:i for i,d in enumerate(days)}; sums=np.zeros((len(days),4))
    for x in rows:
        if x[key] is None: continue
        j=0 if x['flag'] else 2; sums[ix[x['date']],j]+=x['y']-x[key]; sums[ix[x['date']],j+1]+=1
    total=sums.sum(axis=0)
    if min(total[1],total[3])==0:return None
    point=total[0]/total[1]-total[2]/total[3]
    rng=np.random.default_rng(20261222); sampled=sums[rng.integers(0,len(days),(2000,len(days)))].sum(axis=1)
    vals=sampled[:,0]/sampled[:,1]-sampled[:,2]/sampled[:,3]
    p=min(1.,2*min((np.sum(vals<=0)+1)/2001,(np.sum(vals>=0)+1)/2001))
    return [point,*np.quantile(vals,[.025,.975]),p]

def positive_ci(rows, key):
    rows=[x for x in rows if x['flag'] and x[key] is not None]
    if not rows: return None
    days=sorted(set(x['date'] for x in rows)); idx={d:i for i,d in enumerate(days)}
    sums=np.zeros((len(days),2))
    for x in rows:
        sums[idx[x['date']],0]+=x['y']-x[key]; sums[idx[x['date']],1]+=1
    rng=np.random.default_rng(20261222)
    sample=sums[rng.integers(0,len(days),(2000,len(days)))].sum(axis=1)
    v=sample[:,0]/sample[:,1]
    return [float(sums[:,0].sum()/sums[:,1].sum()),*np.quantile(v,[.025,.975])]

def main():
    horses={}
    with gzip.open(PACK/'hk_dev_racing/parsed/horses.jsonl.gz','rt') as f:
        for line in f:
            h=json.loads(line); horses[h['horse_id']]=h.get('runs',[])
    races=[]; counts=collections.Counter(); cache={}
    with (ROOT/'base.jsonl').open() as f:
        for line in f:
            r=json.loads(line); d=r['date']
            if not START<=d<=END: raise ValueError('non-dev baseline')
            c=list((PACK/'replay'/r['meeting']).glob(f"* Race {r['race']} 排位表.md"))
            if len(c)!=1: counts['missing_card']+=1; continue
            cs=cards(c[0]); hs=[h for h in r['horses'] if h.get('pos') and num(h.get('raw')) is not None]
            if len(hs)<4 or sorted(h['pos'] for h in hs)[:3]!=[1,2,3]: counts['bad_result']+=1; continue
            try:
                if d not in cache:
                    p=PACK/'hk_dev_racing/_research_old_season_results'/f'{d}.json'
                    cache[d]=json.loads(p.read_text()) if p.exists() else {}
                rr=cache[d].get(str(r['race']),{}); od={}
                for x in rr.get('results',[]):
                    n=num(x.get('horse_no')); p=num(x.get('pos')); o=num(x.get('win_odds'))
                    if n is not None: od[int(n)]=(p,o)
            except (ValueError,OSError): od={}
            priced=all(h['n'] in od and od[h['n']][0]==h['pos'] and od[h['n']][1] is not None and od[h['n']][1]>1 for h in hs)
            if priced:
                pm=np.array([1/od[h['n']][1] for h in hs]); pm/=sum(pm); qm=harville_top3(pm)
            else: qm=[None]*len(hs); counts['market_unmatched']+=1
            allw=[cs.get(h['n'],(None,None,None))[1] for h in hs]
            valid=all(x is not None for x in allw)
            top=set(sorted(range(len(hs)),key=lambda i:(-allw[i],hs[i]['n']))[:2]) if valid else set()
            out=[]
            for i,h in enumerate(hs):
                hid,w,rt=cs.get(h['n'],(None,None,None))
                a=flag_a(horses.get(hid,[]),d,w,rt)
                b=(i in top) if valid and not r['awt'] and num(r['distance']) is not None and int(r['distance'])>=1600 else (False if valid else None)
                out.append(dict(raw=h['raw'],pos=h['pos'],a=a,b=b,market=qm[i]))
            races.append(dict(date=d,key=f"{d}/{r['meeting']}/{r['race']}",hs=out))
    slopes={}
    for s in range(2020,2024):
        train=[r for r in races if season(r['date'])<s]
        if not train: train=[r for r in races if season(r['date'])==s]
        slopes[s]=estimate(train)
    rows={'a':[],'b':[]}
    for r in races:
        z=np.array([h['raw'] for h in r['hs']])*slopes[season(r['date'])]; z=np.exp(z-max(z)); q=harville_top3(z/z.sum())
        for i,h in enumerate(r['hs']):
            for arm in rows:
                if h[arm] is not None: rows[arm].append(dict(date=r['date'],race=r['key'],flag=bool(h[arm]),y=float(h['pos']<=3),model=float(q[i]),market=h['market']))
    result={'races':len(races),'days':len(set(r['date'] for r in races)),'counts':dict(counts),'slopes':slopes,'arms':{}}
    for arm in rows:
        # Only races where the selected group occurs; H-B compares same race not all other distances.
        rr=rows[arm]; affected={x['race'] for x in rr if x['flag']}; rr=[x for x in rr if x['race'] in affected]
        out={}
        for label,subset in [('all',rr)]+[(str(s),[x for x in rr if season(x['date'])==s]) for s in range(2020,2024)]:
            out[label]={'positive_model_ci':positive_ci(subset,'model'),'positive_market_ci':positive_ci(subset,'market'),'positive_model':stats([x for x in subset if x['flag']],'model'),'control_model':stats([x for x in subset if not x['flag']],'model'),'model_diff':boot(subset,'model'),'positive_market':stats([x for x in subset if x['flag']],'market'),'control_market':stats([x for x in subset if not x['flag']],'market'),'market_diff':boot(subset,'market')}
        result['arms'][arm]=out
    ps=sorted((result['arms'][a]['all']['model_diff'][3],a) for a in rows); prev=0
    for i,(p,a) in enumerate(ps):
        prev=max(prev,min(1.,p*(2-i))); result['arms'][a]['holm']=prev
    print(json.dumps(result,indent=2,ensure_ascii=False))
if __name__=='__main__': main()
