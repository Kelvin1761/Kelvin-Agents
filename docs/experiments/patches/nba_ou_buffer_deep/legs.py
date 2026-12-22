# ruff: noqa: F821
"""EXP-20261222-20 Q1/Q3。11-05～12-21（已開過嘅賽果，純探索）。"""
import random
from pathlib import Path
src = (Path(__file__).parents[1]/'nba_ou_review/one_a_night.py').read_text().split('KEYS = {')[0]
exec(compile(src, str(Path(__file__).parents[1]/'nba_ou_review/one_a_night.py'), 'exec'), globals())
M = float(sys.argv[1]) if len(sys.argv) > 1 else .905; mid = sorted({r['day'] for r in rows}); mid = mid[len(mid)//2]
B = [(-99, 0), (0, .5), (.5, 1), (1, 2), (2, 99)]; bb = [r for r in rows if r['buf'] is not None]
def two(n, rs):
    show(n, rs)
    if len(rs) >= 30: h = [np.mean([r['y']*r['price']-1 for r in rs if (r['day'] < mid) == z] or [np.nan]) for z in (True, False)]; print(f"      均價 {np.mean([r['price'] for r in rs]):.2f} 前半 {h[0]:+.3f} 後半 {h[1]:+.3f}")
for sd in (None, 'under', 'over'):
    print('方向', sd or '全部')
    for lo, hi in B: two(f'緩衝 {lo}–{hi}', [r for r in bb if lo <= r['buf'] < hi and (sd is None or r['side'] == sd)])
E = []; T = []; rnd = random.Random(20261222)
for (dy, tag), (odds, side) in games.items():
    L = [dict(x, day=dy, tag=tag, y=yy.get((dy, tag, x['player'], x['market'], x['ou_line'], x['side']))) for x in S.legs_for_arm(odds, side, S.BUFFER)]; L = [x for x in L if x['y'] is not None]; E += L
    G = [g for g in itertools.combinations(L, 3) if len({x['player'] for x in g}) == 3]
    if G: T.append((dy, np.mean([math.prod(x['price'] for x in g)*M*(sum(x['y'] for x in g) == 3)-1 for g in G]), np.mean([sum(x['y'] for x in g) == 3 for g in G]), np.mean([sum(x['y'] for x in g) == 2 for g in G]), np.mean([math.prod(x['price'] for x in g)*M for g in G])))
print('合資格腳（緩衝 ≥', F.MIN_SIGNED_BUFFER, '＋中位同方向）打和每腳要', round(M**(-1/3)-1, 4))
two('全部合資格', E)
for sd in ('under', 'over'): two('合資格 '+sd, [r for r in E if r['side'] == sd])
for mk in sorted({r['market'] for r in E}): two('合資格 '+mk, [r for r in E if r['market'] == mk])
for lo, hi in ((1, 1.7), (1.7, 1.9), (1.9, 2.1), (2.1, 9)): two(f'合資格 價 {lo}–{hi}', [r for r in E if lo <= r['price'] < hi])
for lo, hi in ((-1, 0), (0, .05), (.05, .1), (.1, 1)): two(f'合資格 模型EV {lo}–{hi}', [r for r in E if lo <= r['p_model']*r['price']-1 < hi])
d = np.array([t[0] for t in T]); A = np.array([t[1:] for t in T])
print(f"Q3 所有合資格三腳組平均（場等權，m={M}）場 {len(T)} 均價 {A[:,3].mean():.2f} 全中 {A[:,1].mean():.3f} 差一腳 {A[:,2].mean():.3f} 普通 {boot(d, A[:,0])} 連退款 {boot(d, A[:,0]+.7*A[:,2])}")
