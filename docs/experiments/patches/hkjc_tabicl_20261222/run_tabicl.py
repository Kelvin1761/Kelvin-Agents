"""Colab：逐季 walk-forward TabICLv2。訓練＝之前季度；校準同混合權重只用訓練期內較後 30% 賽日嘅折外預測。"""
import json, os, sys, time
import numpy as np, pandas as pd
SEASONS = [('2021-09-01', '2022-08-31'), ('2022-09-01', '2023-08-31'), ('2023-09-01', '2024-07-31')]
def feats(df, group):
    c = [k for k in df.columns if k == 'raw' or k == 'debut' or k.startswith(('m_', 'f_'))]
    if group == 'F2': c += [k for k in df.columns if k.startswith('x_')]
    X = df[c].astype(float); g = X.groupby(df['race']); ctx = [k for k in c if k in ('x_awt', 'x_hv', 'x_dist', 'x_field')]
    rel = [k for k in c if k not in ctx]; Z = (X[rel]-g[rel].transform('mean')).add_suffix('_d')
    return pd.concat([X, Z], axis=1).to_numpy(np.float32)
def model(seed=0):
    if os.environ.get('FAKE'):
        from sklearn.ensemble import HistGradientBoostingClassifier
        return HistGradientBoostingClassifier(max_iter=30, random_state=seed)
    from tabicl import TabICLClassifier
    return TabICLClassifier(random_state=seed, n_estimators=2)
def prob(m, X, chunk=20000): return np.concatenate([m.predict_proba(X[i:i+chunk])[:, 1] for i in range(0, len(X), chunk)])
def main(path, out, limit):
    import signal
    def late(*_): raise TimeoutError
    if limit < 1e8: signal.signal(signal.SIGALRM, late); signal.alarm(int(limit))      # 單次 fit 卡住都要交返已完成部分
    t0 = time.time(); df = pd.concat([pd.read_csv(q) for q in path.split(',')], ignore_index=True); assert df.date.min() >= '2020-09-01' and df.date.max() <= '2024-07-31'
    y = (df.pos <= 3).astype(int).to_numpy(); F = {g: feats(df, g) for g in ('F1', 'F2')}; res = []
    for lo, hi in SEASONS:
        tr = (df.date < lo).to_numpy(); te = ((df.date >= lo) & (df.date <= hi)).to_numpy()
        days = sorted(df.date[tr].unique()); cut = days[int(len(days)*.7)]; a = tr & (df.date < cut).to_numpy(); b = tr & (df.date >= cut).to_numpy()
        for g, X in F.items():
            if time.time()-t0 > limit: print('時限到，交已完成部分', flush=True); return
            t = time.time(); m = model(); m.fit(X[a], y[a]); oof = prob(m, X[b]); m = model(); m.fit(X[tr], y[tr]); p = prob(m, X[te])
            for part, mask, q in (('oof', b, oof), ('test', te, p)):
                d = df.loc[mask, ['race', 'date', 'n', 'pos', 'raw']].copy(); d['p'] = q; d['season'] = lo[:4]; d['group'] = g; d['part'] = part; res.append(d)
            pd.concat(res).to_csv(out, index=False); print(lo, g, X.shape, int(tr.sum()), int(te.sum()), round(time.time()-t), '秒', flush=True)
if __name__ == '__main__':
    if len(sys.argv) > 2 and '-f' not in sys.argv: main(sys.argv[1], sys.argv[2], 1e9)
    else:
        import tabicl, torch; print('cuda', torch.cuda.is_available(), flush=True); print('tabicl', __import__('importlib.metadata',fromlist=['version']).version('tabicl')); 
        try: main(','.join(f'/content/features_{i}.csv' for i in range(3)), '/content/pred.csv', 5400)
        except TimeoutError: print('到時限，交已完成部分', flush=True)
