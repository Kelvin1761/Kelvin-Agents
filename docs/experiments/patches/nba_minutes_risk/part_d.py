#!/usr/bin/env python3
"""EXP-20261218-10 Part D: recalibrate leg p with minutes risk; rerun EXP-08 selection. Dev only."""
import csv, importlib.util, json, os, sys
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'; os.environ['OMP_NUM_THREADS']='1'
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
ROOT=Path(__file__).resolve().parent; EXP=ROOT.parent
spec=importlib.util.spec_from_file_location('part_c',ROOT/'part_c.py'); C=importlib.util.module_from_spec(spec); sys.modules['part_c']=C; spec.loader.exec_module(C)
spec=importlib.util.spec_from_file_location('edge_replay',EXP/'nba_sgm_edge/replay.py'); E=importlib.util.module_from_spec(spec); sys.modules['edge_replay']=E; spec.loader.exec_module(E)
lg=lambda p:np.log(p/(1-p))
def X(rows,inter):
    z=lg(np.clip([r[0] for r in rows],.001,.999)); r=np.array([r[1] for r in rows])
    return np.column_stack([z,r,z*r]) if inter else np.column_stack([z,r])
def fit(rows,y,inter): return LogisticRegression(C=1e6,max_iter=2000).fit(X(rows,inter),y)
def ll(p,y): p=np.clip(p,1e-6,1-1e-6); return -(y*np.log(p)+(1-y)*np.log(1-p))
def main():
    risk={}
    for r in csv.DictReader((ROOT/'risk_2026_27.csv').open()): risk[(r['date'],C.nm(r['player_name']))]=float(r['risk'])
    rk=lambda d,l: risk.get((d,C.nm(l['key'][0])))
    frozen=json.loads((EXP/'nba_sgm_edge/frozen.json').read_text()); T=frozen['threshold']; water=frozen['water']
    pre,_,_=E.collect(E.START,E.SPLIT)
    tr=[(l['p'],rk(g['day'],l),g['day'],l['y']) for g in pre for l in g['legs'] if l['y'] is not None and rk(g['day'],l) is not None]
    y=np.array([t[3] for t in tr]); grp=[t[2] for t in tr]; rows=[(t[0],t[1]) for t in tr]
    cv={}
    for inter in (False,True):
        L=[]
        for a,b in GroupKFold(5).split(rows,y,grp):
            m=fit([rows[i] for i in a],y[a],inter); L.append(ll(m.predict_proba(X([rows[i] for i in b],inter))[:,1],y[b]))
        cv[inter]=float(np.concatenate(L).mean())
    inter=cv[True]<cv[False]-1e-4; m=fit(rows,y,inter)
    # baseline in-sample ref
    cv_old=float(ll(np.array([r[0] for r in rows]),y).mean())
    fz={'n_train':len(tr),'cv_logloss_M0':cv[False],'cv_logloss_M1':cv[True],'cv_logloss_p_final':cv_old,'chosen':'M1' if inter else 'M0','coef':m.coef_.tolist(),'intercept':m.intercept_.tolist()}
    (ROOT/'part_d_frozen.json').write_text(json.dumps(fz,indent=2))
    # ---- second half, once
    post,_,_=E.collect(E.SPLIT+timedelta(days=1),E.END)
    def newp(day,l):
        r=rk(day,l)
        return None if r is None else float(m.predict_proba(X([(l['p'],r)],inter))[:,1][0])
    ev=[(g['day'],int(l['y']),l['p'],newp(g['day'],l)) for g in post for l in g['legs'] if l['y'] is not None and newp(g['day'],l) is not None]
    d=np.array([e[1] for e in ev]); po=np.array([e[2] for e in ev]); pn=np.array([e[3] for e in ev]); days=[e[0] for e in ev]
    lo,ln=ll(po,d),ll(pn,d); bo,bn=(po-d)**2,(pn-d)**2
    by=defaultdict(list)
    for i,x in enumerate(days): by[x].append(i)
    D=sorted(by); rng=np.random.default_rng(20261218); dl=[];db=[]
    for _ in range(2000):
        idx=np.concatenate([by[D[i]] for i in rng.integers(0,len(D),len(D))]); dl.append((ln[idx]-lo[idx]).mean()); db.append((bn[idx]-bo[idx]).mean())
    def cal(p):
        o=[]
        for i in range(10):
            k=(p>=i/10)&((p<(i+1)/10) if i<9 else (p<=1)); o.append({'bin':i,'n':int(k.sum()),'pred':float(p[k].mean()) if k.any() else None,'actual':float(d[k].mean()) if k.any() else None})
        return o
    leg={'n':len(d),'ll_old':float(lo.mean()),'ll_new':float(ln.mean()),'ll_diff':float((ln-lo).mean()),'ll_ci95':[float(x) for x in np.quantile(dl,[.025,.975])],
         'brier_old':float(bo.mean()),'brier_new':float(bn.mean()),'brier_diff':float((bn-bo).mean()),'brier_ci95':[float(x) for x in np.quantile(db,[.025,.975])],'cal_old':cal(po),'cal_new':cal(pn)}
    # ---- selection
    post2=[{**g,'legs':[{**l,'p':(newp(g['day'],l) if newp(g['day'],l) is not None else l['p'])} for l in g['legs']]} for g in post]
    s0,_,_=E.select(post,water,T); s1,_,_=E.select(post2,water,T)
    pdays=[str(E.SPLIT+timedelta(days=i)) for i in range(1,(E.END-E.SPLIT).days+1)]
    def per(sl):
        o=defaultdict(lambda:[0.0,0,0])
        for s in sl:
            if s['hit'] is not None: o[s['day']][0]+=s['hit']*s['odds']-1; o[s['day']][1]+=1; o[s['day']][2]+=s['hit']
        return o
    q0,q1=per(s0),per(s1)
    def roi(q,ds):
        n=sum(q[x][1] for x in ds); return sum(q[x][0] for x in ds)/n if n else np.nan
    dd=[]
    for _ in range(2000):
        ds=[pdays[i] for i in rng.integers(0,len(pdays),len(pdays))]; dd.append(roi(q1,ds)-roi(q0,ds))
    def sm(sl):
        ok=[s for s in sl if s['hit'] is not None]
        return {'slips':len(sl),'settled':len(ok),'hits':int(sum(s['hit'] for s in ok)),'hit_rate':float(np.mean([s['hit'] for s in ok])) if ok else None,'ev_ub':float(np.mean([s['hit']*s['odds']-1 for s in ok])) if ok else None}
    sel={'original':sm(s0),'p_new':sm(s1),'ev_diff':float(roi(q1,pdays)-roi(q0,pdays)),'ev_ci95':[float(x) for x in np.nanquantile(dd,[.025,.975])],
         'same_slips':sum(1 for a in s0 for b in s1 if a['tag']==b['tag'] and a['day']==b['day'] and {l['key'] for l in a['legs']}=={l['key'] for l in b['legs']})}
    res={'frozen':fz,'leg_eval':leg,'selection':sel,'PASS':bool(leg['ll_ci95'][1]<0 and sel['ev_ci95'][0]>0)}
    (ROOT/'part_d_results.json').write_text(json.dumps(res,indent=2)); print(json.dumps(res,indent=2))
if __name__=='__main__': main()
