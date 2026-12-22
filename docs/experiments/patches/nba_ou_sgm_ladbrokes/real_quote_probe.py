import sys,json,glob,math,time,statistics,datetime as dt
B='/private/tmp/wc-nba-three/.agents/'
sys.path[:0]=[B+'skills/nba',B+'scripts',B+'skills/nba/nba_daily_auto']
sys.path.append('/private/tmp/wc-nba-lb/.agents/skills/nba')
from nba_daily_auto import nba_ou_sgm as S, nba_ou_sgm_ladbrokes as L
print(S.BUFFER); O=sys.argv[1]; F='/Users/imac/wongchoi-scheduler/2026-12-22 NBA Analysis/'; D=sorted(glob.glob(F+'_prediction_snapshots/*/'))[-1]; pool=[]; r=[]
now=lambda: dt.datetime.now(dt.timezone.utc)
for f in sorted(glob.glob(O+'/Sportsbet_Odds_*.json')):
    tag=f.split('Odds_')[1][:-5]; odds=json.load(open(f))
    try: side=json.load(open(D+f'Game_{tag}_Full_Analysis.md.market_legs.json')); book=json.load(open('/private/tmp/claude-501/s/040708810593/scratchpad/lbfresh/'+f'Ladbrokes_Odds_{tag}.json'))
    except OSError as e: print(tag,'缺',e.filename); continue
    src=S.legs_for_arm(odds,side,S.BUFFER); legs,c=L.match_legs(src,book)
    g=S.ranked_groups(legs,S.BUFFER); q=L.quote_groups(g,book['ladbrokes_event_id'],time.monotonic()+60,dt.datetime.fromisoformat(odds['event_start_time'].replace('Z','+00:00')))
    print(tag,'抓價',book['captured_at'][:16],dict(c),[(x['status'],x['price'],round(math.prod(l['price'] for l in x['legs']),2)) for x in q])
    for x in q:
        if x['status']=='quoted': x['game_tag']=tag; pool.append(x); r.append(x['price']/math.prod(l['price'] for l in x['legs']))
if r: print('真報價÷乘積 中位',round(statistics.median(r),3),'n',len(r),round(min(r),3),round(max(r),3))
for t in S.select_quoted(pool,S.BUFFER): print(t['game_tag'],round(t['price'],2),'全中',round(t['p_win'],3),'EV',round(t['ev'],3),[(l['player'],l['market'],l['side'],l['ou_line'],l['price'],l['sportsbet_price']) for l in t['legs']])
