# 正式計法（封存 21:00 快照）對研究真名單表：L 25 欄逐格比。只比特徵，唔讀賽果。
import sys,os,json,glob,time,datetime as dt,collections,pandas as pd
R=os.path.join(os.path.dirname(os.path.abspath(__file__)),'../../../../.agents/skills/nba'); sys.path[:0]=[R]
import nba_new_base_features as F, nba_availability
from pathlib import Path
import nba_espn_league as E
S=pd.read_csv(os.path.expanduser('~/wt/logs/nbaabs/v2/s27real/table/feat.2027.csv')).set_index(['date','player_id'])
cols=[c for c in F.L_COLS] if hasattr(F,'L_COLS') else [c for c in S if 'lvac' in c or 'ldelta' in c]
C=collections.Counter(); bad=[]; seen=set(); T=[]
for day in sys.argv[1:]:
    for f in sorted(glob.glob(os.path.expanduser(f'~/WongChoiData/Wong Choi NBA Analysis/{day} NBA Analysis/_prediction_snapshots/{(dt.date.fromisoformat(day)-dt.timedelta(1)).strftime("%Y%m%d")}-21*/nba_game_data_*.json'))):
        tag=os.path.basename(f)
        if tag in seen: continue
        seen.add(tag); p=json.load(open(f)); m=p['meta']; nb=p.get('new_base') or {}
        us=dt.date.fromisoformat(nb['game_day']) if nb.get('game_day') else dt.date.fromisoformat(day)-dt.timedelta(1)
        at=(m.get('availability') or {}).get('team_captured_at') or {}
        now=max(dt.datetime.fromisoformat(v.replace('Z','+00:00')) for v in at.values()) if at else None
        if not now: C['冇名單時間']+=1; continue
        ids={}
        for s in('home','away'): ids[s]={'abbreviation':m[s]['abbr'],'id':m[s].get('id') or m[s].get('team_id')}
        if not ids['home']['id']:
            tm=F.load_prior(None)[2]; inv={v:k for k,v in tm.items()} if isinstance(next(iter(tm.values())),str) else tm
            for s in ids: ids[s]['id']=inv.get(F.canonical_team_abbr(ids[s]['abbreviation']))
        t0=time.time(); b=F.game_context(m['roster_season'],(us-dt.timedelta(1)).strftime('%m/%d/%Y'),us,{'season':{'type':2},**ids},p['players'],offline=True,absence=dict(injuries=p['injuries'],captured=at,now=now,tip=m['date'])); T.append(time.time()-t0)
        a=b.get('absence') or {}; C['base:'+b['status']]+=1; C['abs:'+str(a.get('status'))]+=1
        for team,pl in (a.get('features') or {}).items():
            for pid,v in pl.items():
                k=(us.isoformat(),int(pid))
                if k not in S.index: C['研究表冇']+=1; continue
                r=S.loc[k]; w=0
                for c in cols:
                    x=float('%.3g'%float(v[c])); y=float('%.3g'%float(r[c]))
                    if abs(x-y)>max(1e-9,abs(y)*.011): w+=1; bad.append((k,team,c,x,y))
                C['行同' if not w else '行唔同']+=1
print(cols[:3],len(cols)); print(dict(C)); print('每場秒數 最長',round(max(T),1) if T else None)
g=collections.Counter((b[0][0],b[1]) for b in bad); print('唔同嘅隊日',len(g),g.most_common(8)); print(bad[:10])
q=pd.DataFrame(bad,columns='k team c pkg res'.split()); q['d']=(q.pkg-q.res).abs()
sd=S[cols].std(); q['z']=q.d/q.c.map(sd); print(q.groupby('c').agg(n=('z','size'),med=('z','median'),mx=('z','max')).sort_values('mx',ascending=False).round(3).head(12).to_string())
print('各列最大差（標準差）分佈',q.groupby(['k','team']).z.max().describe().round(3).to_dict())
print(q.sort_values('z',ascending=False).drop_duplicates('team').head(8).to_string())
