# 乾淨版：獨贏用原定開跑時間最佳買賣中間價；位置用自己 BSP 限價（on-close limit）。2020–22 擬合、2023–24 判；另逐年
import os,sys,zipfile,numpy as np,pandas as pd
sys.path.insert(0,os.path.expanduser('~/wt/logs')); from wp import har,H
from scipy.optimize import minimize
from concurrent.futures import ProcessPoolExecutor
def part(a):
    y,x=a; z=zipfile.ZipFile(H%y); c=['WIN_MARKET_ID','SELECTION_ID','BEST_AVAIL_BACK_AT_SCHEDULED_OFF','BEST_AVAIL_LAY_AT_SCHEDULED_OFF']
    m=pd.concat([pd.read_csv(z.open(n),usecols=c,low_memory=False) for n in z.namelist() if n.lower().endswith('.csv') and 'MACOSX' not in n]).drop_duplicates(c[:2])
    x=x.merge(m,on=c[:2],how='left',validate='one_to_one'); b,l=x[c[2]],x[c[3]]; x['mid']=np.where((b>1)&(l>=b),2/(1/b+1/l)**1/1,np.nan); x['mid']=np.where((b>1)&(l>=b),2/(1/b+1/l),np.nan); o=[]
    for _,g in x.groupby('WIN_MARKET_ID',sort=False):
        v=1/g.mid.values
        if not np.isfinite(v).all() or not .9<v.sum()<1.1: continue
        o.append(g.assign(pm=v/v.sum(),hm=har(v/v.sum(),int(g.k.iloc[0]),.81,.65)))
    return pd.concat(o)
if __name__=='__main__':
    d=pd.read_pickle(os.path.expanduser('~/wt/logs/wp.pkl')); d=d[~d.WIN_MARKET_ID.isin(d[~np.isfinite(d.PLACE_BSP)].WIN_MARKET_ID)]
    with ProcessPoolExecutor(3) as e: d=pd.concat(e.map(part,[(y,x) for y,x in d.groupby('yr')]))
    print('場',d.groupby('yr').WIN_MARKET_ID.nunique().to_dict())
    k=np.log(d.pm/d.p); print('洩漏檢查 log差 贏馬／輸馬',d.assign(k=k).groupby(['yr','w']).k.mean().unstack().round(4).to_dict('index'))
    L=lambda p:np.log(p/(1-p)); O=d.PLACE_BSP.values; y=d.y.values; day=d.LOCAL_MEETING_DATE.values; c=np.where(d.STATE_CODE=='VIC',.08,.10); bk=np.where(y==1,(O-1)*(1-c),-1.)
    X=np.column_stack([np.ones(len(d)),L(np.clip(1/O,1e-4,.995)),L(np.clip(d.hm,1e-4,.995))])
    def ci(v,k): a=pd.DataFrame({'v':v,'k':k}).groupby('k').v.agg(['sum','size']); m=a['sum'].sum()/a['size'].sum(); return m,1.96*np.sqrt(((a['sum']-m*a['size'])**2).sum())/a['size'].sum()
    for tag,trn,tst in (('主判 23-24',(2020,2021,2022),(2023,2024)),('2021',(2020,),(2021,)),('2022',(2020,2021),(2022,)),('2023',(2020,2021,2022),(2023,)),('2024',(2020,2021,2022,2023),(2024,))):
        tr=d.yr.isin(trn).values; te=d.yr.isin(tst).values
        f=lambda b:((np.logaddexp(0,X[tr]@b)-y[tr]*(X[tr]@b)).mean(),X[tr].T@(1/(1+np.exp(-X[tr]@b))-y[tr])/tr.sum()); b=minimize(f,np.array([0,.5,.5]),jac=True,method='L-BFGS-B').x
        p=1/(1+np.exp(-X@b)); ev=p*(O-1)*(1-c)-(1-p); print(tag,b.round(3),[('EV>%.2f'%t,int(q.sum()))+((tuple(np.round(ci(bk[q],day[q]),3))) if q.sum()>50 else ()) for t in(0,.02,.04) for q in [te&(ev>t)&(O<30)]])
