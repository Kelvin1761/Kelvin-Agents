"""EXP-20261222-16 B：每類兩腳向 Sportsbet 問 SGM 真報價（只睇價）。probe.py <odds json...> <out>"""
import collections, itertools, json, random, sys, time
sys.path[:0] = [f'/Users/imac/wongchoi-scheduler/.agents/{p}' for p in ('skills/nba', 'scripts', 'skills/nba/nba_daily_auto')]
from nba_sgm_quote import quote_combo
C = {'points': ('pts', 'PTS'), 'rebounds': ('reb', 'REB'), 'assists': ('ast', 'AST'), 'threes_made': ('fg3m', '3PM')}; O = ['PTS', 'REB', 'AST', '3PM']
rnd = random.Random(20261222); pool = collections.defaultdict(list); odds = {}
for f in sys.argv[1:-1]:
    d = json.load(open(f)); odds[f] = d; side = json.load(open(f.replace('Sportsbet_Odds_', 'Game_').replace('.json', '_Full_Analysis.md.market_legs.json'))); team = {x['player']: x['team'] for x in side['legs']}
    legs = []
    for cat, (m, M) in C.items():
        for pl, v in d['player_props'][cat].items():
            c = [(float(o), float(l)) for l, o in v['lines'].items() if o and 1.25 <= float(o) <= 2.6]
            if c and pl in team: o, l = min(c, key=lambda t: abs(t[0]-1.6)); legs.append(dict(player=pl, team=team[pl], market=m, M=M, line=l, side='over', price=o))
    for a, b in itertools.combinations(legs, 2):
        rel = '同一球員' if a['player'] == b['player'] else '隊友' if a['team'] == b['team'] else '對手'
        pool[(rel, '×'.join(sorted((a['M'], b['M']), key=O.index)))].append((f, a, b))
out = []
for k in sorted(pool):
    for f, a, b in rnd.sample(pool[k], min(len(pool[k]), 8 if k[0] == '同一球員' else 3)):
        q = quote_combo(odds[f], [a, b]).quote; out.append(dict(k='|'.join(k), status=q['status'], price=q['decimal_odds'], prod=a['price']*b['price'], a=a, b=b, at=q['captured_at'])); time.sleep(.4)
json.dump(out, open(sys.argv[-1], 'w'), ensure_ascii=False, indent=0)
g = collections.defaultdict(list)
for r in out: g[r['k']].append(r['price']/r['prod'] if r['price'] else None)
for k, v in g.items():
    x = sorted(i for i in v if i); print(k, '成功', len(x), '/', len(v), [round(i, 3) for i in x])
print(collections.Counter(r['status'] for r in out))
