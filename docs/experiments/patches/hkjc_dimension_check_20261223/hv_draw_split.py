# -*- coding: utf-8 -*-
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/shared_wong_choi'))
import dimension_check as D, numpy as np
from hkjc_racing_engine import dimensions, scoring
races,_=D.read_dump('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222/v2/base.jsonl')
W={**scoring.MATRIX_WEIGHTS,**scoring.CENTRED_MATRIX_WEIGHTS}; DW=scoring.DEBUT_MATRIX_WEIGHTS
dims=[d for d in dimensions.DIMENSIONS if W.get(d.key) or DW.get(d.key)]
import hkjc_replay_compare_v5 as R
comp=scoring.RACE_SHAPE_CONTEXT_WEIGHTS['sha_tin_draw']; print('ST draw share',comp,'gain',scoring.HAPPY_VALLEY_RACE_SHAPE_V3_SURFACE_GAIN)
rows=[];E=[];P=[]
for r in races:
    if r['awt']: continue
    hs=[h for h in r['horses'] if h.get('pos')]
    if sum(h['pos']<=3 for h in hs)<3: continue
    hv=r['venue']!='沙田'
    raw=np.array([h['raw'] for h in hs]); wt=[(DW if h.get('debut') else W) for h in hs]
    e=np.array([[w.get(d.key,0)*(h['m'].get(d.key,60.)-60) for d in dims] for h,w in zip(hs,wt)])
    dr=np.array([w['race_shape']*(h['f']['draw_score']-60) for h,w in zip(hs,wt)])
    deb=np.array([bool(h.get('debut')) for h in hs]);
    for i,h in enumerate(hs):
        rows.append((r['date'],R.season(r['date']),hv,raw[i]-raw.mean(),R.field_logit(len(hs)),h['pos']<=3,deb[i],len(hs),r['distance'])); E.append(e[i]-e.mean(0));
        rs=e[:,[d.key for d in dims].index('race_shape')]; o=rs-(1. if hv else comp)*dr
        P.append((dr[i]-dr.mean(),o[i]-o.mean()))
date,sea,hv,x,fl,y,deb,n,dist=map(np.array,zip(*rows)); E=np.array(E);P=np.array(P); y=y.astype(float)
E=E[:,E.std(0)>1e-9]; k=[d.key for d in dims if d.key!='trackwork'].index('race_shape'); O=np.delete(E,k,1); ov=x-E.sum(1)
def run(mask,label):
    _,day=np.unique(date[mask],return_inverse=True); nd=day.max()+1; rng=np.random.default_rng(1)
    parts=[]
    for v in (False,True):
        q=hv[mask]==v; X=np.column_stack([np.ones(mask.sum()),fl[mask],ov[mask],O[mask],P[mask]])[q]; B=np.column_stack([np.ones(mask.sum()),fl[mask],x[mask]])[q]
        parts.append((X,B,y[mask][q],day[q]))
    def est(w=None,st=None):
        o=[]
        for i,(X,B,c,d) in enumerate(parts):
            f=D.fit(X,c,None if w is None else w[d],None if st is None else st[i][0]);g=D.fit(B,c,None if w is None else w[d],None if st is None else st[i][1]); o.append((f,g))
        return o
    F=est(); val=lambda o: np.array([[f[-2]/g[2],f[-1]/g[2]] for f,g in o]).ravel()
    b=np.array([val(est(np.bincount(rng.integers(0,nd,nd),minlength=nd).astype(float),F)) for _ in range(300)]); m=val(F); s=b.std(0)
    dd=b[:,2]-b[:,0]
    print(label,int(mask.sum()),'ST draw %.2f±%.2f (現 %.2f) other %.2f±%.2f | HV draw %.2f±%.2f (現 1.00) other %.2f±%.2f | HV−ST draw %.2f±%.2f'%(m[0],1.96*s[0],comp,m[1],1.96*s[1],m[2],1.96*s[2],m[3],1.96*s[3],m[2]-m[0],1.96*dd.std()))
al=np.ones(len(y),bool)
run(al,'all turf'); run(~deb&(n>=10)&(n<=12),'non-debut 10-12')
run(~deb&(dist<=1200),'<=1200'); run(~deb&(dist>1200),'>1200')
for s in sorted(set(sea)): run(sea==s,'season %d'%s)
# forward: draw / other separately at HV and ST
for v,l in ((False,'ST'),(True,'HV')):
    q=hv==v; _,day=np.unique(date[q],return_inverse=True); B=np.column_stack([np.ones(q.sum()),fl[q],x[q]])
    for nm,c in (('draw',[0]),('other',[1]),('both',[0,1])):
        a=D.summary(D.forward(B,np.column_stack([B,P[q][:,c]]),y[q],sea[q]),day,sea[q]); print(l,nm,'%.5f [%.5f,%.5f] p=%.3f'%(a['delta'],a['lo'],a['hi'],a['p']),{k:round(z,5) for k,z in a['seasons'].items()})
