import sys,json,glob,math,datetime as dt
sys.path[:0]=['.agents/skills/nba','.agents/scripts','.agents/skills/nba/nba_daily_auto']
from nba_daily_auto import nba_ou_sgm as S
O=sys.argv[1]; D=sorted(glob.glob('/Users/imac/wongchoi-scheduler/2026-12-22 NBA Analysis/_prediction_snapshots/*/'))[-1]; items=[]; rat=[]
for f in sorted(glob.glob(O+'/Sportsbet_Odds_*.json')):
    tag=f.split('Odds_')[1][:-5]; odds=json.load(open(f))
    try: side=json.load(open(D+f'Game_{tag}_Full_Analysis.md.market_legs.json'))
    except OSError: print(tag,'冇分析'); continue
    lg=S.legs_for_arm(odds,side,S.BUFFER); q=S.quote_ranked(odds,lg,S.BUFFER)
    print(tag,'合資格腳',len(lg),'組',len(q),[(x['status'],x.get('price'),round(math.prod(l['price'] for l in x['legs']),2)) for x in q])
    for x in q:
        if x['status']=='quoted': x['game_tag']=tag; items.append(x); rat.append(x['price']/math.prod(l['price'] for l in x['legs']))
if rat: import statistics; print('真報價÷乘積 中位',round(statistics.median(rat),3),'n',len(rat),'最低',round(min(rat),3),'最高',round(max(rat),3))
for t in S.select_quoted(items,S.BUFFER): print(t['game_tag'],t['price'],'全中',round(t['p_win'],3),'EV',round(t['ev'],3),[(l['player'],l['stat'],l['side'],l['ou_line'],l['price']) for l in t['legs']])
