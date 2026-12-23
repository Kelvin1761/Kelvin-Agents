"""Colab：澳洲馬新模型加一組新因素（EXP-20261224-21 至 -31，每張單只有一組 z_ 欄）。O＝現行；A＝加本組；P1／P2＝本組欄場內打亂（量雜訊）。"""
import glob, time
from datetime import date, timedelta
import numpy as np, pandas as pd
SKIP = {'race_id', 'date', 'horse_no', 'finish_pos'}


def folds(days):
    days = sorted(set(days)); start = date.fromisoformat(days[60]); last = date.fromisoformat(days[-1])
    while start <= last:
        stop = start + timedelta(days=14)
        yield start.isoformat(), stop.isoformat()
        start = stop


def feats(df, arm):
    z = [k for k in df.columns if k.startswith('z_')]; c = [k for k in df.columns if k not in SKIP and (arm != 'O' or k not in z)]
    X = df[c].astype(float)
    if arm.startswith('P'):                      # 整組一齊調位，保留場內分佈同缺值
        r = np.random.default_rng(int(arm[1:])).random(len(df)); a = np.lexsort((np.arange(len(df)), df['race_id'])); b = np.lexsort((r, df['race_id']))
        v = X[z].to_numpy().copy(); w = v.copy(); w[a] = v[b]; X[z] = w
    rel = [k for k in c if k not in ('distance_m', 'field_size')]
    return pd.concat([X, (X[rel] - X[rel].groupby(df['race_id']).transform('mean')).add_suffix('_d')], axis=1).to_numpy(np.float32)


def main():
    from tabicl import TabICLClassifier
    df = pd.concat([pd.read_csv(q) for q in sorted(glob.glob('/content/au_rows_*.csv'))], ignore_index=True)
    assert df.date.min() >= '2026-08-05' and df.date.max() <= '2026-11-23' and not df.duplicated(['race_id', 'horse_no']).any()
    assert len({k.split('_')[1] for k in df.columns if k.startswith('z_')}) == 1
    known = df.finish_pos.notna().to_numpy(); out = {'placebo': [], 'real': []}
    for seed in range(3):
        for arm in ('O', 'P1', 'P2', 'A'):
            X = feats(df, arm)
            for k, (lo, hi) in enumerate(folds(df.date)):
                t = time.time(); tr = (df.date < lo).to_numpy() & known; te = ((df.date >= lo) & (df.date < hi)).to_numpy()
                d = df.loc[te, ['race_id', 'date', 'horse_no', 'ability', 'finish_pos']].copy()
                for name, y in (('p_win', df.finish_pos == 1), ('p_top3', df.finish_pos <= 3)):
                    m = TabICLClassifier(random_state=20261222 + seed * 100 + k * 2 + (name == 'p_top3'), n_estimators=2)
                    m.fit(X[tr], y.to_numpy()[tr].astype(int)); d[name] = m.predict_proba(X[te])[:, 1]
                d['arm'] = arm; d['seed'] = seed; d['fold'] = k; out['real' if arm == 'A' else 'placebo'].append(d); print(seed, arm, lo, X.shape, round(time.time() - t), '秒', flush=True)
            for n, v in out.items():
                if v: pd.concat(v).to_csv(f'/content/pred_{n}.csv', index=False)


if __name__ == '__main__':
    main()
