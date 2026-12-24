"""EXP-20261224-48：新模型對去水市場價。本機跑，賠率唔上傳。
用法：profit.py <dev.csv> dev [--fake]；第一關過咗先可以 profit.py <dev.csv> confirm <confirm.csv>（dev 段只用嚟擬合）
lines.csv：date,game,player,stat,line,over,under,y,m,p_final（一條線一行；y=1 即係開大）。--fake：用市場機率抽假賽果試程式。"""
import sys
import numpy as np, pandas as pd
from scipy.optimize import minimize

HOLDOUT = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}
WINDOW = {'dev': ('2026-10-21', '2026-11-30'), 'confirm': ('2026-12-01', '2026-12-24')}
WARM, EDGE, DRAWS, SEED = 10, .02, 2000, 20261224
lg = lambda p: np.log(np.clip(p, .01, .99) / (1 - np.clip(p, .01, .99)))  # noqa: E731
sg = lambda z: 1 / (1 + np.exp(-z))  # noqa: E731
ll = lambda p, y: -np.log(np.where(y == 1, p, 1 - p))  # noqa: E731


def fit(X, y):
    X = np.c_[np.ones(len(X)), X]
    f = lambda w: (np.logaddexp(0, X @ w) - y * (X @ w)).mean()  # noqa: E731
    return minimize(f, np.r_[0, 1, np.zeros(X.shape[1] - 2)], jac=lambda w: X.T @ (sg(X @ w) - y) / len(y), method='BFGS').x


def walk(d, cols, start):
    """逐日向前：只用嚴格較早日子擬合。"""
    out, last = np.full(len(d), np.nan), None
    for day in sorted(set(d.date[d.date >= start])):
        tr, te = (d.date < day).to_numpy(), (d.date == day).to_numpy()
        last = fit(d.loc[tr, cols].to_numpy(), d.y[tr].to_numpy())
        out[te] = np.c_[np.ones(te.sum()), d.loc[te, cols]] @ last
    return sg(out), last


def boot(day, num, den=None):
    g = pd.DataFrame(dict(d=day, n=num, k=1. if den is None else den)).groupby('d').sum().to_numpy()
    i = np.random.default_rng(SEED).integers(0, len(g), (DRAWS, len(g)))
    s = g[i].sum(1)
    return g[:, 0].sum() / g[:, 1].sum(), *np.percentile(s[:, 0] / s[:, 1], [2.5, 97.5])


window, d = sys.argv[2], pd.read_csv(sys.argv[1])
if d.date.max() > WINDOW['dev'][1]:
    raise SystemExit('dev 檔有 12 月資料：唔判')
if window == 'confirm':
    extra = pd.read_csv(sys.argv[3])
    if extra.date.min() < WINDOW['confirm'][0]:
        raise SystemExit('確認檔日子唔啱：唔判')
    d = pd.concat([d, extra], ignore_index=True)
if d.duplicated(['date', 'game', 'player', 'stat', 'line']).any() or d[['over', 'under', 'y', 'm']].isna().any().any():
    raise SystemExit('重複線或者缺值：唔判')
d = d[~d.date.isin(HOLDOUT) & (d.date >= WINDOW['dev'][0]) & (d.date <= WINDOW[window][1])].sort_values(['date', 'game', 'player', 'stat', 'line']).reset_index(drop=True)
d['q'] = (1 / d.over) / (1 / d.over + 1 / d.under)
if '--fake' in sys.argv:
    d['y'] = (np.random.default_rng(1).random(len(d)) < d.q).astype(int)
d['lq'], d['dm'] = lg(d.q), lg(d.m) - lg(d.q)
d['df'] = lg(d.p_final.fillna(d.q)) - d.lq
days = sorted(set(d.date))
start = days[WARM] if window == 'dev' else WINDOW['confirm'][0]
P = {}
for name, cols in dict(base=['lq'], model=['lq', 'dm'], final=['lq', 'df'], both=['lq', 'dm', 'df']).items():
    P[name], w = walk(d, cols, start)
    print(f'{name:6s} 最後係數', np.round(w, 3))
    if name == 'model':
        c = w[2]
k = (d.date >= start).to_numpy()
t, y = d[k].reset_index(drop=True), d.y[k].to_numpy()
base = ll(P['base'][k], y)
print(f'{window}：{len(t)} 條線、{t.date.nunique()} 日；分歧標準差 {t.dm.std():.3f}')
res = {n: boot(t.date, ll(P[n][k], y) - base) for n in ('model', 'final', 'both')}
for n, r in res.items():
    print(f'{n} − 市場：{r[0]:+.5f} [{r[1]:+.5f}, {r[2]:+.5f}]')
for s, g in t.groupby('stat'):
    print(' ', s, len(g), '%+.5f [%+.5f, %+.5f]' % boot(g.date, (ll(P['model'][k], y) - base)[g.index]))
p = P['model'][k]
ev = np.c_[p * t.over - 1, (1 - p) * t.under - 1]
side = ev.argmax(1)
t['ev'], t['p'], t['hit'] = ev.max(1), np.where(side == 0, p, 1 - p), np.where(side == 0, y, 1 - y)
t['pnl'] = np.where(t.hit == 1, np.where(side == 0, t.over, t.under) - 1, -1.)
b = t[t.ev >= EDGE].sort_values('ev', ascending=False).drop_duplicates(['date', 'game', 'player'])
if len(b):
    r = boot(b.date, b.pnl)
    print(f'注 {len(b)}｜中 {int(b.hit.sum())}｜{b.pnl.sum():+.1f}u｜ROI {r[0]:+.1%} [{r[1]:+.1%}, {r[2]:+.1%}]')
    for lab, g in b.groupby(pd.cut(b.p, [0, .5, .6, 1], right=False), observed=True):
        print(f'  機率 {lab}：{len(g)} 注，預計中 {g.p.mean():.1%}，實際 {g.hit.mean():.1%}，ROI {g.pnl.mean():+.1%}')
else:
    r = (float('nan'),) * 3
    print('冇一注達 EV 2%')
if '--fake' in sys.argv:
    print('試行：唔出判決')
elif window == 'dev':
    print('判決：' + ('過第一關，可以開 12 月確認' if res['model'][2] < 0 and c > 0 else '唔過：未見市場以外嘅資訊'))
else:
    print('判決：' + ('建議開紙上測試' if res['model'][0] < 0 and r[0] > 0 else '確認唔過'))
