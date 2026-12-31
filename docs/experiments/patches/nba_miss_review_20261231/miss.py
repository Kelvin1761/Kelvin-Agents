# 用法：miss.py <MM/DD/YYYY> <線上 dashboard-data.json>
# 精選大細逐注翻查：輸注同贏注用同一把尺。描述，唔用嚟調參。
import sys,os,json,glob,collections,datetime as dt,re,unicodedata
import pandas as pd,numpy as np
R=os.path.join(os.path.dirname(os.path.abspath(__file__)),'../../../../.agents/skills/nba'); sys.path[:0]=[R]
import nba_new_base_features as F
raw,src=F.espn_records('2026-27',sys.argv[1] if len(sys.argv)>1 else '12/30/2026',offline=True,names=True)
b=pd.DataFrame(raw); print(src,len(b),b.date.min(),b.date.max(),[c for c in b.columns])
b['MIN']=pd.to_numeric(b.MIN,errors='coerce').fillna(0); b=b[b.MIN>0].copy(); b['k']=b.name.map(F.list_key); b=b.sort_values(['date','game_id']); b['st']=b.starter.map(lambda v:float(v) if v is not None and v==v else np.nan)
b['PRA']=0
P={k:g for k,g in b.groupby('k')}; TG={t:g for t,g in b.groupby('team_abbreviation')}
rec=json.load(open(sys.argv[2]))['sports_feed']['sports']['nba']['tracking']['featured_records']
SN=os.path.expanduser('~/WongChoiData/Wong Choi NBA Analysis/')
def pkg(day,tag,sid):
    for p in (f'{SN}{day} NBA Analysis/_prediction_snapshots/{sid}*/nba_game_data_{tag}.json',):
        g=glob.glob(p)
        if g: return json.load(open(g[0]))
def morning(day):
    p=os.path.expanduser(f'~/WongChoiData/NBA_ESPN_Snapshots/{day}/injuries.json')
    try: j=json.load(open(p))
    except Exception: return {}
    out={}
    for t in j['injuries']:
        for i in t.get('injuries',[]):
            n=(i.get('athlete') or {}).get('displayName')
            if n and F.list_key(n) not in out: out[F.list_key(n)]=(i.get('status') or '',(i.get('longComment') or '')+' '+(i.get('shortComment') or ''))
    return out
rows=[]; skip=collections.Counter()
for r in rec:
    l=r['legs'][0]
    if r['state'] not in('won','lost'): continue
    us=(dt.date.fromisoformat(r['day'])-dt.timedelta(1)).isoformat(); k=F.list_key(l['player']); g=P.get(k)
    if g is None or not (g.date==us).any(): skip['冇box']+=1; continue
    t=g[g.date==us].iloc[-1]; h=g[g.date<us]; h10=h.tail(10); h3=h.tail(3); s={'3PM':'FG3M'}.get(l['stat'],l['stat']); tm=t.team_abbreviation; w=l['why']; e=w.get('expect') or {}
    tg=TG[tm]; prev=tg[tg.date<us]; now=set(tg[tg.date==us].k); lastd=prev.date.max(); lastset=set(prev[prev.date==lastd].k)
    reg={}
    for a,x in prev.groupby('k'):
        x=x.tail(10)
        if len(x)>=3 and x.MIN.mean()>=12 and a!=k and P[a][P[a].date<us].iloc[-1].team_abbreviation==tm: reg[a]=x.MIN.mean()
    pk=pkg(r['day'],r['game_tag'],r['snapshot_id']); inj={}
    if pk:
        for tt,v in (pk.get('injuries') or {}).items(): inj.update({F.list_key(a):F.list_status(z) for a,z in v.items()})
    m1=morning(r['day']); m0=morning(us)
    absent={a:m for a,m in reg.items() if a not in now}
    known=sum(m for a,m in absent.items() if inj.get(a)=='Out'); late=sum(m for a,m in absent.items() if inj.get(a)!='Out')
    late_m=sum(m for a,m in absent.items() if inj.get(a)!='Out' and re.match('out|doubt|susp',m1.get(a,('',''))[0].lower()))
    em=e.get('minutes') or h10.MIN.mean(); rate=(h10[s].sum()/h10.MIN.sum()) if h10.MIN.sum() else 0
    y=l['actual']; line=l['ou_line']; under=l['side']=='under'; sg=1 if under else -1      # sg*（向輸嗰邊）
    cf=y/t.MIN*em; hit3=((h3[s]>line)==under).mean()
    H=h.tail(20); sh=np.nan                                     # 手風：今場實際起手量 × 之前命中率
    if s=='FG3M': sh=t.FG3A*(H.FG3M.sum()+3.5)/(H.FG3A.sum()+10)
    if s=='PTS':
        p3=(H.FG3M.sum()+3.5)/(H.FG3A.sum()+10); a2=H.FGA.sum()-H.FG3A.sum(); p2=(H.FGM.sum()-H.FG3M.sum()+5)/(a2+10); ft=(H.FTM.sum()+4)/(H.FTA.sum()+5)
        sh=3*t.FG3A*p3+2*(t.FGA-t.FG3A)*p2+t.FTA*ft
    team=tg[tg.date==us].MIN.sum(); nxt=morning((dt.date.fromisoformat(r['day'])+dt.timedelta(1)).isoformat())
    won=r['state']=='won'; luck=bool(sh==sh and ((sh<line)==under)!=won); foul=t.PF>=5 and t.MIN<em-3
    hurt=t.MIN<.65*em and bool(re.search('left|depart|exit|did not return|leav',nxt.get(k,('',''))[1].lower())); ot=team>250
    rc=(h.iloc[-1].st!=t.st); rside=(t.st>h.iloc[-1].st)==under and rc
    if won: c='贏'
    elif under and ot and not cf>line: c='1 加時'
    elif not under and foul: c='1 犯規'
    elif not under and hurt: c='1 場中受傷'
    elif luck: c='1 手風（起手量正常）'
    elif rside: c='2 角色轉變（正選／後備）'
    elif under and known>=20: c='3 隊友缺陣（21:00 已知）'
    elif under and late>=12: c='4 隊友缺陣（21:00 後先知）'
    elif (cf<line)==under: c='5 分鐘估錯，冇上面原因'
    elif abs(y-line)<=1.5: c='6 產量差半格至 1.5'
    else: c='7 產量估錯（起手／籃板／助攻機會）'
    rows.append(dict(cls=c,luck=luck,ot=ot,day=r['day'],tag=r['game_tag'],pl=l['player'],s=s,side=l['side'],line=line,y=y,won=r['state']=='won',odds=r['odds'],profit=r['profit'],p=r['p_model'],
      em=em,mn=t.MIN,dm=sg*(t.MIN-em),cfwin=(cf<line)==under,exp10=h10[s].mean(),
      role=f"{int(h.iloc[-1].st) if h.iloc[-1].st==h.iloc[-1].st else '?'}→{int(t.st) if t.st==t.st else '?'}",
      known=known,late=late,late_m=late_m,against3=3-round(hit3*3) if len(h3)==3 else np.nan,trend=sg*(h3.MIN.mean()-h10.MIN.mean()),
      own=inj.get(k,'none'),note=bool(re.search(r'minutes (restriction|limit)|restrict|limited to|ramp',(m0.get(k,('',''))[1]).lower())),first=inj!={}))
d=pd.DataFrame(rows); d.to_csv(os.path.expanduser('~/wt/logs/nbaadv/miss.csv'),index=False); print(len(d),dict(skip),'贏',d.won.sum())
def tab(n,m):
    a,z=d[m],d[~m]; f=lambda x:f'{len(x)} 注 中 {x.won.mean():.1%} 模型估 {x.p.mean():.1%} ROI {x.profit.mean():+.1%}' if len(x) else '0'
    print(f'{n}：有 {f(a)}｜冇 {f(z)}｜輸注中佔 {m[~d.won].mean():.0%}、贏注中佔 {m[d.won].mean():.0%}')
L=d[~d.won]
print('輸注',len(L),'：分鐘多咗／少咗（返去預計分鐘就會贏）',L.cfwin.sum(),'；其餘係每分鐘產量',(~L.cfwin).sum(),'；輸半格內（差 ≤1.5）',((L.y-L.line).abs()<=1.5).sum())
print('贏注返去預計分鐘會變輸',(~d[d.won].cfwin).sum())
tab('分鐘向輸嗰邊差 ≥4',d.dm>=4); tab('角色轉變（向輸嗰邊）',((d.role=='0→1')&(d.side=='under'))|((d.role=='1→0')&(d.side=='over'))); tab('角色任何轉變',d.role.isin(['0→1','1→0']))
tab('21:00 已知主力缺陣 ≥20 分鐘',d.known>=20); tab('21:00 之後先知缺陣 ≥15 分鐘',d.late>=15); tab('　當中朝早 06:30 名單已見',d.late_m>=15)
tab('近 3 場有 2 場以上會輸',d.against3>=2); tab('近 3 場分鐘向輸嗰邊升 ≥2',d.trend>=2); tab('本人喺傷停名單',d.own!='none'); tab('新聞提限制時間',d.note)
tab('買細',d.side=='under')
print(d[~d.won].groupby('cls').agg(n=('won','size'),u=('profit','sum'),dm=('dm','mean')).round(1).to_string()); print('贏注：靠手風先贏',int((d.won&d.luck).sum()),'／有得計手風嘅贏注',int((d.won&d.s.isin(['PTS','FG3M'])).sum()))
print(d.groupby(['s','side']).agg(n=('won','size'),hit=('won','mean'),p=('p','mean'),roi=('profit','mean'),dm=('dm','mean')).round(3).to_string())
