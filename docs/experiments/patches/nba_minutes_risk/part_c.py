#!/usr/bin/env python3
"""EXP-20261218-10 Part C: minutes-risk x leg hit. Dev only (<= 2026-12-07). Read-only."""
import csv, importlib.util, json, os, sys, unicodedata
from collections import defaultdict, Counter
from datetime import date, timedelta
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'; os.environ['OMP_NUM_THREADS']='1'
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT=Path(__file__).resolve().parent; EXP=ROOT.parent
DATA=Path.home()/'WongChoiData/Wong Choi NBA Analysis'
LEGS=ROOT.parents[2]/'audits/patches/nba_sgm_audit/legs.csv'
P0,P1='2026-10-25','2026-12-07'; SPLIT='2026-11-15'; CUR0='2026-10-01'

def nm(s): return ''.join(c for c in unicodedata.normalize('NFKD',str(s).casefold()) if c.isalnum() and ord(c)<128)

def load():
    vals=defaultdict(set); names={}
    for folder in sorted(DATA.glob('????-??-?? NBA Analysis')):
        ds=folder.name[:10]
        if not '2026-10-21'<=ds<=P1: continue
        for f in folder.glob('nba_game_data_*.json'):
            for team in json.loads(f.read_text()).get('players',{}).values():
                for p in team:
                    pid=p.get('player_id'); log=(p.get('gamelog') or {}).get('season_log') or {}
                    if not pid: continue
                    names[str(pid)]=p.get('name') or names.get(str(pid),'')
                    arr=[log.get(k,[]) for k in ('dates','MIN','season_types')]
                    if len({len(x) for x in arr})!=1: continue
                    for d,m,t in zip(*arr):
                        if not isinstance(d,str) or t!='Regular Season': continue
                        if not ('2025-10-21'<=d<='2026-04-12' or '2026-10-21'<=d<=P1): continue
                        try: m=float(m)
                        except (TypeError,ValueError): continue
                        if np.isfinite(m) and m>=0: vals[(str(pid),d)].add(m)
    hist=defaultdict(list); conflicts=0
    for (pid,d),v in sorted(vals.items(),key=lambda x:x[0][1]):
        if len(v)!=1: conflicts+=1; continue
        m=next(iter(v))
        if m>0: hist[pid].append((d,m))
    return hist,names,conflicts

def feats(basis,day,last_day):
    arr=np.array([x[1] for x in basis]); rec=arr[-10:]; gap=min((date.fromisoformat(day)-date.fromisoformat(last_day)).days,14)
    sl=float(np.polyfit(np.arange(len(rec)),rec,1)[0]); avg=float(arr.mean())
    return [arr[-3:].mean(),rec.mean(),sl,rec.std()/rec.mean(),len(arr),int(gap==1),gap,int(rec.mean()>=28),avg],avg

def basis_for(h,day):
    """h = all prior games (both seasons, chronological). 2026-27: current-season games if >=10,
    else pad with the most recent prior-season games to reach 10 (avg over that 10)."""
    if day>=CUR0:
        cur=[x for x in h if x[0]>=CUR0]
        return cur if len(cur)>=10 else h[-10:]
    return [x for x in h if x[0]<CUR0]

def build_samples(hist):
    S=[]
    for pid,g in hist.items():
        for i,(day,m) in enumerate(g):
            if i==0: continue
            b=basis_for(g[:i],day)
            if len(b)<10: continue
            x,avg=feats(b,day,g[i-1][0]); S.append((day,pid,x,int(m<.8*avg)))
    return sorted(S)

def predict_all(hist,names,S):
    days=[]; d=date.fromisoformat(P0)
    while str(d)<=P1: days.append(str(d)); d+=timedelta(days=1)
    rows=[]
    for day in days:
        tr=[s for s in S if s[0]<day]
        m=make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000)).fit([s[2] for s in tr],[s[3] for s in tr])
        X=[];ids=[]
        for pid,g in hist.items():
            h=[x for x in g if x[0]<day]
            if not h or (date.fromisoformat(day)-date.fromisoformat(h[-1][0])).days>60: continue
            b=basis_for(h,day)
            if len(b)<10: continue
            X.append(feats(b,day,h[-1][0])[0]); ids.append(pid)
        if X:
            for pid,p in zip(ids,m.predict_proba(X)[:,1]): rows.append((day,pid,names.get(pid,''),float(p)))
    return rows

def boot_diff(items,sel,B=2000,seed=20261218):
    """items: list of (day,hit,flag). diff = hit rate(flag) - hit rate(not flag), day-clustered."""
    by=defaultdict(list)
    for d,h,f in items: by[d].append((h,f))
    D=sorted(by); st=np.array([[sum(h for h,f in by[d] if f),sum(1 for h,f in by[d] if f),sum(h for h,f in by[d] if not f),sum(1 for h,f in by[d] if not f)] for d in D],float)
    def diff(a):
        if a[1]==0 or a[3]==0: return np.nan
        return a[0]/a[1]-a[2]/a[3]
    rng=np.random.default_rng(seed); dr=[]
    for _ in range(B):
        a=st[rng.integers(0,len(D),len(D))].sum(0); dr.append(diff(a))
    tot=st.sum(0); lo,hi=np.nanquantile(dr,[.025,.975])
    return {'n_flag':int(tot[1]),'hit_flag':tot[0]/tot[1] if tot[1] else None,'n_rest':int(tot[3]),'hit_rest':tot[2]/tot[3] if tot[3] else None,'diff':diff(tot),'ci95':[float(lo),float(hi)]}

def group_report(items,thr_src=None):
    """items (day,hit,risk). top-10/20% by quantile of risk within items."""
    r=np.array([x[2] for x in items]); out={}
    for q,lab in ((.9,'top10'),(.8,'top20')):
        t=float(np.quantile(r,q)); out[lab]={'thr':t,**boot_diff([(d,h,int(k>=t)) for d,h,k in items],None)}
    return out

def main():
    hist,names,conf=load(); S=build_samples(hist)
    rows=predict_all(hist,names,S)
    with (ROOT/'risk_2026_27.csv').open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['date','player_id','player_name','risk']); w.writerows(rows)
    risk={}
    for d,pid,n,p in rows: risk[(d,nm(n))]=p
    res={'samples':len(S),'players':len(hist),'conflict_player_dates':conf,'pred_rows':len(rows),'pred_days':len({r[0] for r in rows})}
    # ---- (a) EXP-07 tracked legs
    seen={}; prod_only={}; allrows=0
    for r in csv.DictReader(LEGS.open()):
        if not P0<=r['date']<=P1 or r['hit'] not in ('0','1'): continue
        allrows+=1
        k=(r['date'],r['game_tag'],nm(r['player']),r['family'],r['line'],r['side'])
        seen.setdefault(k,r)
        if 'production' in r['source_kind'].split('|') and 'final_refresh' not in r['source_kind'] and 'morning_update' not in r['source_kind']: prod_only.setdefault(k,r)
    def match(tab,over_only=False):
        its=[];un=0
        for k,r in tab.items():
            if over_only and r['side']!='over': continue
            p=risk.get((r['date'],k[2]))
            if p is None: un+=1; continue
            its.append((r['date'],int(r['hit']),p))
        return its,un
    a={'raw_settled_rows':allrows,'unique_legs':len(seen),'production_only_unique_legs':len(prod_only)}
    for lab,tab,oo in (('all_unique',seen,False),('all_unique_over',seen,True),('production_only',prod_only,False)):
        its,un=match(tab,oo); a[lab]={'matched':len(its),'unmatched':un,'overall_hit':float(np.mean([x[1] for x in its])),'days':len({x[0] for x in its}),**group_report(its)}
    res['A_exp07']=a
    # ---- (b)/5 EXP-08
    spec=importlib.util.spec_from_file_location('edge_replay',EXP/'nba_sgm_edge/replay.py'); E=importlib.util.module_from_spec(spec); sys.modules['edge_replay']=E; spec.loader.exec_module(E)
    frozen=json.loads((EXP/'nba_sgm_edge/frozen.json').read_text()); T=frozen['threshold']; water=frozen['water']
    pre,_,_=E.collect(E.START,E.SPLIT); post,_,_=E.collect(E.SPLIT+timedelta(days=1),E.END)
    def rk(day,l): return risk.get((day,nm(l['key'][0])))
    pre_r=[rk(g['day'],l) for g in pre for l in g['legs']]; pre_m=[x for x in pre_r if x is not None]
    thr=float(np.quantile(pre_m,.9))
    res['B_exp08']={'first_half_legs':len(pre_r),'first_half_matched':len(pre_m),'thr_top10_firsthalf':thr}
    post_legs=[l for g in post for l in g['legs']]; res['B_exp08']['second_half_candidate_legs']=len(post_legs); res['B_exp08']['second_half_matched']=sum(rk(g['day'],l) is not None for g in post for l in g['legs'])
    slips0,_,_=E.select(post,water,T)
    sel=[(s['day'],int(l['y']),rk(s['day'],l)) for s in slips0 for l in s['legs'] if l['y'] is not None]
    selm=[x for x in sel if x[2] is not None]; res['B_exp08']['selected_legs_settled']=len(sel); res['B_exp08']['selected_matched']=len(selm)
    res['B_exp08']['selected_groups']=group_report(selm) if len(selm)>10 else None
    res['B_exp08']['selected_vs_firsthalf_thr']=boot_diff([(d,h,int(p>=thr)) for d,h,p in selm],None)
    # candidates (all post legs with y) hit rates too
    cand=[(g['day'],int(l['y']),rk(g['day'],l)) for g in post for l in g['legs'] if l['y'] is not None and rk(g['day'],l) is not None]
    res['B_exp08']['candidates_groups']=group_report(cand); res['B_exp08']['candidates_vs_firsthalf_thr']=boot_diff([(d,h,int(p>=thr)) for d,h,p in cand],None)
    # ---- 5 rerun selection with drop
    post2=[{**g,'legs':[l for l in g['legs'] if not ((rk(g['day'],l) or -1)>=thr)]} for g in post]
    slips1,_,_=E.select(post2,water,T)
    post_days=[str(E.SPLIT+timedelta(days=i)) for i in range(1,(E.END-E.SPLIT).days+1)]
    def per_day(slips):
        o=defaultdict(lambda:[0.0,0]);
        for s in slips:
            if s['hit'] is None: continue
            o[s['day']][0]+=s['hit']*s['odds']-1; o[s['day']][1]+=1
        return o
    p0,p1=per_day(slips0),per_day(slips1)
    def roi(d,ds,which):
        n=sum(d[x][1] for x in ds); return sum(d[x][0] for x in ds)/n if n else np.nan
    rng=np.random.default_rng(20261218); dr=[];d0=[];d1=[]
    for _ in range(2000):
        ds=[post_days[i] for i in rng.integers(0,len(post_days),len(post_days))]
        a0,a1=roi(p0,ds,0),roi(p1,ds,1); d0.append(a0); d1.append(a1); dr.append(a1-a0)
    def sm(sl):
        ok=[s for s in sl if s['hit'] is not None]; return {'slips':len(sl),'settled':len(ok),'hits':sum(s['hit'] for s in ok),'hit_rate':float(np.mean([s['hit'] for s in ok])),'ev_ub':float(np.mean([s['hit']*s['odds']-1 for s in ok]))}
    res['rule5']={'original':sm(slips0),'drop_top10':sm(slips1),'ev_diff':roi(p1,post_days,1)-roi(p0,post_days,0),'ev_diff_ci95':[float(x) for x in np.nanquantile(dr,[.025,.975])],
      'orig_ci95':[float(x) for x in np.nanquantile(d0,[.025,.975])],'new_ci95':[float(x) for x in np.nanquantile(d1,[.025,.975])],
      'slips_with_dropped_legs':sum(1 for s in slips0 if any((rk(s['day'],l) or -1)>=thr for l in s['legs']))}
    (ROOT/'part_c_results.json').write_text(json.dumps(res,indent=2,default=float)); print(json.dumps(res,indent=2,default=float))
if __name__=='__main__': main()
