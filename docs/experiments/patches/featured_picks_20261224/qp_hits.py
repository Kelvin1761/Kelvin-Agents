"""EXP-20261224-60 補充（K182）：位置 Q 過關預計命中率準唔準。qp_hits.py <qp_live 輸出.csv>..."""
import sys

import numpy as np
import pandas as pd

frames = [pd.read_csv(f) for f in sys.argv[1:]]
if any('settled' not in frame or not frame['settled'].isin([0, 1]).all() for frame in frames):
    raise SystemExit('舊版或無效 qp_live 輸出：要用新版重跑')
d = pd.concat(frames)
d['hit'] = (d.hits > 0).astype(float)
done = d[d.settled == 1]
rng = np.random.default_rng(7)


def line(name, day, p, h):
    g = pd.DataFrame({'day': np.asarray(day), 'p': np.asarray(p), 'h': np.asarray(h, float)}).groupby('day').agg(p=('p', 'sum'), h=('h', 'sum'), n=('h', 'size'))
    i = rng.integers(0, len(g), (4000, len(g)))
    n = g.n.to_numpy()[i].sum(1)
    b, e = g.h.to_numpy()[i].sum(1) / n, (g.h - g.p).to_numpy()[i].sum(1) / n
    lo, hi, dl, dh = *np.quantile(b, [.025, .975]), *np.quantile(e, [.025, .975])
    print(f'{name}: n={g.n.sum()} 估 {g.p.sum() / g.n.sum():.3f} 實際 {g.h.sum() / g.n.sum():.3f} [{lo:.3f},{hi:.3f}] 差 [{dl:+.3f},{dh:+.3f}]')


line('每場最少中一組', done.date, done['any'], done.hit)
done = done.assign(bin=pd.qcut(done['any'], 5, labels=False))
for k, g in done.groupby('bin'):
    line(f'  第 {k + 1} 格', g.date, g['any'], g.hit)
# 同線上一樣：全日兩組加埋最高三場。揀場只用賽前資料（全部七匹或以上場次），之後先睇賽果；
# 揀中嘅場次有並列結算唔到，成日唔計並另外報數，唔會換第四場頂上。
top = d.sort_values(['date', 'ev', 'race'], ascending=[True, False, True]).groupby('date').head(3)
top = top[top.groupby('date').race.transform('size') == 3]
unsettled = top.groupby('date').settled.transform('min') == 0
print(f'揀中場次有並列、成日唔計：{top[unsettled].date.nunique()} 日')
top = top[~unsettled]
line('最好三場，每場', top.date, top['any'], top.hit)
rows = []
for day, g in top.groupby('date'):
    a, b, c = g['any']
    three = a * b * c
    two = a * b + a * c + b * c - 2 * three
    rows.append((day, 1 - (1 - a) * (1 - b) * (1 - c), two, three, int(g.hit.sum())))
t = pd.DataFrame(rows, columns=['day', 'p1', 'p2', 'p3', 'k'])
for k, n in ((1, '至少一場'), (2, '至少兩場'), (3, '三場都有')):
    line(n, t.day, t[f'p{k}'], t.k >= k)
print('每日有中場數', t.k.value_counts().sort_index().to_dict())
t['half'] = t.p2 > t.p2.median()
for h, g in t.groupby('half'):
    line('至少兩場，' + ('估高嗰半' if h else '估低嗰半'), g.day, g.p2, g.k >= 2)
