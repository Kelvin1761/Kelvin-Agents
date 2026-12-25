"""EXP-20261226-02 判決（預先寫死）：抽走一組 − 齊全；正數 = 嗰組有用。judge3.py <a 單 pred> <b 單 pred> [smoke]
每組同自己嗰單嘅齊全版比；四組一齊做 Holm。"""
import sys
import numpy as np, pandas as pd
a, b = pd.read_csv(sys.argv[1]), pd.read_csv(sys.argv[2])
K = ['game_id', 'date', 'player_id', 'stat', 'season', 'y', 'l0', 'l1', 'l2']
b = b.rename(columns={c: c + '_b' for c in b if c.endswith('_full')})
g = a.merge(b[K + [c for c in b if c.endswith(('_full_b', '_no_rotation', '_no_opp')) and not c.startswith('em')]], on=K, validate='1:1')
if not len(a) == len(b) == len(g):
    raise SystemExit('兩單唔係同一批行同同一條線，唔判')
SMOKE, ARMS, C = len(sys.argv) > 3, ('no_shot', 'no_chance', 'no_rotation', 'no_opp'), 1e-4
ROWS = {2022: 20439, 2023: 20086, 2024: 20000, 2025: 20201, 2026: 20753}
NAMES = ('full', 'full_b', *ARMS)
BASE = dict(no_shot='ll_full', no_chance='ll_full', no_rotation='ll_full_b', no_opp='ll_full_b')
need = [f'p{j}_{n}' for j in range(3) for n in NAMES] + [f'l{j}' for j in range(3)] + ['nll_' + n for n in NAMES] + ['y']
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
    s = s[:, 0] / s[:, 1]
    return x[:, 0].sum() / x[:, 1].sum(), *np.percentile(s, [2.5, 97.5]), (1 + (s <= 0).sum()) / (draws + 1)


print(f'{len(g)} 行、{g.date.nunique()} 日；平均過盤 log-loss', {n: round(g['ll_' + n].mean(), 5) for n in NAMES})
R = {a: delta(g, 'll_' + a, BASE[a]) for a in ARMS}
order, alive, keep = sorted(ARMS, key=lambda a: R[a][3]), True, []
for i, a in enumerate(order):                                     # Holm，單邊 5%
    alive = alive and R[a][3] <= .05 / (len(ARMS) - i)
    seas = [delta(d, 'll_' + a, BASE[a], draws=2)[0] for _, d in g.groupby('season')]
    good = alive and sum(v > 0 for v in seas) >= 4
    keep += [a[3:]] if good else []
    print(f'　抽走 {a[3:]:8s} {R[a][0]:+.5f} [{R[a][1]:+.5f},{R[a][2]:+.5f}] p={R[a][3]:.4f}｜逐季', ' '.join(f'{v:+.5f}' for v in seas),
          '｜逐項', ' '.join(f"{k} {delta(d, 'll_' + a, BASE[a], draws=2)[0]:+.5f}" for k, d in g.groupby('stat')), '｜', '有用' if good else '未證實')
if SMOKE:
    print('試行，唔判')
elif len(keep) == 4:
    print('判決：四組都有用，全部留低')
elif keep:
    print('判決：只留', '、'.join(keep), '；其餘未證實。入最終模型前要用淨低組合再跑一次對冇逐球')
else:
    print('判決：未有一組單獨證實有用（可能互相重疊），唔入最終模型')
