# ruff: noqa: F821  # 名由 exec 前一個研究檔提供
"""描述性：現有 vs 混合（登記版 引擎+TabICL）／TabICL 揀馬重疊。沿用 blend.py 前段。"""
import sys
from pathlib import Path
import numpy as np, pandas as pd
t0 = (Path(__file__).parent/'exotics.py').read_text(); exec(t0[:t0.index('div = json.load')])
sys.path.insert(0, '/private/tmp/wc-hkjc-f/.agents/skills/shared_racing')
from eval_metrics import race_metrics
vn = {(r['date'], r['race']): r['venue'] for r in base}
AR = {'現有': ['zs'], '混合': ['z', 'lt'], 'TabICL': ['lt']}; R = []
for s_ in sorted(p.season.unique()):
    o, t = p[(p.season == s_) & (p.part == 'oof')], p[(p.season == s_) & (p.part == 'test')].copy()
    for m, c in AR.items(): t[m] = t[c].to_numpy() @ np.atleast_1d(fit(o, c))
    for r, d in t.groupby('race'):
        k = {m: list(d.sort_values([m, 'n'], ascending=[False, True]).n) for m in AR}; pos = dict(zip(d.n, d.pos)); a = k['現有']; rec = {'場': vn[d.date.iloc[0], rn[r]]}
        for m in ('混合', 'TabICL'):
            b = k[m]; rec.update({f'{m} 首選一樣': a[0] == b[0], f'{m} 頭二同兩匹': set(a[:2]) == set(b[:2]), f'{m} 頭二一匹唔同': len(set(a[:2]) & set(b[:2])) == 1, f'{m} 頭二全唔同': not set(a[:2]) & set(b[:2]), f'{m} 頭四重疊匹數': len(set(a[:4]) & set(b[:4])), f'{m} 首選喺舊排第4或以後': a.index(b[0]) >= 3})
            if a[0] != b[0]: rec.update({f'{m} 唔同時舊首選贏': pos[a[0]] == 1, f'{m} 唔同時新首選贏': pos[b[0]] == 1, f'{m} 唔同時舊首選入位': pos[a[0]] <= 3, f'{m} 唔同時新首選入位': pos[b[0]] <= 3})
        R.append(rec)
D = pd.DataFrame(R)
for v, g in [('全部', D), *D.groupby('場')]: print('##', v, len(g)); print(g.drop(columns='場').astype(float).mean().round(3).to_string())
