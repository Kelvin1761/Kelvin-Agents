# ruff: noqa: F821
"""EXP-20261222-19：里程碑三腳揀腳規則比較；只讀，至 2026-12-07。"""
import itertools
from pathlib import Path
src = (Path(__file__).parents[1]/'nba_ou_review/combined_pick.py').read_text().split('def ret(')[0]
exec(compile(src.replace("Path(__file__).with_name('one_a_night.py')", "Path(__file__).parents[1]/'nba_ou_review/one_a_night.py'"), 'combined_pick.py', 'exec'), globals())
BAD = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}
def est(ps):
    pr = math.prod(ps); g = pr**(1/3); return pr*(1.092 if g < 1.3 else 1.058 if g < 1.5 else .92)
RES = {}
for (dy, tag), (odds, side) in games.items():
    if dy in BAD or dy > '2026-12-07': continue
    try: pk = json.loads((PH[(dy, tag)]/f'nba_game_data_{tag}.json').read_text()); L, _ = build_legs(odds, pk)
    except (OSError, ValueError, KeyError): skip['缺檔'] += 1; continue
    fr = {(x['player'], x['market'], x['line']): x['p_final'] for x in side['legs']}; r = {}
    def rec(legs):  # legs: (player, stat市場, line, price, p)
        ys = [ACT.get((dy, tag, a[0], a[1])) for a in legs]
        if None in ys: return None
        o = est([a[3] for a in legs]); h = sum(y >= a[2] for y, a in zip(ys, legs)); w, one, _ = outcomes([a[4] for a in legs])
        return dict(o=o, plain=o-1 if h == 3 else -1, ref=o-1 if h == 3 else -.3 if h == 2 else -1, win=h == 3, one=h == 2, pw=w, ev=w*o-1)
    c = B.choose(L, 3, (pk.get('meta') or {}).get('season_phase'), fr)
    if c:
        t = [(l.player, MARKET[l.stat], l.line, l.price, fr[(l.player, MARKET[l.stat], l.line)]) for l in c]
        if est([a[3] for a in t]) >= 2: r['A'] = rec(t)
    P = [(l.player, MARKET[l.stat], l.line, l.price, fr.get((l.player, MARKET[l.stat], l.line))) for l in L]
    P = [a for a in P if a[4] is not None and 1.1 <= a[3] <= 2.5]
    P = sorted(P, key=lambda a: -a[4]*a[3])[:45]  # 每場取 p×價 最高 45 隻，控制組合數
    best = {}
    for g in itertools.combinations(P, 3):
        if len({a[0] for a in g}) < 3: continue
        o = est([a[3] for a in g])
        if o < 2: continue
        w, one, _ = outcomes([a[4] for a in g]); ev = w*o-1
        for k, ok, v in (('B', o <= 3, ev), ('C', 3 < o <= 5, ev), ('D', True, ev+.7*one), ('E', all(a[4]*a[3] >= 1 for a in g), w)):
            if ok and (k not in best or v > best[k][0]): best[k] = (v, g)
    for k, (_, g) in best.items(): r[k] = rec(g)
    RES[(dy, tag)] = {k: v for k, v in r.items() if v}
days = sorted({k[0] for k in RES}); rng = np.random.default_rng(20261222); ix = rng.integers(0, len(days), (2000, len(days))); pos = {d: i for i, d in enumerate(days)}
def ci(rows, a=2.5):
    s = np.zeros(len(days)); c = np.zeros(len(days))
    for d, v in rows: s[pos[d]] += v; c[pos[d]] += 1
    q = s[ix].sum(1)/np.maximum(c[ix].sum(1), 1); return f'{s.sum()/c.sum():+.3f} [{np.percentile(q, a):+.3f},{np.percentile(q, 100-a):+.3f}]'
print('日', len(days), '場', len(RES), dict(skip))
for k in 'ABCDE':
    v = [(d[0], r[k]) for d, r in RES.items() if k in r]; f = lambda q: np.mean([x[q] for _, x in v])
    print(f"{k} n={len(v)} 均價 {f('o'):.2f} 模型全中 {f('pw'):.1%} 實際全中 {f('win'):.1%} 差一腳 {f('one'):.1%} 模型EV {f('ev'):+.3f} 普通 {ci([(d, x['plain']) for d, x in v])} 連退款 {ci([(d, x['ref']) for d, x in v])}")
mid = days[len(days)//2]
for k in 'BCDE':
    v = [(d[0], r[k], r['A']) for d, r in RES.items() if k in r and 'A' in r]
    h = [np.mean([x['plain']-a['plain'] for d, x, a in v if (d < mid) == z]) for z in (True, False)]
    print(f"{k}−A n={len(v)} 普通(98.75%) {ci([(d, x['plain']-a['plain']) for d, x, a in v], .625)} 前 {h[0]:+.3f} 後 {h[1]:+.3f}｜連退款 {ci([(d, x['ref']-a['ref']) for d, x, a in v], .625)}")
