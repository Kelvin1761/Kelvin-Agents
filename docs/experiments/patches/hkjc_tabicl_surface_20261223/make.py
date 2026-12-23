"""由已封存 features.csv.gz 加欄。用法：make.py <features.csv.gz> <輸出資料夾>"""
import sys
from pathlib import Path
import numpy as np, pandas as pd
d = pd.read_csv(sys.argv[1]); out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
S, L, P = (d[[f'x_l{i}_{k}' for i in range(1, 7)]].to_numpy(float) for k in ('same_surf', 'lbw', 'pos'))
known = ~np.isnan(S); same, oth = S == 1, S == 0


def mean(v, m):
    m = m & ~np.isnan(v); return np.where(m.any(1), np.where(m, v, 0).sum(1) / np.maximum(m.sum(1), 1), np.nan)


share = np.where(known.any(1), oth.sum(1) / np.maximum(known.sum(1), 1), np.nan)
d['z_oth_share'] = share; d['z_same_lbw'] = mean(L, same); d['z_oth_lbw'] = mean(L, oth)
d['z_pos_gap'] = d.x_oth_pos - d.x_same_pos
d['z_last_same_pos'] = np.where(same.any(1), P[np.arange(len(d)), same.argmax(1)], np.nan)
d['z_share_oth_pos'] = share * d.x_oth_pos
for k in ('m_stability', 'f_form_score', 'f_consistency_score'):
    d['b_' + k] = d[k] - .5 * np.nan_to_num(share) * np.maximum(0, d[k] - 60)
k = (len(d) + 2) // 3
for i in range(3): d.iloc[i * k:(i + 1) * k].to_csv(out / f'features_{i}.csv', index=False)
g = (d.x_awt == 0) & (share >= .5) & (d.x_oth_pos <= 5)
print(len(d), d.shape[1], d.date.min(), d.date.max(), 'G 組（連首季）', int(g.sum()), [c for c in d if 'odds' in c][:8])
