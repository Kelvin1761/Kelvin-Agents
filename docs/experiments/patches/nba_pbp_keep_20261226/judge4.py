"""EXP-20261226-03 判決（預先寫死）：淨低 12 個逐球特徵（keep）− 冇逐球（old），同一批行、同一條線。judge4.py <pred.csv.gz> [smoke]
第二問：keep 會唔會顯著差過齊 23 個（full），只決定最終模型用邊份名單。"""
import sys
import numpy as np, pandas as pd
g = pd.read_csv(sys.argv[1])
SMOKE = len(sys.argv) > 2                                       # 試行：只印數，永遠唔出判決
NAMES, C = ('keep', 'old', 'full', 'base'), 1e-4
ROWS = {2022: 20439, 2023: 20086, 2024: 20000, 2025: 20201, 2026: 20753}          # 打包清單：每季幾多個球員場次
need = [f'p{j}_{n}' for j in range(3) for n in NAMES] + [f'l{j}' for j in range(3)] + ['nll_' + n for n in NAMES] + ['y', 'MIN', 'em_keep', 'em_old']
if g.duplicated(['game_id', 'player_id', 'stat']).any() or not np.isfinite(g[need].to_numpy(float)).all():
    raise SystemExit('有重複或者缺值，唔判')
if not SMOKE and {(s, k): n for (s, k), n in g.groupby(['season', 'stat']).size().items()} != {(s, k): n for s, n in ROWS.items() for k in ('PTS', 'REB', 'AST', 'FG3M')}:
    raise SystemExit('唔齊五季四項每個球員場次，唔判')
if pd.to_datetime(g.date).isna().any():
    raise SystemExit('日期有空，唔判')
P = g[[c for c in need if c[0] == 'p']].to_numpy()
if P.min() < -1e-6 or P.max() > 1 + 1e-6:
    raise SystemExit('機率越界，唔判')
for n in NAMES:
    p = [np.clip(g[f'p{j}_{n}'], C, 1 - C) for j in range(3)]
    g['ll_' + n] = sum(-np.where(g.y >= g[f'l{j}'], np.log(p[j]), np.log(1 - p[j])) for j in range(3)) / 3


def delta(d, a, b, seed=47, draws=10000):
    x = (d[a] - d[b]).groupby(d.date).agg(['sum', 'count']).to_numpy()
    r = np.random.default_rng(seed).integers(0, len(x), (draws, len(x)))
    s = x[r].sum(1)
    return x[:, 0].sum() / x[:, 1].sum(), *np.percentile(s[:, 0] / s[:, 1], [2.5, 97.5])


def show(v):
    return f'{v[0]:+.5f} [{v[1]:+.5f},{v[2]:+.5f}]'


print(f'{len(g)} 行、{g.date.nunique()} 日、{g.game_id.nunique()} 場；平均過盤 log-loss', {n: round(float(g['ll_' + n].mean()), 5) for n in NAMES})
main, lean = delta(g, 'll_keep', 'll_old'), delta(g, 'll_keep', 'll_full')
print('主判：淨低 12 個 − 冇逐球', show(main), '｜整個分佈 nll', show(delta(g, 'nll_keep', 'nll_old')))
print('第二問：淨低 12 個 − 齊 23 個', show(lean))
print('　　　對重新校準 S：淨低 12 個', show(delta(g, 'll_keep', 'll_base')))
m = g.drop_duplicates(['game_id', 'player_id'])
m = m.assign(e_keep=(m.em_keep - m.MIN).abs(), e_old=(m.em_old - m.MIN).abs())
print('　　　上場時間平均誤差（分鐘）', round(m.e_keep.mean(), 4), '對', round(m.e_old.mean(), 4), show(delta(m, 'e_keep', 'e_old')))
S = {k: delta(d, 'll_keep', 'll_old') for k, d in g.groupby('season')}
K = {k: delta(d, 'll_keep', 'll_old') for k, d in g.groupby('stat')}
for k, v in [*S.items(), *K.items()]:
    print('　', k, show(v))
good = main[2] < 0 and sum(v[0] < 0 for v in S.values()) >= 4 and all(v[1] <= 0 for v in K.values()) and max(v[0] for v in K.values()) <= .0005
if SMOKE:
    print('試行，唔判')
elif good:
    print('判決：過關；最終模型用' + ('齊 23 個（淨低版顯著差過齊全版）' if lean[1] > 0 else '淨低 12 個'))
elif main[1] > 0 or main[0] >= 0:
    print('判決：REJECT，最終模型唔加逐球')
else:
    print('判決：樣本分唔到，最終模型唔加逐球')
