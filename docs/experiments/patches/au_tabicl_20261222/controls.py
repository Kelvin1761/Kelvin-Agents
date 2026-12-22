"""EXP-20261222-40 事後對照（只診斷，唔改判決）：同一批欄位嘅線性條件 logit；場內打亂 TabICL 預測嘅 null。"""
import sys
import numpy as np, pandas as pd
from scipy.optimize import minimize
from run_tabicl import folds, check_feature_columns
O = sys.argv[1]
f = pd.read_csv(O + '/full/features.csv.gz'); l = pd.read_csv(O + '/full/labels.csv.gz', usecols=['race_id', 'horse_no', 'finish_pos'])
p = pd.read_csv(O + '/pred.csv')
j = f.merge(l, on=['race_id', 'horse_no']).merge(p[['race_id', 'horse_no', 'p_win']], on=['race_id', 'horse_no'], how='left').sort_values(['date', 'race_id', 'horse_no'])
j['y'] = (j.finish_pos == 1).astype(float); j = j[j.groupby('race_id').y.transform('sum') == 1].reset_index(drop=True)
cols = [c for c in check_feature_columns(f.columns) if c not in ('distance_m', 'field_size')]
Z = j[cols] - j.groupby('race_id')[cols].transform('mean'); Z = (Z / Z.std().replace(0, 1)).to_numpy()
lp = np.log(j.p_win.clip(1e-6, 1 - 1e-6) / (1 - j.p_win.clip(1e-6, 1 - 1e-6))).to_numpy(); ab = (j.ability / 10).to_numpy()
y = j.y.to_numpy(); days = j.date.to_numpy(); rid = j.race_id.to_numpy()


def fit(X, m, ridge=0.0):
    _, r = np.unique(rid[m], return_inverse=True); X = X[m]; yy = y[m]; n = r.max() + 1
    def obj(w):
        u = X @ w; mx = np.full(n, -np.inf); np.maximum.at(mx, r, u); e = np.exp(u - mx[r]); s = np.bincount(r, e, n); q = e / s[r]
        return (np.log(s).sum() + mx.sum() - (u * yy).sum()) / n + ridge * (w @ w), X.T @ (q - yy) / n + 2 * ridge * w
    return minimize(obj, np.zeros(X.shape[1]), jac=True, method='L-BFGS-B').x


def nll(u, m):
    _, r = np.unique(rid[m], return_inverse=True); u = u[m]; n = r.max() + 1
    mx = np.full(n, -np.inf); np.maximum.at(mx, r, u); s = np.bincount(r, np.exp(u - mx[r]), n)
    out = np.zeros(n); np.add.at(out, r, y[m] * (np.log(s[r]) + mx[r] - u)); return out, np.array(days[m])[np.unique(r, return_index=True)[1]]


rng = np.random.default_rng(20261222); perm = lp.copy()
for idx in pd.Series(range(len(j))).groupby(rid).apply(list): perm[idx] = rng.permutation(lp[idx])
fl = list(folds(days)); R = {k: [] for k in ('linear_all_fields', 'linear_plus_tabicl', 'mix', 'null_shuffled_tabicl')}; D = []
lin = np.zeros(len(j))
for i, (tr, te) in enumerate(fl):
    lin[np.isin(days, te)] = (Z @ fit(Z, np.isin(days, tr), 0.002))[np.isin(days, te)]
for i, (tr, te) in enumerate(fl):
    if i == 0: continue
    cal = np.isin(days, [d for _, t in fl[:i] for d in t]); m = np.isin(days, te)
    arms = {'linear_all_fields': [lin], 'linear_plus_tabicl': [lin, lp], 'mix': [ab, lp], 'null_shuffled_tabicl': [ab, perm]}
    base, dd = nll(ab * fit(ab[:, None], cal)[0], m); D.append(dd)
    for k, a in arms.items():
        X = np.column_stack(a); R[k].append(base - nll(X @ fit(X, cal), m)[0])
d = np.concatenate(D); u, di = np.unique(d, return_inverse=True); cnt = np.bincount(di)
draw = rng.integers(0, len(u), (10000, len(u)))
def ci(x):
    s = np.bincount(di, x); b = s[draw].sum(1) / cnt[draw].sum(1); return f'{x.mean():+.5f} [{np.quantile(b,.025):+.5f}, {np.quantile(b,.975):+.5f}]'
E = {k: np.concatenate(v) for k, v in R.items()}
for k, v in E.items(): print(f'{k:24s} Δnll vs engine {ci(v)}')
print('TabICL 加喺線性之上        ', ci(E['linear_plus_tabicl'] - E['linear_all_fields'])); print('races', len(d), 'days', len(u))
