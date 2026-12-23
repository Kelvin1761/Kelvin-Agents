"""Colab：O／A／B × 種子 0–2，逐季 walk-forward，只出下一季預測。"""
import glob, time
import numpy as np, pandas as pd
SEASONS = [('2021-09-01', '2022-08-31'), ('2022-09-01', '2023-08-31'), ('2023-09-01', '2024-07-31')]


def feats(df, arm):
    c = [k for k in df.columns if k in ('raw', 'debut') or k.startswith(('m_', 'f_', 'x_'))]
    X = df[c].astype(float)
    if arm in 'AB': X = pd.concat([X, df[[k for k in df.columns if k.startswith('z_')]].astype(float)], axis=1)
    if arm == 'B':
        for k in [k for k in df.columns if k.startswith('b_')]: X[k[2:]] = df[k].astype(float)
    rel = [k for k in X.columns if k not in ('x_awt', 'x_hv', 'x_dist', 'x_field')]
    return pd.concat([X, (X[rel] - X[rel].groupby(df['race']).transform('mean')).add_suffix('_d')], axis=1).to_numpy(np.float32)


def main():
    from tabicl import TabICLClassifier
    df = pd.concat([pd.read_csv(q) for q in sorted(glob.glob('/content/features_*.csv'))], ignore_index=True)
    assert df.date.min() >= '2020-09-01' and df.date.max() <= '2024-07-31'
    y = (df.pos <= 3).astype(int).to_numpy(); res = []
    for seed in range(3):
        for arm in 'OAB':
            X = feats(df, arm)
            for lo, hi in SEASONS:
                t = time.time(); tr = (df.date < lo).to_numpy(); te = ((df.date >= lo) & (df.date <= hi)).to_numpy()
                m = TabICLClassifier(random_state=seed, n_estimators=2); m.fit(X[tr], y[tr])
                d = df.loc[te, ['race', 'date', 'n', 'raw']].copy(); d['p'] = m.predict_proba(X[te])[:, 1]; d['arm'] = arm; d['seed'] = seed; res.append(d)
                pd.concat(res).to_csv('/content/pred.csv', index=False); print(seed, arm, lo, X.shape, round(time.time() - t), '秒', flush=True)


main()
