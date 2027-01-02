# 2020–2024 only；2025–26 留做確認
import zipfile,sys,io,os,numpy as np,pandas as pd
from concurrent.futures import ProcessPoolExecutor
A="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"
G=A+"research/betfair-greyhounds-20270102/raw/ANZ_Greyhounds_%d.zip"; H=A+"au/betfair-hub-20261223/raw/ANZ_Thoroughbreds_%d.zip"
C="LOCAL_MEETING_DATE TRACK STATE_CODE RACE_NO WIN_MARKET_ID DISTANCE SELECTION_ID TAB_NUMBER WIN_RESULT WIN_BSP PLACE_RESULT PLACE_BSP WIN_BSP_VOLUME WIN_PREPLAY_LAST_PRICE_TAKEN WIN_PREPLAY_VOLUME PLACE_BSP_VOLUME PLACE_PREPLAY_VOLUME BEST_AVAIL_BACK_AT_SCHEDULED_OFF BEST_AVAIL_LAY_AT_SCHEDULED_OFF BACK_MARKET_PERCENTAGE_AT_SCHEDULED_OFF LAY_MARKET_PERCENTAGE_AT_SCHEDULED_OFF".split()
def load(a):
    t,y=a; z=zipfile.ZipFile(t%y); o=[]
    for n in z.namelist():
        if not n.lower().endswith('.csv') or 'MACOSX' in n: continue
        d=pd.read_csv(z.open(n),usecols=lambda c:c in C,low_memory=False); o.append(d)
    return pd.concat(o)
if __name__=='__main__':
    w=sys.argv[1]; t,ys=(G,range(2020,2025)) if w=='dog' else (H,(2023,2024))
    with ProcessPoolExecutor(3) as p: d=pd.concat(p.map(load,[(t,y) for y in ys]))
    d.to_pickle(os.path.expanduser('~/wt/logs/%s.pkl'%w)); print(w,len(d),d.LOCAL_MEETING_DATE.min(),d.LOCAL_MEETING_DATE.max(),d.WIN_RESULT.value_counts().to_dict())
    print(d.isna().mean().round(3).to_dict())
