# 獨贏↔位置 互相有冇額外資訊。擬合 2020–22，判 2023–24；2025–26 唔讀。佣金 NSW/ACT/其他10% VIC8%
import zipfile,os,numpy as np,pandas as pd
from concurrent.futures import ProcessPoolExecutor
H="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/au/betfair-hub-20261223/raw/ANZ_Thoroughbreds_%d.zip"
C="LOCAL_MEETING_DATE STATE_CODE WIN_MARKET_ID SELECTION_ID WIN_RESULT WIN_BSP PLACE_RESULT PLACE_BSP PLACE_BSP_VOLUME PLACE_PREPLAY_VOLUME WIN_PREPLAY_LAST_PRICE_TAKEN PLACE_LAST_PRICE_TAKEN".split()
def har(p,k,g,dl):
    q=p**g; r=p**dl; n=len(p); S1=q.sum(); a=p.copy()
    s=(q/(S1-q))*p; P2=q*(s.sum())-q*s/q*0;
    M=p[:,None]*q[None,:]/(S1-q)[:,None]; np.fill_diagonal(M,0); out=p+M.sum(0)
    if k==3:
        R=r.sum(); D=R-r[:,None]-r[None,:]; W=M/np.maximum(D,1e-9); np.fill_diagonal(W,0)
        t=W.sum(); out=out+r*(t-W.sum(0)-W.sum(1))
    return out
def load(y):
    z=zipfile.ZipFile(H%y); d=pd.concat([pd.read_csv(z.open(n),usecols=C,low_memory=False) for n in z.namelist() if n.lower().endswith('.csv') and 'MACOSX' not in n])
    d=d[d.STATE_CODE.ne('NZ')].drop_duplicates(['WIN_MARKET_ID','SELECTION_ID']); d=d[d.WIN_RESULT.isin(['WINNER','LOSER'])&d.WIN_BSP.gt(1)]
    d['y']=(d.PLACE_RESULT=='WINNER')*1.; d['w']=(d.WIN_RESULT=='WINNER')*1.; d=d.sort_values('WIN_MARKET_ID',kind='stable'); o=[]
    for m,x in d.groupby('WIN_MARKET_ID',sort=False):
        k=int(x.y.sum()); n=len(x)
        if x.w.sum()!=1 or k not in(2,3) or (k==3)!=(n>=8) or x.PLACE_BSP.isna().any() or (x.PLACE_BSP<=1).any(): continue
        p=(1/x.WIN_BSP).values; b=p.sum();
        if not .9<b<1.15: continue
        p=p/b; pb=(1/x.PLACE_BSP).values; x=x.assign(p=p,h=har(p,k,.81,.65),h1=har(p,k,1,1),pb=np.clip(pb*k/pb.sum(),1e-4,.995),k=k,yr=y); o.append(x)
    return pd.concat(o)
if __name__=='__main__':
    with ProcessPoolExecutor(3) as e: d=pd.concat(e.map(load,range(2020,2025)))
    d.to_pickle(os.path.expanduser('~/wt/logs/wp.pkl')); print(len(d),d.groupby('yr').WIN_MARKET_ID.nunique().to_dict(),'har和',d.groupby('WIN_MARKET_ID').h.sum().describe()[['mean','min','max']].to_dict())
