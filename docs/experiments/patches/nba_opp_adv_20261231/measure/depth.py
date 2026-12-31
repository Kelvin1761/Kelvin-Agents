# 前一晚 ESPN 陣容表估今場正選準唔準（只睇正選名單，唔睇數據）。美國日 11-04 至 12-07。
import json,glob,os,collections,pandas as pd
R=os.path.expanduser('~/WongChoiData/NBA_ESPN_Snapshots/')
b=pd.read_parquet('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player/player_box_2027.parquet',columns=['game_id','game_date','athlete_id','team_abbreviation','minutes','starter'])
b['minutes']=pd.to_numeric(b.minutes,errors='coerce').fillna(0); b['game_date']=b.game_date.astype(str).str[:10]; b['starter']=b.starter.fillna(False).astype(bool)
days=sorted(os.listdir(R)); print('快照',len(days),days[0],days[-1])
f=glob.glob(R+days[-1]+'/depthchart_CHI.json')[0]; d=json.load(open(f)); print(json.dumps(d)[:500]); print(os.popen(f'ls -la "{R}{days[-1]}" | tail -3').read()); print([x for x in os.listdir(R+days[-1]) if 'depth' not in x][:5])
from datetime import date,timedelta
print('----')
def load(day,team):
    p=R+f'{day}/depthchart_{team}.json'
    if not os.path.exists(p): return None
    try: d=json.load(open(p))['depthchart'][0]['positions']
    except Exception: return None
    s=set()
    for pos in d.values():
        for a in pos['athletes']:
            st=[(i.get('status') or '') for i in a.get('injuries',[])]
            if any(x.lower() in('out','suspension','doubtful') for x in st): continue
            if int(a['id']) in s: continue
            s.add(int(a['id'])); break
    return s
for lag,name in((0,'21:00 已有（當日早上 06:30）'),(1,'比賽朝早 06:30')):
    C=collections.Counter(); T=0
    for t,g in b.groupby('team_abbreviation'):
        gs=sorted(set(zip(g.game_date,g.game_id)))
        for i,(day,gid) in enumerate(gs):
            if i<1 or not '2026-11-04'<=day<='2026-12-07': continue
            sn=load((date.fromisoformat(day)+timedelta(days=lag)).isoformat(),t)
            if not sn: continue
            now=g[(g.game_id==gid)&(g.minutes>0)]; pr=g[(g.game_id==gs[i-1][1])]; ps=set(pr[pr.starter].athlete_id); pp=set(pr[pr.minutes>0].athlete_id)
            if now.starter.sum()!=5: continue
            T+=1
            for r in now.itertuples():
                if r.athlete_id not in pp: continue
                C[('S' if r.athlete_id in ps else 'B')+'→'+('S' if r.starter else 'B'),'估正選' if r.athlete_id in sn else '估後備']+=1
    print('\n',name,'隊場',T)
    for k in('S→S','S→B','B→S','B→B'): print(k,{x:C[k,x] for x in('估正選','估後備')})
    for a,c in(('B','估正選'),('S','估後備')):
        s,bk=C[a+'→S',c],C[a+'→B',c]; print(f'上場{a}、陣容表{c}：今場正選 {s}/{s+bk} = {s/max(1,s+bk):.0%}')
