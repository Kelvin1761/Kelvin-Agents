# 角色轉變球員：21:00 盤同開場前最後盤，買大／細結果（描述，11 月開發期，剔留底日）
import json,glob,os,re,unicodedata,collections,pandas as pd,numpy as np
from datetime import date,timedelta
nk=lambda s:re.sub(r'[^a-z]','',re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?','',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()))
b=pd.read_parquet('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player/player_box_2027.parquet',columns=['game_id','game_date','athlete_id','athlete_display_name','minutes','starter','points','rebounds','assists','three_point_field_goals_made'])
b['minutes']=pd.to_numeric(b.minutes,errors='coerce').fillna(0); b=b[b.minutes>0].copy(); b['game_date']=b.game_date.astype(str).str[:10]; b['starter']=b.starter.fillna(False).astype(bool)
b=b.sort_values(['athlete_id','game_date']); G=b.groupby('athlete_id'); R=lambda c,n:G[c].transform(lambda v:v.shift().rolling(n,min_periods=n).mean())
for c in ('minutes','points','rebounds','assists','three_point_field_goals_made'): b['d_'+c]=R(c,3)-R(c,8); b['a_'+c]=R(c,8)
b['prev']=G.starter.shift(); b=b.dropna(subset=['prev'])
b['role']=np.where(b.prev.astype(bool),'S','B'); b['role']+='→'; b['role']+=np.where(b.starter,'S','B')
P={(r.game_date,nk(r.athlete_display_name)):r for r in b.itertuples()}
HO={'2026-10-29','2026-11-01','2026-11-02','2026-11-03'}; out=[]
K=dict(pts='points',reb='rebounds',ast='assists',fg3m='three_point_field_goals_made'); n0=0
for f in sorted(glob.glob(os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/2026-1[01]-*.jsonl'))):
    day=os.path.basename(f)[:10]
    if day in HO or day<'2026-11-05' or day>'2026-11-30': continue
    us=(date.fromisoformat(day)-timedelta(days=1)).isoformat(); g=collections.defaultdict(list)
    for l in open(f):
        if 'ou_two_way' not in l or '"over"' not in l: continue
        x=json.loads(l)
        if x.get('post_tip') or not x.get('complement_price') or x.get('side')!='over' or x['market'] not in K: continue
        g[x['player'],x['market']].append((x['captured_at'],x['ou_line'],x['price'],x['complement_price'],x.get('tip_off')))
    for (pl,m),v in g.items():
        r=P.get((us,nk(pl)))
        if r is None: continue
        v=[z for z in v if not z[4] or z[0]<z[4]]
        if not v: continue
        v.sort(); y=getattr(r,K[m]); e=v[0]; z=v[-1]
        gap=(pd.Timestamp(z[4])-pd.Timestamp(z[0])).total_seconds()/60 if z[4] else np.nan
        for w,q in(('早',e),('尾',z)):
            if y==q[1]: continue
            ov=y>q[1]; out.append((day,r.role,m,w,q[1],q[2]-1 if ov else -1,q[3]-1 if not ov else -1,ov,(1/q[2])/(1/q[2]+1/q[3]),gap,y,r.d_minutes,getattr(r,'d_'+K[m])/max(getattr(r,'a_'+K[m]),.5) if getattr(r,'a_'+K[m])==getattr(r,'a_'+K[m]) else np.nan))
d=pd.DataFrame(out,columns='day role m w line ov un hit q gap y dm dy'.split()); print(d.day.nunique(),'日',len(d))
rng=np.random.default_rng(1)

d=d[d.w=='早'].dropna(subset=['dm','dy']); d['res']=d.hit-d.q
d['m3']=pd.cut(d.dm,[-99,-2,2,99],labels=['分鐘跌≥2','平','分鐘升≥2']); d['y3']=pd.cut(d.dy,[-9,-.2,.2,99],labels=['產量跌','平','產量升'])
def show(by,x):
    for k,z in x.groupby(by,observed=True):
        t=z.groupby('day').agg(o=('ov','sum'),u=('un','sum'),r=('res','sum'),n=('ov','size')).to_numpy(float); i=rng.integers(0,len(t),(3000,len(t))); B=t[i].sum(1); f=lambda j:np.percentile(B[:,j]/B[:,3],[2.5,97.5])
        print(k,len(z),f'買大 {z.ov.mean():+.1%} [{f(0)[0]:+.1%},{f(0)[1]:+.1%}] 買細 {z.un.mean():+.1%} [{f(1)[0]:+.1%},{f(1)[1]:+.1%}] 過線−莊家估 {z.res.mean():+.1%} [{f(2)[0]:+.1%},{f(2)[1]:+.1%}]')
print(d.day.min(),d.day.max(),len(d)); show('m3',d); show('y3',d); show('m',d)
print('雙升'); show(d.assign(z=(d.dm>=2)&(d.dy>=.2)).z,d)
print('逐項 × 分鐘升'); show('m',d[d.dm>=2])
