"""EXP-20261223-32 Colab：O＝沙田跑馬地一齊訓練（現行）；A＝兩個馬場各自訓練、各自預測。"""
import glob, time
import numpy as np, pandas as pd
SEASONS = [('2021-09-01', '2022-08-31'), ('2022-09-01', '2023-08-31'), ('2023-09-01', '2024-07-31')]


def feats(df):
    c = [k for k in df.columns if (k in ('raw', 'debut') or k.startswith(('m_', 'f_', 'x_')))]
    X = df[c].astype(float); rel = [k for k in c if k not in ('x_awt', 'x_hv', 'x_dist', 'x_field')]
    return pd.concat([X, (X[rel] - X[rel].groupby(df['race']).transform('mean')).add_suffix('_d')], axis=1).to_numpy(np.float32)


def main():
    from tabicl import TabICLClassifier
    df = pd.concat([pd.read_csv(q) for q in sorted(glob.glob('/content/features_*.csv'))], ignore_index=True)
    assert df.date.min() >= '2020-09-01' and df.date.max() <= '2024-07-31'
    y = (df.pos <= 3).astype(int).to_numpy(); res = []
    for seed in range(3):
        for arm in 'OA':
            X = feats(df)
            for lo, hi in SEASONS:
                t = time.time(); tr = (df.date < lo).to_numpy(); te = ((df.date >= lo) & (df.date <= hi)).to_numpy()
                hv = (df.x_hv == 1).to_numpy(); d = df.loc[te, ['race', 'date', 'n', 'raw']].copy(); p = np.full(len(df), np.nan)
                for part in ([np.ones(len(df), bool)] if arm == 'O' else [hv, ~hv]):
                    m = TabICLClassifier(random_state=seed, n_estimators=2); m.fit(X[tr & part], y[tr & part]); p[te & part] = m.predict_proba(X[te & part])[:, 1]
                assert not np.isnan(p[te]).any(); d['p'] = p[te]; d['arm'] = arm; d['seed'] = seed; res.append(d)
                print(seed, arm, lo, X.shape, round(time.time() - t), '秒', flush=True)
            pd.concat(res).to_csv('/content/pred.csv', index=False)


if __name__ == '__main__':
    main()
