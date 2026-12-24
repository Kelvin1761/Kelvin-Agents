"""對帳：公開歷史檔 對 自己 ESPN 快取（只睇 ≤2026-11-30、剔四個留底日）。"""
import sys,json,glob,os,pandas as pd,numpy as np
D,C=sys.argv[1:3]
B={'2026-10-29','2026-11-01','2026-11-02','2026-11-03'}
rows=[]
for f in glob.glob(C+'/*.json'):
    g=json.load(open(f)); d=str(g.get('date'))
    if d>'2026-11-30' or d in B: continue
    gid=str(g.get('event_id') or os.path.basename(f)[:-5])
    for p in g['players']:
        rows.append((gid,str(p['espn_id']),d,p['MIN'],p['PTS'],p['REB'],p['AST'],p['TOV'],p.get('FG3M'),p.get('OREB')))
own=pd.DataFrame(rows,columns='game_id athlete_id date MIN PTS REB AST TOV FG3M OREB'.split())
q=pd.concat([pd.read_parquet(f'{D}/player/player_box_{y}.parquet') for y in (2026,2027)])
q=q[q.athlete_id.notna()&(q.minutes.fillna(0)>0)]
q=q.assign(game_id=q.game_id.astype(str),athlete_id=q.athlete_id.astype('int64').astype(str))
own=own[own.MIN>0]
print('自己',len(own),own.game_id.nunique(),own.date.min(),own.date.max())
q=q[q.game_id.isin(own.game_id)]
m=own.merge(q,on=['game_id','athlete_id'],how='outer',indicator=True)
print(m._merge.value_counts().to_dict(),'公開檔有嘅場',q.game_id.nunique())
b=m[m._merge=='both']
for a,c in dict(MIN='minutes',PTS='points',REB='rebounds',AST='assists',TOV='turnovers',FG3M='three_point_field_goals_made',OREB='offensive_rebounds').items():
    x=(pd.to_numeric(b[a])-b[c]).abs(); print(a,'唔同',int((x>1e-6).sum()),'缺',int(x.isna().sum()),'最大',x.max())
print('日期唔同',int((b.date.astype(str)!=b.game_date.astype(str)).sum()))
allq=[]
for y in range(2002,2027):
    p=pd.read_parquet(f'{D}/player/player_box_{y}.parquet'); a=p[p.minutes.fillna(0)>0]
    s=pd.read_parquet(f'{D}/team/team_box_{y}.parquet')
    g=a.groupby(['game_id','team_id']).agg(pts=('points','sum'),mn=('minutes','sum'),sc=('team_score','first'))
    dup=int(a.duplicated(['game_id','athlete_id']).sum())
    pts3=int((a.points!=2*(a.field_goals_made-a.three_point_field_goals_made)+3*a.three_point_field_goals_made+a.free_throws_made).sum())
    allq.append((y,a.game_id.nunique(),len(a),dup,int((g.pts!=g.sc).sum()),int((g.mn<235).sum()),pts3,round(a.offensive_rebounds.isna().mean(),3),round(a.points.sum()/len(g),1),int(a.athlete_id.isna().sum()),int(p.reason.notna().sum()) if 'reason' in p else -1))
print(pd.DataFrame(allq,columns='季 場 行 重複 隊分唔等於球員和 分鐘唔夠235 得分公式唔對 進攻籃板缺 每隊平均分 冇ID 原因種類'.split()).to_string())
p=pd.read_parquet(f'{D}/player/player_box_2026.parquet'); print(p[p.did_not_play].reason.value_counts().head(25)); print(p.groupby(['did_not_play','active']).size())
