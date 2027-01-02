import os,numpy as np,pandas as pd
from scipy.optimize import minimize
d=pd.read_pickle(os.path.expanduser('~/wt/logs/dog.pkl')); s=d.LOCAL_MEETING_DATE.astype(str)
iso=s.str.match(r'^\d{4}-'); d['dt']=pd.NaT
d.loc[iso,'dt']=pd.to_datetime(s[iso],format='%Y-%m-%d'); d.loc[~iso,'dt']=pd.to_datetime(s[~iso],format='%d/%m/%Y')
assert d.dt.between('2020-01-01','2024-12-31').all(); print('按年',d.dt.dt.year.value_counts().sort_index().to_dict(),'月數',d.dt.dt.to_period('M').nunique())
d=d[d.STATE_CODE.ne('NZ')].drop_duplicates(['WIN_MARKET_ID','SELECTION_ID']); d=d[d.WIN_RESULT.isin(['WINNER','LOSER'])&d.WIN_BSP.gt(1)]
d['y']=(d.WIN_RESULT=='WINNER')*1.; g=d.groupby('WIN_MARKET_ID'); d=d[g.y.transform('sum').eq(1)&g.y.transform('size').ge(4)].copy()
d['q']=1/d.WIN_BSP; d['p']=d.q/d.groupby('WIN_MARKET_ID').q.transform('sum'); d['lp']=np.log(d.p)
d['pl']=(d.PLACE_RESULT=='WINNER')*1.; d['r']=d.y-d.p; d['box']=d.TAB_NUMBER.clip(1,8).astype(int); d['side']=np.where(d.box<=3,0,np.where(d.box<=5,1,2))
d=d.sort_values(['dt','WIN_MARKET_ID'],kind='stable')
def past(keys,c,shr):   # 嚴格早於今日
    a=d.groupby(keys+['dt'])[c].agg(['sum','size']); k=list(range(len(keys))); cs=a.groupby(level=k).cumsum()-a
    o=(cs['sum']/(cs['size']+shr)).rename('v'); n=cs['size'].rename('n'); j=d.join(pd.concat([o,n],axis=1),on=keys+['dt']); return j.v.values,j.n.values
S=['SELECTION_ID']; F={}
F['dog_resid'],n=past(S,'r',10); F['dog_place'],_=past(S,'pl',10); F['starts']=np.log1p(n); F['price_hist'],_=past(S,'lp',0); F['price_hist']=np.nan_to_num(F['price_hist'])
F['dog_side'],_=past(S+['side'],'r',10); F['track_box'],_=past(['TRACK','DISTANCE','box'],'r',200); F['dog_track'],_=past(S+['TRACK','DISTANCE'],'r',10)
for b in range(2,9): F['box%d'%b]=(d.box==b).values*1.
F['drift']=(np.log(d.WIN_PREPLAY_LAST_PRICE_TAKEN.clip(1.01))-np.log(d.WIN_BSP)).fillna(0).clip(-1,1).values
X=np.column_stack([d.lp.values]+[np.nan_to_num(v) for v in F.values()]); nm=['market']+list(F)
rid=pd.factorize(d.WIN_MARKET_ID)[0]; yr=d.dt.dt.year.values; tr=yr<=2022
mu,sd=X[tr].mean(0),X[tr].std(0); mu[0]=0; sd[0]=1; X=(X-mu)/sd; y=d.y.values
def pack(m): r=pd.factorize(rid[m])[0]; return X[m],y[m],r,r.max()+1
def ll(b,X,y,r,n,g=True):
    e=X@b; mx=np.full(n,-1e9); np.maximum.at(mx,r,e); w=np.exp(e-mx[r]); z=np.bincount(r,w,n); P=w/z[r]
    L=np.bincount(r,y*np.log(np.clip(P,1e-12,1)),n); return (-L.mean(),-(X.T@(y-P))/n) if g else L
T=pack(tr); V=pack(~tr); day=pd.factorize(d.dt.values[~tr])[0]; dr=np.zeros(V[3],int); dr[V[2]]=day
def fit(c): f=lambda b:ll(b,T[0][:,c],*T[1:]); return minimize(f,np.eye(len(c))[0],jac=True,method='L-BFGS-B').x
base=ll(fit([0]),V[0][:,[0]],*V[1:],g=False); print('判場數',V[3],'市場R2',1+base.mean()/np.log(np.bincount(V[2])).mean())
def rep(n,c):
    b=fit(c); D=ll(b,V[0][:,c],*V[1:],g=False)-base; k=np.bincount(dr,D); m=np.bincount(dr); e=1.96*np.sqrt(((k-D.mean()*m)**2).sum())/len(D); print(f'{n:10s} Δll {D.mean():+.5f} ±{e:.5f} ΔR2 {D.mean()/np.log(np.bincount(V[2])).mean():+.5f}'); return b
al=list(range(X.shape[1])); nd=[i for i in al if nm[i]!='drift']
b=rep('全部往績',nd); print(dict(zip([nm[i] for i in nd],b.round(4))))
rep('只檔位',[0]+[i for i in al if nm[i].startswith('box')]+[nm.index('track_box')])
E=V[0][:,nd]@b; w=np.exp(E-E.max()); P=w/np.bincount(V[2],w)[V[2]]; x=d[~tr]; o=x.WIN_BSP.values
for th in (1.0,1.05,1.1,1.2):
  m=(P*o>th)&(o<50); u=np.where(y[~tr][m]==1,o[m]-1,-1.); mk=V[2][m]; net=np.bincount(mk,u,V[3]); cnt=np.bincount(mk,minlength=V[3]); net=np.where(net>0,net*.92,net)  # 佣金按同一市場淨贏扣
  k=pd.DataFrame({'sum':np.bincount(dr,net),'size':np.bincount(dr,cnt)}); R=k['sum'].sum()/max(k['size'].sum(),1); e=1.96*np.sqrt(((k['sum']-R*k['size'])**2).sum())/max(k['size'].sum(),1); u=np.array([R]) if m.sum() else []
  print('EV>',th,'注',m.sum(),'ROI(扣8%)',round(u.mean(),4) if len(u) else None,'±',round(e,4))
