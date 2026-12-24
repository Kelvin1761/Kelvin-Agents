"""EXP-20261224-47 判決（預先寫死）。judge.py <pred.csv.gz>"""
import sys
import numpy as np, pandas as pd
g = pd.read_csv(sys.argv[1])
SMOKE = len(sys.argv) > 2                                       # 試行：只印數，永遠唔出判決
NAMES, C = ('avg', 'two', 'direct', 'base', 'raw'), 1e-4
ROWS = {2022: 20439, 2023: 20086, 2024: 20000, 2025: 20201, 2026: 20753}          # 打包清單：每季幾多個球員場次
need = [f'p{j}_{n}' for j in range(3) for n in NAMES] + [f'l{j}' for j in range(3)] + ['nll_' + n for n in NAMES] + ['y']
if g.duplicated(['game_id', 'player_id', 'stat']).any() or not np.isfinite(g[need].to_numpy(float)).all():
    raise SystemExit('有重複或者缺值，唔判')
if not SMOKE and {(s, k): n for (s, k), n in g.groupby(['season', 'stat']).size().items()} != {(s, k): n for s, n in ROWS.items() for k in ('PTS', 'REB', 'AST', 'FG3M')}:
    raise SystemExit('唔齊五季四項每個球員場次，唔判')
key = g.groupby(['game_id', 'player_id'])
day = pd.to_datetime(g.date)                                     # 空日期會變 NaT，下面會攔
if day.isna().any() or g[['game_id', 'player_id']].isna().any().any() or (key.stat.nunique() != 4).any() or (key.date.nunique() != 1).any() or (key.season.nunique() != 1).any():
    raise SystemExit('有球員場次四項唔齊，或者日期、季份對唔上，唔判')
P = g[[c for c in need if c[0] == 'p']].to_numpy()
if P.min() < -1e-6 or P.max() > 1 + 1e-6:
    raise SystemExit('機率越界，唔判')
for n in NAMES:
    g['ll_' + n] = sum(-np.where(g.y >= g[f'l{j}'], np.log(np.clip(g[f'p{j}_{n}'], C, 1 - C)), np.log(1 - np.clip(g[f'p{j}_{n}'], C, 1 - C))) for j in range(3)) / 3


def delta(d, a, b, seed=47, draws=2000):
    x = (d[a] - d[b]).groupby(d.date).agg(['sum', 'count']).to_numpy()
    r = np.random.default_rng(seed).integers(0, len(x), (draws, len(x)))
    s = x[r].sum(1)
    return x[:, 0].sum() / x[:, 1].sum(), *np.percentile(s[:, 0] / s[:, 1], [2.5, 97.5])


show = lambda v: f'{v[0]:+.5f} [{v[1]:+.5f},{v[2]:+.5f}]'  # noqa: E731
print(f'{len(g)} 行、{g.date.nunique()} 日、{g.game_id.nunique()} 場；平均過盤 log-loss', {n: round(g['ll_' + n].mean(), 5) for n in NAMES})
main = delta(g, 'll_avg', 'll_base')
print('主判：兩者各半 − 重新校準 S', show(main))
print('　　　兩者各半 − 原裝 S', show(delta(g, 'll_avg', 'll_raw')), '｜兩段式 − 重新校準 S', show(delta(g, 'll_two', 'll_base')), '｜直接式 − 重新校準 S', show(delta(g, 'll_direct', 'll_base')), '｜兩段式 − 直接式', show(delta(g, 'll_two', 'll_direct')))
print('　　　整個分佈 nll：兩者各半 − 重新校準 S', show(delta(g, 'nll_avg', 'nll_base')))
S = {k: delta(d, 'll_avg', 'll_base') for k, d in g.groupby('season')}
K = {k: delta(d, 'll_avg', 'll_base') for k, d in g.groupby('stat')}
for k, v in [*S.items(), *K.items()]:
    print('　', k, show(v))
print('過盤機會準唔準（三條線合計）：預計 → 實際')
p = np.concatenate([g[f'p{j}_avg'] for j in range(3)]); o = np.concatenate([g.y >= g[f'l{j}'] for j in range(3)])
q = np.concatenate([g[f'p{j}_base'] for j in range(3)])
for a in np.arange(0, 1, .1):
    m, n = (p >= a) & (p < a + .1), (q >= a) & (q < a + .1)
    if m.sum() > 200 and n.sum() > 200:
        print(f'　{a:.1f}–{a + .1:.1f}：新模型 {p[m].mean():.3f} → {o[m].mean():.3f}（{m.sum()}）｜S {q[n].mean():.3f} → {o[n].mean():.3f}（{n.sum()}）')
good = main[2] < 0 and sum(v[0] < 0 for v in S.values()) >= 4 and all(v[1] <= 0 for v in K.values()) and max(v[0] for v in K.values()) <= .0005
if SMOKE:
    print('試行，唔判')
elif good:
    print('判決：值得再驗（下一步：2026-27 dev 同正式 p_final 及現有賠率對照）')
elif main[1] > 0 or main[0] >= 0:
    print('判決：REJECT')
else:
    print('判決：樣本分唔到')
