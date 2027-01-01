# -*- coding: utf-8 -*-
"""11 月（剔 holdout）：同一隊，官方美東 17:00 PDF 嘅 Out 對 ESPN 各時段快照嘅 Out。唔讀賽果。"""
import sys,os,json,glob,collections
from pathlib import Path
from datetime import date,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parent))
import build as Z
R=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-official-injury-20270101/season27/pdf')
root=Path.home()/'WongChoiData/Wong Choi NBA Analysis'
T=collections.defaultdict(collections.Counter)
REP=Z.reports(Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-tipmoney-20270101/pm.jsonl'),False)
for us,off in sorted(REP.items()):
    d=(date.fromisoformat(us)+timedelta(1)).isoformat()
    for f in glob.glob(str(root/f'{d} NBA Analysis/_prediction_snapshots/*/nba_game_data_*.json')):
        stem=Path(f).parent.name; hh=stem[9:13]
        s=json.load(open(f)); tip=Z.M._aware(s['meta']['date']); m=json.load(open(Path(f).parent/'manifest.json')); st=Z.M._aware(m['created_at'])
        if tip is None or st>=tip: continue
        slot='21:00' if hh[:2]=='21' else hh[:2]+':'+('30' if hh[2] in '345' else '00')
        for team,x in (s.get('injuries') or {}).items():
            team=Z.canonical_team_abbr(team)
            if team not in off or not isinstance(x,dict): continue
            a=Z.named_out(x); b={k for k,v in off[team].items() if v=='out'}
            T[slot].update(teams=1,both=len(a&b),espn_only=len(a-b),off_only=len(b-a),same=int(a==b))
for k,v in sorted(T.items()): print(k,dict(v),'官方Out捉到%.1f%%'%(100*v['both']/max(1,v['both']+v['off_only'])),'ESPN多報%.1f%%'%(100*v['espn_only']/max(1,v['both']+v['espn_only'])))
print('---主力（截至當日本季場均分鐘，10:00 時段）')
# 場均分鐘用當日之前嘅 box（11 月 dev），只計已過日子
import pandas as pd
raw=collections.defaultdict(dict)
for l in open('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-tipmoney-20270101/pm.jsonl'):
    r=json.loads(l)
    for x in r['rows']: raw[r['date']][x['key']]=x.get('reason') or x.get('note') or ''
box=None
import csv
mins=collections.defaultdict(list)
for f in ['/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player/player_box_2027.parquet']:
    df=pd.read_parquet(f); df=df[['game_date','athlete_display_name','minutes']].dropna(); df=df[df.game_date.astype(str).str[:10]<='2026-11-30']
    for d0,n,m in df.itertuples(index=False): mins[Z.availability_name_key(n)].append((str(d0)[:10],float(m)))
G=collections.Counter(); ex=collections.Counter()
for us,off in sorted(REP.items()):
    d=(date.fromisoformat(us)+timedelta(1)).isoformat()
    for f in glob.glob(str(root/f'{d} NBA Analysis/_prediction_snapshots/*-10*/nba_game_data_*.json')):
        s=json.load(open(f)); tip=Z.M._aware(s['meta']['date']); st=Z.M._aware(json.load(open(Path(f).parent/'manifest.json'))['created_at'])
        if tip is None or st>=tip: continue
        for team,x in (s.get('injuries') or {}).items():
            team=Z.canonical_team_abbr(team)
            if team not in off or not isinstance(x,dict): continue
            a=Z.named_out(x); sx={Z.availability_name_key(n):v for n,v in x.items()}
            for k,v in off[team].items():
                if v!='out': continue
                h=[m for q,m in mins.get(k,[]) if q<us]; avg=sum(h)/len(h) if h else 0
                g='主力≥20分' if avg>=20 else '輪換10–20' if avg>=10 else '邊緣<10'
                G[g,k in a]+=1
                if avg>=20 and k not in a: ex[(sx.get(k,'冇列')[:20] if isinstance(sx.get(k,'冇列'),str) else '?', raw[us].get(k,'')[:25])]+=1
for g in('主力≥20分','輪換10–20','邊緣<10'): y,n=G[g,True],G[g,False]; print(g,'官方Out',y+n,'ESPN已有%.0f%%'%(100*y/max(1,y+n)))
print(ex.most_common(12))
