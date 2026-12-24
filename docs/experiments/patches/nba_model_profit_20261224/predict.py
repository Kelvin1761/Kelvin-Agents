"""用最終模型計 2026-27 每個球員每項數據嘅完整分佈（本機）。用法：predict.py <feat csv> <final.pkl> <out.npz>
final.pkl 只可以用自己 Colab 單嘅結果。輸出冇賽果。"""
import pickle, sys
import numpy as np, pandas as pd, xgboost as xgb
from scipy.stats import nbinom

t, m = pd.read_csv(sys.argv[1]), pickle.load(open(sys.argv[2], 'rb'))
for c in t.select_dtypes('float'):                                                          # 同 pack.py 一樣嘅捨入，訓練同預測先一致
    t[c] = t[c].map(('%.5g' if c.startswith(('z_rate_s_', 'z_rate_k_')) or c == 'z_minutes_s' else '%.3g').__mod__).astype(float)
assert set(m['columns']) <= set(t), sorted(set(m['columns']) - set(t))
X = t[m['columns']].astype('float32')


def load(raw):
    b = xgb.Booster()
    b.load_model(bytearray(raw))
    b.set_param({'device': 'cpu'})
    return b


def nb(mu, k, top):
    p = nbinom.pmf(np.arange(top + 1)[None], k[:, None], (k / (k + mu))[:, None])
    p[:, -1] += 1 - p.sum(1)
    return np.clip(p, 1e-12, 1)


def apply(q, mu):
    v = np.exp(q[0] + q[1] * np.log(np.clip(mu, .02, None)))
    return v, np.exp(np.clip(q[2] + q[3] * np.log(v), -3, 7))


pm = load(m['minutes']).predict(xgb.DMatrix(X))
out = dict(game_id=t.game_id, date=t.date.to_numpy(str), player_id=t.player_id, em=pm @ np.array(m['mids']))
for s in ('PTS', 'REB', 'AST', 'FG3M'):
    smu = np.clip(t[f'z_rate_s_{s.lower()}'].to_numpy(), .05, None)
    start, two, b = np.log(smu / t.z_minutes_s.to_numpy()), 0, load(m[s]['two'])
    for j, c in enumerate(m['mids']):
        two = two + pm[:, j:j + 1] * nb(*apply(m[s]['q'], b.predict(xgb.DMatrix(X.assign(actual=np.float32(c)), base_margin=start + np.log(c)))), m['ymax'][s])
    direct = nb(*apply(m[s]['q3'], load(m[s]['direct']).predict(xgb.DMatrix(X, base_margin=np.log(smu)))), m['ymax'][s])
    out[s] = ((two + direct) / 2).astype('float32')
np.savez_compressed(sys.argv[3], **out)
print(len(t), '行', t.date.min(), t.date.max(), {s: round(float((out[s] @ np.arange(out[s].shape[1])).mean()), 2) for s in ('PTS', 'REB', 'AST', 'FG3M')})
