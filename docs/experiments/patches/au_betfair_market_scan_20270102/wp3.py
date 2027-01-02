import os,sys,numpy as np,pandas as pd
sys.path.insert(0,os.path.expanduser('~/wt/logs')); from wp import har
from scipy.optimize import minimize
from concurrent.futures import ProcessPoolExecutor
def part(x):
    o=[]
    for m,g in x.groupby('WIN_MARKET_ID',sort=False):
        v=1/g.WIN_PREPLAY_LAST_PRICE_TAKEN.values
        if not np.isfinite(v).all() or not .85<v.sum()<1.25: continue
        o.append(g.assign(hl=har(v/v.sum(),int(g.k.iloc[0]),.81,.65),pl=v/v.sum()))
    return pd.concat(o)
if __name__=='__main__':
    d=pd.read_pickle(os.path.expanduser('~/wt/logs/wp.pkl')); print('位置BSP無限',int(np.isinf(d.PLACE_BSP).sum())); bad=d[~np.isfinite(d.PLACE_BSP)].WIN_MARKET_ID.unique(); d=d[~d.WIN_MARKET_ID.isin(bad)]
    with ProcessPoolExecutor(3) as e: d=pd.concat(e.map(part,[x for _,x in d.groupby('yr')]))
    d.to_pickle(os.path.expanduser('~/wt/logs/wp3.pkl'))
    L=lambda p:np.log(p/(1-p)); y=d.y.values; day=d.LOCAL_MEETING_DATE.values; c=np.where(d.STATE_CODE=='VIC',.08,.10); O=d.PLACE_BSP.values
    def ci(v,k): a=pd.DataFrame({'v':v,'k':k}).groupby('k').v.agg(['sum','size']); m=a['sum'].sum()/a['size'].sum(); return m,1.96*np.sqrt(((a['sum']-m*a['size'])**2).sum())/a['size'].sum()
    bk=np.where(y==1,(O-1)*(1-c),-1.)
    def run(tag,h,own,trn,tst):   # own＝只用自己個位置 BSP（限價單做得到）
        X=np.column_stack([np.ones(len(d)),L(np.clip(1/O,1e-4,.995)) if own else L(d.pb.values),L(np.clip(h,1e-4,.995))]); tr=d.yr.isin(trn).values; te=d.yr.isin(tst).values
        f=lambda b:((np.logaddexp(0,X[tr]@b)-y[tr]*(X[tr]@b)).mean(),X[tr].T@(1/(1+np.exp(-X[tr]@b))-y[tr])/tr.sum()); b=minimize(f,np.array([0,.5,.5]),jac=True,method='L-BFGS-B').x
        p=1/(1+np.exp(-X@b)); ev=p*(O-1)*(1-c)-(1-p); r=[]
        for t in(0,.02,.04):
            q=te&(ev>t)&(O<30); r.append('EV>%.2f n=%d %+.3f±%.3f'%((t,q.sum())+ci(bk[q],day[q])) if q.sum()>50 else 'EV>%.2f n=%d'%(t,q.sum()))
        print(tag,b.round(3),' | '.join(r)); return p,ev,te
    run('兩邊BSP(理想)',d.h.values,False,[2020,2021,2022],[2023,2024])
    p,ev,te=run('落得到:獨贏最後成交+位置限價',d.hl.values,True,[2020,2021,2022],[2023,2024])
    for yt in(2021,2022,2023,2024): run('逐年 %d'%yt,d.hl.values,True,list(range(2020,yt)),[yt])
    q=te&(ev>0)&(O<30); x=d[q].assign(r=bk[q],O=O[q]); print('位價分布',x.O.quantile([.1,.5,.9]).tolist(),'獨贏價',x.WIN_BSP.quantile([.1,.5,.9]).tolist(),'位BSP成交',x.PLACE_BSP_VOLUME.quantile([.1,.5,.9]).round().tolist(),'中',x.y.mean().round(3))
    print(x.groupby(pd.cut(x.O,[1,1.3,1.6,2,3,5,30])).r.agg(['size','mean']).round(3).T.to_string()); print(x.groupby('STATE_CODE').r.agg(['size','mean']).round(3).T.to_string())
