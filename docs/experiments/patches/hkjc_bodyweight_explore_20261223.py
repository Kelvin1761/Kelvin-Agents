# 探索描述（dev 四季，睇完先定正式測法）：體重／體重×路程／負磅比 對 混合分嘅入三甲殘差
import gzip,json,re
import numpy as np,pandas as pd
from scipy.optimize import minimize
A="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"; W=A+"scratch/hkjc-surface-credit-20261222/"; H=A+"hkjc-history/parsed/"
ids={}
for l in gzip.open(H+'sectionals.jsonl.gz','rt'):
    r=json.loads(l)
    for h in r['horses']:
        if str(h.get('horse_no')).isdigit(): ids[r['date'],int(r['race_no']),int(h['horse_no'])]=h['horse_id']
runs={}
for l in gzip.open(H+'horses.jsonl.gz','rt'):
    r=json.loads(l)
    for x in r['runs']:
        d=x.get('date','')
        if len(d)==10 and str(x.get('body_wt','')).isdigit() and str(x.get('actual_wt','')).isdigit():
            runs[r['horse_id'],d[6:]+'-'+d[3:5]+'-'+d[:2]]=(int(x['body_wt']),int(x['actual_wt']))
L=[]
for l in open(W+'postblend/current.jsonl'):
    r=json.loads(l)
    if r['date']<'2021-09-01': continue
    hs=[h for h in r['horses'] if h['pos']]; m=np.mean([h['raw'] for h in hs]); n=len(hs)
    for h in hs:
        w=runs.get((ids.get((r['date'],r['race'],int(h['n']))),r['date']))
        L.append((r['date'],r['race'],r['distance'],h['raw']-m,np.log(3/(n-3)) if n>3 else 0,h['pos']<=3,*(w or (np.nan,np.nan))))
d=pd.DataFrame(L,columns='date race dist x g y bw wt'.split()); d['y']=d.y.astype(float)
f=lambda t:np.mean(np.logaddexp(0,t[0]+t[1]*d.x+t[2]*d.g)-d.y*(t[0]+t[1]*d.x+t[2]*d.g))
t=minimize(f,[0,.1,1]).x; d['p']=1/(1+np.exp(-(t[0]+t[1]*d.x+t[2]*d.g))); d['e']=(d.y-d.p)*100
print('匹次',len(d),'有體重',d.bw.notna().mean().round(4)); d=d.dropna().copy(); d['ratio']=d.wt/d.bw*100
g=d.groupby(['date','race']); d['bwr']=d.bw-g.bw.transform('mean'); d['rr']=d.ratio-g.ratio.transform('mean')
rng=np.random.default_rng(0); days=d.date.unique(); 
def ci(s):
    a=s.groupby('date').e.agg(['sum','count']).to_numpy(); b=a[rng.integers(0,len(a),(2000,len(a)))].sum(1); q=np.percentile(b[:,0]/b[:,1],[2.5,97.5]); return f"{s.e.mean():+.1f} [{q[0]:+.1f},{q[1]:+.1f}]"
def slope(s,c,k):
    v=(s[c]-s[c].mean()).to_numpy()/k; q=pd.DataFrame({'date':s.date,'a':v*s.e,'b':v*v}).groupby('date').sum().to_numpy(); o=q[rng.integers(0,len(q),(2000,len(q)))].sum(1); z=np.percentile(o[:,0]/o[:,1],[2.5,97.5]); return f"{q[:,0].sum()/q[:,1].sum():+.2f} [{z[0]:+.2f},{z[1]:+.2f}]"
d['size']=pd.cut(d.bw,[0,1050,1100,1150,1200,2000],labels=['<=1050','1051-1100','1101-1150','1151-1200','>1200'])
print('體重組：匹次、實際入三甲%、模型預期%、殘差pp')
for k,s in d.groupby('size',observed=True): print(k,len(s),round(s.y.mean()*100,1),round(s.p.mean()*100,1),ci(s))
d['db']=pd.cut(d.dist,[0,1200,1650,3000],labels=['<=1200','1400-1650','>=1800'])
print('路程：每重 100 磅（場內比）殘差 pp；另最細／最大組')
for k,s in d.groupby('db',observed=True): print(k,len(s),slope(s,'bwr',100),'｜細(<=1050)',ci(s[s.bw<=1050]),'｜大(>1200)',ci(s[s.bw>1200]))
d['rq']=pd.qcut(d.ratio,5)
print('負磅／體重：')
for k,s in d.groupby('rq',observed=True): print(k,len(s),round(s.y.mean()*100,1),round(s.p.mean()*100,1),ci(s))
print('比率每高 1 個百分點',slope(d,'rr',1)); 
for k,s in d.groupby('db',observed=True): print('  ',k,slope(s,'rr',1))
d['season']=d.date.map(lambda x:int(x[:4])-(int(x[5:7])<9))
for k,s in d.groupby('season'): print(k,'體重/100磅',slope(s,'bwr',100),'比率',slope(s,'rr',1))
