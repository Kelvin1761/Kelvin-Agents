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
import collections
sys_runs=collections.defaultdict(list)
for l in gzip.open(H+'horses.jsonl.gz','rt'):
    r=json.loads(l)
    for x in r['runs']:
        t=x.get('date',''); v=x.get('venue_track','')
        if len(t)==10 and v[:2] in('沙田','跑馬') and str(x.get('distance','')).isdigit():
            p=re.match(r'\d+',str(x.get('pos',''))); sys_runs[r['horse_id']].append((t[6:]+'-'+t[3:5]+'-'+t[:2],int(x['distance']),int(p.group()) if p else None))
def kind(hid,date,today):
    # 同 distance_move.home_distance 一樣：近一仗唔計「近仗跑過」；上名或者上上仗／再前一仗 ±100 米
    q=sorted((x for x in sys_runs.get(hid,[]) if x[0]<date),reverse=True)
    if not q: return None
    ch=today-q[0][1]; near=lambda x:abs(x[1]-today)<=100
    proven=any(near(x) and x[2] and x[2]<=3 for x in q); recent=any(near(x) for x in q[1:3])
    return ch,proven,proven or recent
L=[]
for l in open(W+'postblend/current.jsonl'):
    r=json.loads(l)
    if r['date']<'2021-09-01': continue
    hs=[h for h in r['horses'] if h['pos']]; m=np.mean([h['raw'] for h in hs]); n=len(hs)
    for h in hs:
        w=kind(ids.get((r['date'],r['race'],int(h['n']))),r['date'],int(r['distance']))
        L.append((r['date'],r['race'],r['distance'],h['raw']-m,np.log(3/(n-3)) if n>3 else 0,h['pos']<=3,*(w or (np.nan,False,False))))
d=pd.DataFrame(L,columns='date race dist x g y ch proven home'.split()); d['y']=d.y.astype(float)
f=lambda t:np.mean(np.logaddexp(0,t[0]+t[1]*d.x+t[2]*d.g)-d.y*(t[0]+t[1]*d.x+t[2]*d.g))
t=minimize(f,[0,.1,1]).x; d['p']=1/(1+np.exp(-(t[0]+t[1]*d.x+t[2]*d.g))); d['e']=(d.y-d.p)*100
rng=np.random.default_rng(0); days=d.date.unique(); 
def ci(s):
    a=s.groupby('date').e.agg(['sum','count']).to_numpy(); b=a[rng.integers(0,len(a),(2000,len(a)))].sum(1); q=np.percentile(b[:,0]/b[:,1],[2.5,97.5]); return f"{s.e.mean():+.1f} [{q[0]:+.1f},{q[1]:+.1f}]"

d=d.dropna(subset=['ch']).copy(); d['proven']=d.proven.astype(bool); d['home']=d.home.astype(bool)
print('有上仗匹次',len(d)); d['season']=d.date.map(lambda x:int(x[:4])-(int(x[5:7])<9))
def row(n,s): print(n,len(s),round(s.y.mean()*100,1),round(s.p.mean()*100,1),ci(s),'｜各季',[(int(k),len(v),round(v.e.mean(),1)) for k,v in s.groupby('season')])
print('組：匹次 實際% 預期% 殘差pp')
for n,m in (('大幅增程 ≥400',d.ch>=400),('大幅減程 ≥400',d.ch<=-400)):
    row(n+' 返首本(引擎定義)',d[m&d.home]); row(n+' 其中曾上名',d[m&d.proven]); row(n+' 非首本',d[m&~d.home])
row('路程變化 <400',d[d.ch.abs()<400])
