# ruff: noqa: F821
"""EXP-20261222-20 Q4：高緩衝「大」球員改買里程碑低線。純探索（賽果已開過）。"""
from pathlib import Path
src = (Path(__file__).parents[1]/'nba_ou_review/one_a_night.py').read_text().split('KEYS = {')[0]
exec(compile(src, str(Path(__file__).parents[1]/'nba_ou_review/one_a_night.py'), 'exec'), globals())
CAT = {v: k for k, v in F.CATEGORY.items()}; ds = sorted({r['day'] for r in rows}); mid = ds[len(ds)//2]
def half(d, v): return ' 前半 %+.3f 後半 %+.3f' % (v[d < mid].mean(), v[d >= mid].mean())
over = {}
for r in rows:
    if r['side'] == 'over' and r['buf'] is not None:
        k = (r['day'], r['tag'], r['player'], r['market'])
        if k not in over or abs(r['price']-1.9) < abs(over[k]['price']-1.9): over[k] = r
for lo, hi, m in ((1.15, 1.30, 1.092), (1.30, 1.50, 1.058)):
    L = []
    for (dy, tag, pl, mk), r in over.items():
        c = CAT[stat[mk]]; ls = ((games[(dy, tag)][0]['player_props'].get(c) or {}).get(pl) or {}).get('lines') or {}
        x = [(float(o), float(l)) for l, o in ls.items() if o and lo <= float(o) < hi and float(l) < r['ou_line']]
        if x: o, l = max(x); L.append(dict(day=dy, tag=tag, player=pl, market=mk, price=o, y=int(r['actual'] >= l), hb=r['buf'] >= .5, buf=r['buf']))
    print(f'== 段 {lo}–{hi} 每腳打和 ROI {m**(-1/3)-1:+.3f}')
    D = {}
    for nm, sel in (('高緩衝 ≥0.5', True), ('對照 <0.5', False)):
        s = [x for x in L if x['hb'] == sel]; d = np.array([x['day'] for x in s]); v = np.array([x['y']*x['price']-1 for x in s])
        print(f"  腳 {nm} n={len(s)} 均價 {np.mean([x['price'] for x in s]):.3f} 命中 {np.mean([x['y'] for x in s]):.3f} ROI {boot(d, v)}{half(d, v)}")
        D[sel] = {q: v[d == q].mean() for q in set(d)}
        T = []
        for g in {(x['day'], x['tag']) for x in s}:
            z = [x for x in s if (x['day'], x['tag']) == g]; C = [c for c in itertools.combinations(z, 3) if len({x['player'] for x in c}) == 3 and math.prod(x['price'] for x in c)*m >= 2]
            if C: T.append((g[0], *np.mean([[math.prod(x['price'] for x in c)*m*(sum(x['y'] for x in c) == 3)-1, sum(x['y'] for x in c) == 3, sum(x['y'] for x in c) == 2, math.prod(x['price'] for x in c)*m] for c in C], 0)))
        if len(T) > 5: d = np.array([t[0] for t in T]); A = np.array([t[1:] for t in T]); print(f"    三腳 場 {len(T)} 日 {len(set(d))} 均價 {A[:,3].mean():.2f} 全中 {A[:,1].mean():.3f} 差一腳 {A[:,2].mean():.3f} 普通 {boot(d, A[:,0])}{half(d, A[:,0])} 連退款 {boot(d, A[:,0]+.7*A[:,2])}")
    q = sorted(set(D[True]) & set(D[False])); print('  高緩衝−對照（賽日配對）', boot(np.array(q), np.array([D[True][x]-D[False][x] for x in q])))
