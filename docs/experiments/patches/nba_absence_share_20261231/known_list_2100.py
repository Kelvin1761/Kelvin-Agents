import json,glob,os,re,sys,unicodedata,collections
import pandas as pd
A='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player/player_box_2027.parquet'
b=pd.read_parquet(A,columns=['game_id','game_date','athlete_id','athlete_display_name','team_abbreviation','minutes','rebounds'])
b['minutes']=pd.to_numeric(b.minutes,errors='coerce').fillna(0); b['game_date']=b.game_date.astype(str).str[:10]
print('box',b.game_date.min(),b.game_date.max())
nk=lambda s:re.sub(r'[^a-z]','',re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?','',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()))
pk={}
def files():
    # 每場只取 21:00–21:59 最早一份 production 快照
    seen=set(); out=[]
    for f in sorted(glob.glob(os.path.expanduser('~/WongChoiData/Wong Choi NBA Analysis/2026-1*/_prediction_snapshots/2026*-21*/nba_game_data_*.json'))):
        k=(f.split('/')[-4],f.split('/')[-1])
        if k not in seen: seen.add(k); out.append(f)
    print('21:00 快照',len(out)); return out
for f in files():
    try: d=json.load(open(f))
    except ValueError as e: sys.exit(f'{f} 讀唔到：{e}')
    if isinstance(d.get('injuries'),dict):
        t=pd.Timestamp(d['meta']['date']).tz_convert('America/New_York').strftime('%Y-%m-%d'); F={'SAS':'SA','GSW':'GS','NOP':'NO','NYK':'NY','UTA':'UTAH','WAS':'WSH'}
        for sd in('away','home'): x=d['meta'][sd]['abbr']; pk[t,F.get(x,x)]=d
C=collections.Counter(); used=set()
for (t),g in b.groupby('team_abbreviation'):
    games=sorted(set(zip(g.game_date,g.game_id.astype(str))))
    M={k:x.set_index('athlete_id') for k,x in g.assign(gid=g.game_id.astype(str)).groupby('gid')}
    for i,(day,gid) in enumerate(games):
        if i<5 or not('2026-11-04'<=day<='2026-12-07') or (day,t) not in pk: continue
        inj={nk(k):v for tm in pk[day,t]['injuries'].values() if isinstance(tm,dict) for k,v in tm.items()}
        prev=games[max(0,i-10):i]; mins=collections.defaultdict(list); nm={}
        for _,p in prev:
            for a,r in M[p].iterrows():
                nm[a]=r.athlete_display_name
                if r.minutes>0: mins[a].append(r.minutes)
        today=M[gid]; lastg=M[prev[-1][1]]
        for a,m in mins.items():
            if len(m)<3 or sum(m)/len(m)<12: continue
            out=not(a in today.index and today.loc[a].minutes>0); lastout=not(a in lastg.index and lastg.loc[a].minutes>0)
            st=inj.get(nk(nm[a]),'none'); st='Out' if re.search('out|susp|doubt',st,re.I) else('DTD' if re.search('day|quest|prob',st,re.I) else 'none')
            used.add(gid); C[('out' if out else 'play','lastout' if lastout else 'lastplay',st)]+=1
print('隊日',len(pk),'；真正入表場數',len(used))
for k,v in sorted(C.items()): print(k,v)
o=sum(v for k,v in C.items() if k[0]=='out'); print('今場缺陣',o,'名單已寫Out',sum(v for k,v in C.items() if k[0]=='out' and k[2]=='Out')/o,'靠上一場',sum(v for k,v in C.items() if k[0]=='out' and k[1]=='lastout')/o)
n=[(k,v) for k,v in C.items() if k[2]=='Out']; print('寫Out但上陣',sum(v for k,v in n if k[0]=='play')/max(1,sum(v for _,v in n)))
n=[(k,v) for k,v in C.items() if k[1]=='lastout']; print('上場缺陣但今場返',sum(v for k,v in n if k[0]=='play')/max(1,sum(v for _,v in n)))
