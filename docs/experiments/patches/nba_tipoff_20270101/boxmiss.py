"""主力（隊伍近10場上陣>=5、平均>=15分鐘）今場 box 冇名：下午5時官方名單話佢乜狀態？box 列齊 active 未？"""
import json,os,sys,collections,pandas as pd
sys.path.insert(0,os.path.expanduser('~/wongchoi-scheduler/.agents/skills/nba'))
from nba_identity import availability_name_key as nk
D='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/'
S={};rep=set()
for l in open(D+'nba-official-injury-20270101/parsed.jsonl'):
    d=json.loads(l)
    if d['err'] or not d['n'] or d['slot']!='05PM': continue
    g='%s/%s/%s'%(d['date'][5:7],d['date'][8:10],d['date'][:4])
    for r in d['rows']:
        if r['game_date']==g: S[d['date'],r['key']]=r['status']; rep.add((d['date'],r['team']))
days={a for a,_ in rep}
for y in range(2022,2027):
    b=pd.read_parquet(D+f'nba-hoopr-20261224/player/player_box_{y}.parquet')
    b=b[(b.season_type==2)&b.athlete_id.notna()]
    b['d']=b.game_date.astype(str).str[:10]; b['m']=pd.to_numeric(b.minutes,errors='coerce').fillna(0)
    cd=b.reason.fillna('').str.upper().str.contains('COACH'); act=b[(b.m>0)|cd].groupby(['game_id','team_id']).size()
    C=collections.Counter(); other=0
    allk=b.groupby('d').athlete_id.agg(set)
    nm=b.drop_duplicates('athlete_id').set_index('athlete_id').athlete_display_name.map(nk)
    for t,g in b.groupby('team_id'):
        gs=g.drop_duplicates('game_id').sort_values('d')[['game_id','d']].values.tolist(); by={k:v for k,v in g.groupby('game_id')}
        for i in range(10,len(gs)):
            if gs[i][1] not in days: continue
            pr=pd.concat([by[x[0]] for x in gs[i-10:i]]); q=pr[pr.m>0].groupby('athlete_id').m.agg(['mean','size']); reg=q[(q['size']>=5)&(q['mean']>=15)].index
            now=by[gs[i][0]].set_index('athlete_id')
            for a in reg:
                st=S.get((gs[i][1],nm[a]),'冇列')
                if a not in now.index: C['box冇名',st]+=1
                elif now.loc[[a]].m.max()>0: C['上陣',st]+=1
                else: C['CD' if 'COACH' in str(now.loc[[a]].reason.iloc[0]).upper() else '明列缺陣',st]+=1
    print(y,'active每隊 中位/5%/1%',act.median(),act.quantile(.05),act.quantile(.01))
    for k in('box冇名','明列缺陣','CD','上陣'):
        z={s:n for (a,s),n in C.items() if a==k}; print('  ',k,sum(z.values()),dict(sorted(z.items(),key=lambda x:-x[1])))
