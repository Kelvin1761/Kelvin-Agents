# 11 月真盤口：模型高信心嗰邊（同精選同類）中率按「估得到」因素拆；全部候選，唔止精選。描述。
import json,glob,os,re,unicodedata,collections,pandas as pd,numpy as np
from datetime import date,timedelta
nk=lambda s:re.sub(r'[^a-z]','',re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?','',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()))
b=pd.read_parquet('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player/player_box_2027.parquet',columns=['game_date','athlete_id','athlete_display_name','team_id','minutes','starter','points','rebounds','assists','three_point_field_goals_made','fouls'])
b['minutes']=pd.to_numeric(b.minutes,errors='coerce').fillna(0); b['d']=b.game_date.astype(str).str[:10]; b=b[(b.minutes>0)&(b.d<='2026-11-30')].sort_values(['athlete_id','d']); b['starter']=b.starter.fillna(False).astype(bool)
G=b.groupby('athlete_id'); b['prev']=G.starter.shift(); b['m10']=G.minutes.transform(lambda v:v.shift().rolling(10,min_periods=3).mean())
L21=pd.read_csv(os.path.expanduser('~/wt/logs/nbaabs/v2/list_2100_2027.csv')); L21=L21[L21.date_us<='2026-11-30']; ST={(r.date_us,r.athlete_id):r.status21 for r in L21.itertuples()}; reg={}; ABS={}; KN={}; NW={}; prevset={}
for t,g in b.groupby('team_id'):
    last=set(); days=sorted(g.d.unique()); H=collections.defaultdict(list); 
    for d in days:
        x=g[g.d==d]; now=set(x.athlete_id)
        r={a:np.mean(v[-10:]) for a,v in H.items() if len(v)>=3 and np.mean(v[-10:])>=12}
        for a in now: ABS[d,a]=sum(m for p,m in r.items() if p not in now and p!=a)
        for a in now:
            KN[d,a]=sum(m for p,m in r.items() if p not in now and p!=a and ST.get((d,p))=='Out'); NW[d,a]=sum(m for p,m in r.items() if p not in now and p!=a and p in last)
        last=now
        for a,m in zip(x.athlete_id,x.minutes): H[a].append(m)
P={(r.d,nk(r.athlete_display_name)):r for r in b.itertuples()}

HO={'2026-10-29','2026-11-01','2026-11-02','2026-11-03'}; K=dict(pts='points',reb='rebounds',ast='assists',fg3m='three_point_field_goals_made'); out=[]
for f in sorted(glob.glob(os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/2026-11-*.jsonl'))):
    day=os.path.basename(f)[:10]
    if day in HO or day<'2026-11-05': continue
    us=(date.fromisoformat(day)-timedelta(days=1)).isoformat(); M={}; O={}
    for l in open(f):
        if '"model_obs"' in l and '"production"' in l:
            x=json.loads(l)
            if x['side']=='over' and not x.get('post_tip'): M[x['player'],x['market'],float(x['line'])]=x
        elif 'ou_two_way' in l and '"over"' in l:
            x=json.loads(l)
            if x.get('post_tip') or not x.get('complement_price') or x['market'] not in K: continue
            k=(x['player'],x['market'],float(x['line']))
            if k not in O or x['captured_at']<O[k]['captured_at']: O[k]=x
    for k,o in O.items():
        m=M.get(k); r=P.get((us,nk(k[0])))
        if m is None or r is None or m.get('p_final') is None: continue
        q=(1/o['price'])/(1/o['price']+1/o['complement_price']); p=m['p_final']; y=getattr(r,K[k[1]]); un=p<q
        role=('' if not isinstance(r.prev,bool) else ('升正選' if r.starter and not r.prev else '落後備' if r.prev and not r.starter else '不變'))
        win=(y<o['ou_line']) if un else (y>o['ou_line']); pr=o['complement_price'] if un else o['price']
        out.append(dict(day=day,m=k[1],side='細' if un else '大',edge=abs(p-q),p=1-p if un else p,win=win,roi=pr-1 if win else -1,role=role,abs=ABS.get((us,r.athlete_id),0),kn=KN.get((us,r.athlete_id),0),nw=NW.get((us,r.athlete_id),0),has=(us,r.athlete_id) in KN,dm=r.minutes-r.m10,foul=r.fouls>=5))
d=pd.DataFrame(out); print(len(d),d.day.nunique(),'日')
rng=np.random.default_rng(3)
def L(n,z):
    if len(z)<30: print(f'{n}: {len(z)} 注（太少）'); return
    t=z.groupby('day').agg(r=('roi','sum'),n=('roi','size')).to_numpy(float); B=t[rng.integers(0,len(t),(3000,len(t)))].sum(1); c=np.percentile(B[:,0]/B[:,1],[2.5,97.5]); print(f'{n}: {len(z)} 注 中 {z.win.mean():.1%} 模型估 {z.p.mean():.1%} ROI {z.roi.mean():+.1%} [{c[0]:+.1%},{c[1]:+.1%}]')
for e in (0,.03,.05):
    z=d[d.edge>=e]; print('\n優勢 ≥',e); L('全部',z)
    for s in '細大': L(' 買'+s,z[z.side==s])
    for m in K: L(' 買細 '+m,z[(z.side=='細')&(z.m==m)])
z=d[d.edge>=.03]; print('\n已知開場正選（開場前約半粒鐘先知，唔係 21:00）')
bad=((z.side=='細')&(z.role=='升正選'))|((z.side=='大')&(z.role=='落後備')); good=((z.side=='大')&(z.role=='升正選'))|((z.side=='細')&(z.role=='落後備'))
L(' 轉變唔利嗰邊',z[bad]); L(' 轉變有利嗰邊',z[good]); L(' 剔走唔利後',z[~bad])
print('最終缺陣分鐘（賽後先知上限）'); 
for a,bb in((0,20),(20,50),(50,999)): L(f' 買細・缺陣 {a}–{bb}',z[(z.side=='細')&(z['abs']>=a)&(z['abs']<bb)]); L(f' 買大・缺陣 {a}–{bb}',z[(z.side=='大')&(z['abs']>=a)&(z['abs']<bb)])
bb=z[~z.win]; 
z=z.assign(late=z['abs']-z.kn); u=z[z.side=='細']; print('有 21:00 名單日',sum((us,) and 1 for us in set(k[0] for k in ST)))
print('買細：21:00 已知缺陣'); [L(f' 已知 {a}–{b2}',u[(u.kn>=a)&(u.kn<b2)]) for a,b2 in((0,1),(1,20),(20,50),(50,999))]
print('買細：21:00 後先知（已知 <20）'); [L(f' 後知 {a}–{b2}',u[(u.kn<20)&(u.late>=a)&(u.late<b2)]) for a,b2 in((0,10),(10,25),(25,999))]
print('買細：新缺陣（上場有打今場冇）'); [L(f' 新缺 {a}–{b2}',u[(u.nw>=a)&(u.nw<b2)]) for a,b2 in((0,1),(1,20),(20,40),(40,999))]
print('買細：缺陣 ≥20，但全部係舊缺陣（上場已缺）'); L(' 舊缺',u[(u['abs']>=20)&(u.nw<1)]); L(' 有新缺',u[(u['abs']>=20)&(u.nw>=12)])
for m in K: L(f' {m} 缺≥20',u[(u.m==m)&(u['abs']>=20)]); L(f' {m} 缺<20',u[(u.m==m)&(u['abs']<20)])
h=sorted(u.day.unique())[12]; print('前半／後半（',h,'）'); [L(f' {n} {k}',w[(w['abs']>=20)==(k=="缺≥20")]) for n,w in(('前半',u[u.day<h]),('後半',u[u.day>=h])) for k in('缺≥20','缺<20')]
print('輸注上場時間差 ≥5 分鐘嘅比例',((bb.dm*np.where(bb.side=='細',1,-1))>=5).mean().round(3),'贏注',((z[z.win].dm*np.where(z[z.win].side=='細',1,-1))>=5).mean().round(3)); q=bb[bb.side=='大']; print('買大輸注犯 5 次或以上',q.foul.mean().round(3),'買大贏注',z[(z.win)&(z.side=='大')].foul.mean().round(3))
