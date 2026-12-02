"""EXP-20261202-05：M2 擬合同判決（arms 凍結：V2、P0、P1；指標同 EXP-20261111-03）。"""
import pickle, os, random, collections, json, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
R = pickle.load(open(HERE + '/min_corpus_m2.pkl', 'rb'))
R = [r for r in R if r['m_hl'] >= 15 and r['spread'] is not None]
DEV_END = '2026-02-08'
dev = [r for r in R if r['season'] == '2025-26' and r['day'] <= DEV_END]
hold = [r for r in R if r['season'] == '2025-26' and r['day'] > DEV_END]
new = [r for r in R if r['season'] == '2026-27']


def feats(r, arm):
    hi = 1.0 if r['m_hl'] >= 28 else 0.0; lo = 1.0 if r['m_hl'] < 22 else 0.0; sp = min(r['spread'], 16.0)
    f = [1.0, r['m_hl'], r['m_season'] - r['m_hl'], r['m_last'] - r['m_hl'], r['m_l10'] - r['m_hl'], max(r['m_hl'] - 32, 0.0)]
    b2b = 1.0 if r['rest'] == 1 else 0.0
    f += [b2b, b2b * hi, 1.0 if r['gap_last'] > 7 else 0.0, 1.0 if r['missed_prev'] else 0.0]
    f += [sp * hi, sp * lo, sp, max(sp - 8, 0.0) * hi, (1.0 if r['is_fav'] else 0.0) * sp * hi]
    sp_ = 1.0 if r['started_prev'] else 0.0
    f += [sp_, r['start_share'], sp_ - r['start_share']]
    f += [r['pool_prev'], r['pool_prev'] * lo]
    pp = r['pool_persist']
    if arm in ('P0', 'P1'):
        f += [pp]
    if arm == 'P1':
        f += [pp * sp_, (1.0 if pp > 0 else 0.0) * (r['m_last'] - r['m_hl'])]
    return f


def fit(rows, arm):
    X = np.array([feats(r, arm) for r in rows]); y = np.array([r['y'] for r in rows])
    return np.linalg.lstsq(X, y, rcond=None)[0]


def pred(rows, arm, b):
    return np.array([feats(r, arm) for r in rows]) @ b


def dmae(rows, p, ref):
    y = np.array([r['y'] for r in rows]); d = np.abs(y - p) - np.abs(y - ref)
    days = collections.defaultdict(list)
    for v, r in zip(d, rows): days[r['day']].append(v)
    ks = sorted(days); rnd = random.Random(5); bs = []
    for _ in range(1000):
        x = [v for k in (rnd.choice(ks) for _ in ks) for v in days[k]]; bs.append(sum(x) / len(x))
    bs.sort()
    return {'n': len(rows), 'mae_ref': float(np.abs(y - ref).mean()), 'mae': float(np.abs(y - p).mean()),
            'delta': float(d.mean()), 'ci95': [bs[25], bs[974]]}


out = {'n': {'dev': len(dev), 'holdout': len(hold), 'season': len(new)},
       'persist_rows': {k: sum(1 for r in v if r['pool_persist'] > 0) for k, v in (('dev', dev), ('holdout', hold), ('season', new))}}
ddays = sorted({r['day'] for r in dev}); cuts = [ddays[int(len(ddays) * q)] for q in (.4, .55, .7, .85)] + ['9999']
for arm in ('P0', 'P1'):
    folds = []
    for i in range(4):
        tr = [r for r in dev if r['day'] < cuts[i]]; va = [r for r in dev if cuts[i] <= r['day'] < cuts[i + 1]]
        folds.append(dmae(va, pred(va, arm, fit(tr, arm)), pred(va, 'V2', fit(tr, 'V2')))['delta'])
    bv, ba = fit(dev, 'V2'), fit(dev, arm)
    res = {'dev_folds': folds, 'all_folds_negative': all(v < 0 for v in folds)}
    for nm, rows in (('holdout', hold), ('season', new)):
        res[nm] = dmae(rows, pred(rows, arm, ba), pred(rows, 'V2', bv))
        sub = [r for r in rows if r['pool_persist'] >= 20]
        res[nm + '_subset_persist20'] = dmae(sub, pred(sub, arm, ba), pred(sub, 'V2', bv)) if len({r['day'] for r in sub}) >= 2 else {'n': len(sub)}
    res['coef_new'] = [float(x) for x in ba[-(1 if arm == 'P0' else 3):]]
    res['candidate'] = (res['all_folds_negative'] and res['holdout']['ci95'][1] <= 0 and res['season']['ci95'][1] <= 0
                        and any(res[k].get('ci95', [0, 1])[1] < 0 for k in ('holdout_subset_persist20', 'season_subset_persist20')))
    out[arm] = res
json.dump(out, open(HERE + '/result_m2.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
