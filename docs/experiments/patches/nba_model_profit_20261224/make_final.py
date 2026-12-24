"""由 EXP-47 train.py 產生「最終模型」程式：同一套設定，用到 2025-26 季完，只存模型同校準，唔出測試分。用法：make_final.py train.py final.py"""
import sys
s = open(sys.argv[1], encoding='utf-8').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, a
    s = s.replace(a, b)


sub("import glob, json, os, sys, time", "import glob, json, os, pickle, sys, time")
i, j = s.index('rows, info = [], {}'), s.index("pd.concat(rows).to_csv")
s = s[:i] + '''T, out = 2027, {'columns': F, 'edges': EDGES.tolist(), 'ymax': YMAX}
tr, va = np.flatnonzero(season <= T - 2), np.flatnonzero(season == T - 1)
if SMOKE:
    tr = tr[-20000:]
act = y.MIN.to_numpy().astype(float)
cls = np.clip(np.searchsorted(EDGES, act, side='left') - 1, 0, len(EDGES) - 2)
past = np.r_[tr, va]
_, b, n = fit(dict(objective='multi:softprob', num_class=len(EDGES) - 1, eta=.06), tr, va, cls, rounds=600)
out['mids'], out['minutes'] = [float(act[past][cls[past] == j].mean()) for j in range(len(EDGES) - 1)], bytes(b.save_raw('ubj'))
for s in STATS:
    lab = y[s].to_numpy().astype(float)
    smu = np.clip(t[f'z_rate_s_{s.lower()}'].to_numpy(), .05, None)
    start = np.log(smu / t.z_minutes_s.to_numpy())
    a, b, n1 = fit(dict(objective='count:poisson'), tr, va, lab, act, start + np.log(act))
    q = calibrate(lab[va], a.predict(xgb.DMatrix(X.iloc[va].assign(actual=act[va].astype('float32')), base_margin=(start + np.log(act))[va])))
    out[s] = dict(two=bytes(b.save_raw('ubj')), q=q.tolist())
    a, b, n2 = fit(dict(objective='count:poisson'), tr, va, lab, None, np.log(smu))
    q3 = calibrate(lab[va], a.predict(xgb.DMatrix(X.iloc[va], base_margin=np.log(smu[va]))))
    out[s].update(direct=bytes(b.save_raw('ubj')), q3=q3.tolist(), rounds=[n1, n2])
    print(s, n1, n2, f'{time.time() - T0:.0f}s', flush=True)
pickle.dump(out, open(f'{ROOT}/final.pkl', 'wb'))
'''
open(sys.argv[2], 'w', encoding='utf-8').write(s)
