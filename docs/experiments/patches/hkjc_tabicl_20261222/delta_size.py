# ruff: noqa: F821  # 名由 exec 前一個研究檔提供
"""混合2（現有+TabICL）三季合併擬合，換算成引擎原始分嘅場內零和加減分。"""
from pathlib import Path
import sys
t0 = (Path(__file__).parent/'exotics.py').read_text(); exec(t0[:t0.index('div = json.load')])
t = p[p.part == 'test'].copy(); w = np.atleast_1d(fit(t, ['zs', 'lt'])); b0 = float(np.atleast_1d(fit(t, ['zs']))[0]); print('權重', w, '引擎單獨', b0)
u = t[['zs', 'lt']].to_numpy() @ w; t['d'] = 10*u/b0 - t.zs*10; t['d'] -= t.groupby('race').d.transform('mean')
print('加減分絕對值', t.d.abs().quantile([.5, .9, .99, 1]).round(2).to_dict(), 'raw 場內 SD', round(t.groupby('race').zs.std().mean()*10, 2))
t['new'] = t.zs*10+t.d; a = t.sort_values(['race', 'zs'], ascending=[1, 0]).groupby('race').n.first(); b = t.sort_values(['race', 'new'], ascending=[1, 0]).groupby('race').n.first()
print('首選一樣', round((a == b).mean(), 3), 'raw 均值唔變', round(t.zs.mean()*10, 2), round(t.new.mean(), 2), 'SD', round(t.groupby('race').new.std().mean(), 2))
