"""單注比價：大細盤「大」n−0.5 對里程碑 n+；全部封存日，只睇價，唔讀賽果。"""
import glob, json, os, statistics as st
R = [os.path.expanduser('~/WongChoiData/Wong Choi NBA Analysis/* NBA Analysis/'), '/Users/imac/wongchoi-scheduler/2026-12-2* NBA Analysis/']
seen = {}
for r in R:
    for f in glob.glob(r+'Sportsbet_Odds_*.json'):
        seen.setdefault((os.path.basename(os.path.dirname(f))[:10], f.split('Odds_')[1][:-5]), f)
def pair(d, c, p, l, o):
    m = ((d['player_props'].get(c) or {}).get(p) or {}).get('lines') or {}
    m = {float(k): float(v) for k, v in m.items() if v}.get(l+.5)
    return m/o-1 if m else None
g = []; O = {}
for k, f in seen.items():
    d = O[k] = json.load(open(f))
    for c, ps in (d.get('player_props_two_way') or {}).items():
        for p, ls in ps.items():
            for l, x in ls.items():
                try: g.append(pair(d, c, p, float(l), float(x['over'])))
                except (KeyError, TypeError, ValueError): pass
def show(n, g):
    h = [x for x in g if x is not None]
    if not h: print(n, '總', len(g), '冇對應'); return
    print(n, '總', len(g), '有里程碑對應', len(h), '里程碑較高', sum(x > .0005 for x in h), '大細較高', sum(x < -.0005 for x in h), '揀高平均多', f"{st.mean(max(x, 0) for x in h):.3%}", '最大', f'{max(h):.1%}', '｜每注攤分', f"{sum(max(x, 0) for x in h)/len(g):.3%}")
print('場', len(seen)); show('全部大', g)
C = {'PTS': 'points', 'REB': 'rebounds', 'AST': 'assists', '3PM': 'threes_made', 'pts': 'points', 'reb': 'rebounds', 'ast': 'assists', 'fg3m': 'threes_made'}
pk = []
for f in glob.glob(os.path.expanduser('~/WongChoiData/Wong Choi NBA Analysis/* NBA Analysis/Game_*_Full_Analysis.md.market_legs.json')):
    day = os.path.basename(os.path.dirname(f))[:10]; tag = os.path.basename(f)[5:].split('_Full')[0]; x = json.load(open(f)).get('featured')
    for x in ([x] if isinstance(x, dict) else x or []) if (day, tag) in O else []: pk.append((x['side'], pair(O[(day, tag)], C[x['market']], x['player'], x['ou_line'], x['price']) if x['side'] == 'over' else None))
print('精選', len(pk), '大', sum(s == 'over' for s, _ in pk)); show('精選', [v for _, v in pk])
print('精選大，逐注差', sorted(round(v, 3) for _, v in pk if v is not None and v > .0005))
