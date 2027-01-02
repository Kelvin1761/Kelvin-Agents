import sys,os,numpy as np,pandas as pd
w=sys.argv[1]; d=pd.read_pickle(os.path.expanduser('~/wt/logs/%s.pkl'%w))
d=d[d.STATE_CODE.ne('NZ')]; d=d.drop_duplicates(['WIN_MARKET_ID','SELECTION_ID'])
d=d[d.WIN_RESULT.isin(['WINNER','LOSER'])&d.WIN_BSP.gt(1)]; d['y']=(d.WIN_RESULT=='WINNER')*1.
g=d.groupby('WIN_MARKET_ID'); d=d[g.y.transform('sum').eq(1)&g.y.transform('size').ge(4)].copy(); g=d.groupby('WIN_MARKET_ID')
d['q']=1/d.WIN_BSP; d['bk']=g.q.transform('sum'); d=d[d.bk.between(.9,1.15)].copy(); g=d.groupby('WIN_MARKET_ID')
print(w,'races',g.ngroups,'field',round(g.size().mean(),2),'BSP book',round(g.bk.first().mean(),4))
v=g.agg(bsp=('WIN_BSP_VOLUME','sum'),pre=('WIN_PREPLAY_VOLUME','sum'),pl=('PLACE_PREPLAY_VOLUME','sum'),b=('BACK_MARKET_PERCENTAGE_AT_SCHEDULED_OFF','first'),l=('LAY_MARKET_PERCENTAGE_AT_SCHEDULED_OFF','first')); print('volume $ quantiles\n',v.quantile([.1,.5,.9]).round(3).to_string())
d['p']=d.q/d.bk; print('fav hit',round(d[g.WIN_BSP.rank(method='first').reindex(d.index)==1].y.mean(),4),'R2',round(1-(-np.log(d[d.y==1].p)).sum()/np.log(g.size()).sum(),4))
day=d.LOCAL_MEETING_DATE
def roi(x,c):  # back／lay（按負債）每注，扣佣
    b=np.where(x.y==1,(x.WIN_BSP-1)*(1-c),-1); l=np.where(x.y==1,-(x.WIN_BSP-1),1-c); return b,l
def ci(v,k):
    s=pd.DataFrame({'v':v,'k':k.values}).groupby('k').v.agg(['sum','size']); m=s['sum'].sum()/s['size'].sum(); e=s['sum']-m*s['size']; return m,1.96*np.sqrt((e**2).sum())/s['size'].sum()
def row(n,x):
    b0,_=roi(x,0); b,l=roi(x,.08); m,e=ci(b0,x.LOCAL_MEETING_DATE); m1,_=ci(b,x.LOCAL_MEETING_DATE); m2,e2=ci(l,x.LOCAL_MEETING_DATE)
    print(f'{n:14s} n={len(x):7d} 實{x.y.mean():.4f} 價{x.p.mean():.4f} back0%={m:+.3f}±{e:.3f} back8%={m1:+.3f} lay8%每注={m2:+.3f}±{e2:.3f} 每$負債={(l.sum()/(x.WIN_BSP-1).sum()):+.4f}')
for a,b in zip([1,2,3,4,6,10,20,50,100],[2,3,4,6,10,20,50,100,1001]): row(f'{a}-{b}',d[(d.WIN_BSP>a)&(d.WIN_BSP<=b)])
if w=='dog':
    for k,x in d[d.TAB_NUMBER.le(8)].groupby('TAB_NUMBER'): row('box%d'%k,x)
    for k,x in d.groupby('STATE_CODE'): row(k,x)
