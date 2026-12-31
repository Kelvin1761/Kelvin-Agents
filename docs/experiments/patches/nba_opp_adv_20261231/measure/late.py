# 角色轉變球員：21:00 盤同開場前最後盤，買大／細結果（描述，11 月開發期，剔留底日）
import json,glob,os,re,unicodedata,collections,pandas as pd,numpy as np
from datetime import date,timedelta
nk=lambda s:re.sub(r'[^a-z]','',re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?','',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()))
b=pd.read_parquet('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player/player_box_2027.parquet',columns=['game_id','game_date','athlete_id','athlete_display_name','minutes','starter','points','rebounds','assists','three_point_field_goals_made'])
b['minutes']=pd.to_numeric(b.minutes,errors='coerce').fillna(0); b=b[b.minutes>0].copy(); b['game_date']=b.game_date.astype(str).str[:10]; b['starter']=b.starter.fillna(False).astype(bool)
b=b.sort_values(['athlete_id','game_date']); b['prev']=b.groupby('athlete_id').starter.shift(); b=b.dropna(subset=['prev'])
b['role']=np.where(b.prev.astype(bool),'S','B'); b['role']+='→'; b['role']+=np.where(b.starter,'S','B')
P={(r.game_date,nk(r.athlete_display_name)):r for r in b.itertuples()}
HO={'2026-10-29','2026-11-01','2026-11-02','2026-11-03'}; out=[]
K=dict(pts='points',reb='rebounds',ast='assists',fg3m='three_point_field_goals_made'); n0=0
for f in sorted(glob.glob(os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/2026-1[01]-*.jsonl'))):
    day=os.path.basename(f)[:10]
    if day in HO or day<'2026-11-05': continue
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
            ov=y>q[1]; out.append((day,r.role,m,w,q[1],q[2]-1 if ov else -1,q[3]-1 if not ov else -1,ov,(1/q[2])/(1/q[2]+1/q[3]),gap,y))
d=pd.DataFrame(out,columns='day role m w line ov un hit q gap y'.split()); print(d.day.nunique(),'日',len(d))
rng=np.random.default_rng(1)
for (ro,w),x in d.groupby(['role','w']):
    c='un' if ro=='S→B' else 'ov'; s=x.groupby('day')[c].agg(['sum','count']).to_numpy(); i=rng.integers(0,len(s),(2000,len(s))); bb=s[i].sum(1); ci=np.percentile(bb[:,0]/bb[:,1],[2.5,97.5])
    print(ro,w,'注',len(x),'平均線',round(x.line.mean(),2),'實際',round(x.y.mean(),2),'過線',f'{x.hit.mean():.1%}','莊家估',f'{x.q.mean():.1%}',('買細' if c=='un' else '買大')+' ROI',f'{x[c].mean():+.1%} [{ci[0]:+.1%},{ci[1]:+.1%}]','尾盤距開場中位(分)',round(x.gap.median()))
