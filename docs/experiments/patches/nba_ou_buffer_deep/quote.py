"""EXP-20261222-20 Q2：大細三腳真 SGM 報價倍數，按方向。只問價。quote.py <out> <odds...>"""
import collections, json, math, random, statistics as st, sys, time
sys.path[:0] = [f'/Users/imac/wongchoi-scheduler/.agents/{p}' for p in ('skills/nba', 'scripts', 'skills/nba/nba_daily_auto')]
from nba_sgm_quote import quote_combo
C = {'points': 'pts', 'rebounds': 'reb', 'assists': 'ast', 'threes_made': 'fg3m'}; rnd = random.Random(20261222); out = []
for f in sys.argv[2:]:
    d = json.load(open(f)); L = [dict(player=p, market=C[c], line=float(l), side=s, price=float(x[s])) for c, ps in d['player_props_two_way'].items() if c in C for p, ls in ps.items() for l, x in ls.items() for s in ('over', 'under') if x.get(s) and 1.65 <= float(x[s]) <= 2.15]
    for name, k in (('全細', 3), ('全大', 0), ('兩細一大', 2)):
        n = 0
        while n < 4:
            u = rnd.sample([x for x in L if x['side'] == 'under'], k) + rnd.sample([x for x in L if x['side'] == 'over'], 3-k)
            if len({x['player'] for x in u}) < 3: continue
            n += 1; q = quote_combo(d, u).quote; time.sleep(.4); out.append(dict(kind=name, status=q['status'], price=q['decimal_odds'], prod=math.prod(x['price'] for x in u), legs=u))
json.dump(out, open(sys.argv[1], 'w'), ensure_ascii=False)
for k in ('全細', '全大', '兩細一大'): r = sorted(round(x['price']/x['prod'], 3) for x in out if x['kind'] == k and x['price']); print(k, len(r), '中位', st.median(r) if r else None, r)
print(collections.Counter(x['status'] for x in out))
