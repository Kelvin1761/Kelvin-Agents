# 「最後成交價」有冇偷睇賽果：控制 BSP 之後，佢仲預測到頭馬幾多（逐年）
import os,numpy as np,pandas as pd
from scipy.optimize import minimize
d=pd.read_pickle(os.path.expanduser('~/wt/logs/wp3.pkl')); d['m']=pd.to_datetime(d.LOCAL_MEETING_DATE,format='mixed',dayfirst=False,errors='coerce').dt.month
for yr,x in d.groupby('yr'):
    r=pd.factorize(x.WIN_MARKET_ID)[0]; n=r.max()+1; X=np.column_stack([np.log(x.p),np.log(x.pl)]); y=x.w.values
    def f(b,c):
        e=X[:,c]@b; mx=np.full(n,-1e9); np.maximum.at(mx,r,e); q=np.exp(e-mx[r]); P=q/np.bincount(r,q,n)[r]; return -(y*np.log(P)).sum()/n,-(X[:,c].T@(y-P))/n
    a=minimize(f,[1.],args=([0],),jac=True); b=minimize(f,[1.,0.],args=([0,1],),jac=True); k=np.log(x.pl/x.p)
    print(yr,'場',n,'BSP係數',a.x.round(3),'BSP+最後價',b.x.round(3),'每場ll升',round(a.fun-b.fun,5),'|log差|>.3 比例',round((k.abs()>.3).mean(),4),'贏馬平均差',round(k[y==1].mean(),4),'輸馬',round(k[y==0].mean(),4))
