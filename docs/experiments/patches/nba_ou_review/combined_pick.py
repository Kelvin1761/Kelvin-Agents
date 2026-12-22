"""EXP-20261222-13：大細同里程碑一齊揀 Bet Return；只讀，至 2026-12-07。"""
import re
from pathlib import Path
src = (Path(__file__).with_name('one_a_night.py')).read_text().split("KEYS = {")[0]
src = src.replace("day = led.stem; act = {}", "day = led.stem; act = {}\n    if day > '2026-12-07': break").replace("a = act.get((tag, c['player'], c['market']))", "a = act.get((tag, c['player'], c['market']))", 1)
src = src.replace("games[(day, tag)] = (odds, side)", "games[(day, tag)] = (odds, side); ACT.update({(day,)+k: v for k, v in act.items()}); PH[(day, tag)] = d")
exec(compile("ACT = {}; PH = {}\n" + src, str(Path(__file__).with_name('one_a_night.py')), 'exec'), dict(globals(), __file__=str(Path(__file__).with_name('one_a_night.py'))), globals())
from nba_daily_auto import nba_bonus_sgm as B
from nba_engine.legs import build_legs
from nba_engine.slips.joint import outcomes
def ret(ps, price): w, o, _ = outcomes(ps); return w*price-1+.7*o
T = []
for (dy, tag), (odds, side) in games.items():
    for g in S.select_quoted([{'game_tag': tag, 'legs': g, 'price': math.prod(x['price'] for x in g)*.905} for g in S.ranked_groups(S.legs_for_arm(odds, side, S.BUFFER), S.BUFFER)], S.BUFFER):
        ys = [yy.get((dy, tag, x['player'], x['market'], x['ou_line'], x['side'])) for x in g['legs']]
        if None not in ys and g['price'] >= 2: T.append(dict(k='大細', d=dy, tag=tag, o=g['price'], pm=[x['p_model'] for x in g['legs']], pf=[x['p_fair'] for x in g['legs']], y=ys))
    try: pk = json.loads((PH[(dy, tag)]/f'nba_game_data_{tag}.json').read_text()); L, _ = build_legs(odds, pk)
    except (OSError, ValueError, KeyError): skip['里程碑缺檔'] += 1; continue
    fr = {(x['player'], x['market'], x['line']): x['p_final'] for x in side['legs']}
    c = B.choose(L, 3, (pk.get('meta') or {}).get('season_phase'), fr)
    if not c: continue
    prod = math.prod(l.price for l in c); o = prod*(1.092 if prod**(1/3) < 1.3 else 1.058)
    ys = [ACT.get((dy, tag, l.player, MARKET[l.stat])) for l in c]
    if None in ys or o < 2: continue
    T.append(dict(k='里程碑', d=dy, tag=tag, o=o, pm=[fr[(l.player, MARKET[l.stat], l.line)] for l in c], pf=[.925/l.price for l in c], y=[int(a >= l.line) for a, l in zip(ys, c)]))
for t in T:
    h = sum(t['y']); t['real'] = t['o']-1 if h == 3 else (-.3 if h == 2 else -1); t['plain'] = t['o']-1 if h == 3 else -1
    t['C'] = ret(t['pm'], t['o']); t['D'] = ret([(a+b)/2 for a, b in zip(t['pm'], t['pf'])], t['o'])
gap = {}
for k in ('大細', '里程碑'):
    s = [t for t in T if t['k'] == k]; d = np.array([t['d'] for t in s]); g = lambda q: np.array([t[q] for t in s], float)
    gap[k] = {q: (g(q)-g('real')).mean() for q in 'CD'}
    print(f"{k} n={len(s)} 日={len(set(d))} 均價 {g('o').mean():.2f} 腳 模型 {np.mean([t['pm'] for t in s]):.3f} 市場 {np.mean([t['pf'] for t in s]):.3f} 實際 {np.mean([t['y'] for t in s]):.3f}｜預計連退款 C {g('C').mean():+.3f} D {g('D').mean():+.3f} 實際 {boot(d, g('real'))} 普通 {boot(d, g('plain'))}")
print('預計−實際 之差（大細−里程碑）', {q: round(gap['大細'][q]-gap['里程碑'][q], 3) for q in 'CD'})
for nm, q, ks in (('C 模型', 'C', None), ('D 一半一半', 'D', None), ('只大細', 'C', '大細'), ('只里程碑', 'C', '里程碑')):
    b = {}
    for t in T:
        if (ks is None or t['k'] == ks) and (t['d'] not in b or t[q] > b[t['d']][q]): b[t['d']] = t
    v = list(b.values()); print(f"{nm}: {len(v)} 晚 大細佔 {np.mean([t['k']=='大細' for t in v]):.0%} 均價 {np.mean([t['o'] for t in v]):.2f} 全中 {np.mean([sum(t['y'])==3 for t in v]):.1%} 差一腳 {np.mean([sum(t['y'])==2 for t in v]):.1%} 連退款 {boot(np.array([t['d'] for t in v]), np.array([t['real'] for t in v]))} 普通 {boot(np.array([t['d'] for t in v]), np.array([t['plain'] for t in v]))}")
print(dict(skip))
