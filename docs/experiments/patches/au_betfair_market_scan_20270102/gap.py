# 預先寫死：dev 2026-08-05..11-03；之後只印場數，dev 有規則 CI 下界>0 先開。差距＝(第一−第二)/場內SD；門檻只用分佈，唔睇賽果
import json,os,re,sys,numpy as np,pandas as pd
R=json.load(open(os.path.expanduser('~/wt/logs/auscore/base.json')))['races']; H="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/au/betfair-hub-20261223/raw/ANZ_Thoroughbreds_2026_%02d.csv"
nm=lambda s:re.sub(r'[^a-z]','',re.sub(r'\(.*?\)','',str(s).lower()))
b=pd.concat([pd.read_csv(H%m,usecols=['LOCAL_MEETING_DATE','STATE_CODE','RACE_NO','SELECTION_NAME','WIN_RESULT','WIN_BSP','WIN_MARKET_ID','PLACE_RESULT','PLACE_BSP'],low_memory=False) for m in(8,9,10,11)]); b['day']=pd.to_datetime(b.LOCAL_MEETING_DATE,format='mixed').dt.strftime('%Y-%m-%d'); b=b[b.day.between('2026-08-05','2026-11-03')]  # 後段唔入記憶體計算
b['key']=list(zip(pd.to_datetime(b.LOCAL_MEETING_DATE,format='mixed').dt.strftime('%Y-%m-%d'),b.RACE_NO.astype(int),b.SELECTION_NAME.map(nm))); b=b.drop_duplicates('key',keep=False).set_index('key'); SZ=b[b.WIN_RESULT.isin(['WINNER','LOSER'])].groupby('WIN_MARKET_ID').size().to_dict(); B=b.to_dict('index'); o=[];tot=0;part=0
for r in R:
    if not '2026-08-05'<=r['date']<='2026-11-03': continue
    tot+=1; m=[B.get((r['date'],int(r['race']),nm(x['name']))) for x in r['rows']]
    if len(m)<5 or any(v is None or not v['WIN_BSP']>1 for v in m): continue
    if len({v['WIN_MARKET_ID'] for v in m})!=1 or SZ[m[0]['WIN_MARKET_ID']]!=len(m): part+=1; continue
    a=np.array([x['ability'] for x in r['rows']]); s=np.sort(a)[::-1]; i=int(a.argmax()); q=np.array([1/v['WIN_BSP'] for v in m]); v=m[i]
    if sum(z['WIN_RESULT']=='WINNER' for z in m)!=1 or a.std()==0: continue
    o.append(dict(d=r['date'],n=len(m),gap=(s[0]-s[1])/a.std(),gap4=(s[0]-s[1:4].mean())/a.std(),p=q[i]/q.sum(),O=v['WIN_BSP'],P=v['PLACE_BSP'],w=v['WIN_RESULT']=='WINNER',pl=v['PLACE_RESULT']=='WINNER',c=.08 if v['STATE_CODE']=='VIC' else .10))
d=pd.DataFrame(o); dev=d[d.d<='2026-11-03']; g80,g90,h80=dev.gap.quantile(.8),dev.gap.quantile(.9),dev.gap4.quantile(.8); print('語料',tot,'配到',len(d),'dev',len(dev),'唔齊場剔',part,'門檻',round(g80,2),round(g90,2),round(h80,2))
S={'全部第一選':lambda x:x.gap>=0,'1 拋離第二(頭20%)':lambda x:x.gap>=g80,'2 拋離第二(頭10%)':lambda x:x.gap>=g90,'3 拋離二至四(頭20%)':lambda x:x.gap4>=h80,'4 規則1＋BSP≥3':lambda x:(x.gap>=g80)&(x.O>=3),'5 規則1＋≤8匹':lambda x:(x.gap>=g80)&(x.n<=8),'6 規則1＋≥9匹':lambda x:(x.gap>=g80)&(x.n>=9)}
def ci(v,k,z): a=pd.DataFrame({'v':v,'k':k}).groupby('k').v.agg(['sum','size']); m=a['sum'].sum()/a['size'].sum(); return m,z*np.sqrt(((a['sum']-m*a['size'])**2).sum())/a['size'].sum()
ok=[]
for k,f in S.items():
    x=dev[f(dev)]; w=np.where(x.w,(x.O-1)*(1-x.c),-1); y=x[x.P>1]; u=np.where(y.pl,(y.P-1)*(1-y.c),-1); A=ci(w,x.d,1.96); C=ci(u,y.d,1.96); print(f'{k:16s} n={len(x)} 位n={len(y)} 贏{x.w.mean():.3f} 市場估{x.p.mean():.3f} 獨贏ROI {A[0]:+.3f}±{A[1]:.3f} 位置ROI {C[0]:+.3f}±{C[1]:.3f}')
    if A[0]>A[1] or C[0]>C[1]: ok.append(k)
print('dev 過關:',ok or '冇 → 後段唔開')
