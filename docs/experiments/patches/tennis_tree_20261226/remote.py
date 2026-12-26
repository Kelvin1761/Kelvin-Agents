# ruff: noqa: F821 - 接喺 dimension_deep_remote.py ＋ dimension_deep_tennis.py 後面一齊跑；fit／losses／trees／linear／summary／LGB／DIMS／prepare／folds_of／START_DAY 由前面提供
"""EXP-20261226-11：網球五條未用資料（輪次、近況、評分、同級、排名對手）＋發球比重合併一個樹模型，修正 v2 正式勝算。
每個開始日向前重訓（訓練段同測試段隔 14 日），對 v2 底；再逐條拆走。永遠唔改評分。
JOB_TREE = dict(part='main'|'null', drop=[剷走嘅線索], nulls=[起, 止]) 由派工寫入檔頭。"""
import math
import time

PARTS = ('round', 'form', 'rating', 'level', 'rank')
ARMS = (*PARTS, 'serve')


def daily_folds(day, ran):
    """頭 40% 日子只訓練（同原計法）；之後每個開始日重訓一次，只用開始日早過佢 14 日或以上、有賽果嘅場。"""
    first, folds = int(day.max() * .4) + 1, []
    for d in range(first, int(day.max()) + 1):
        te = (day == d) & ran
        if te.any():
            folds.append((ran & (START_DAY < START_DAY[te].min() - np.timedelta64(13, 'D')), te))
    return first, folds


def setup(t, drop=()):
    """樹睇嘅欄 = 五條線索各自第五條問題嘅欄；兩條共用嘅欄，仲有一條未剷就留。發球比重 = 起點校準多一欄。"""
    y, day = t.y.to_numpy(float), t.date.rank(method='dense').astype(int).to_numpy() - 1
    first, folds = daily_folds(day, np.isfinite(y))
    owner = {}
    for name in PARTS:
        leaves, raws = DIMS[name]
        for c in (f'm_{name}', *leaves, *raws):
            owner.setdefault(c, set()).add(name)
    cols = [c for c, who in owner.items() if who - set(drop)]
    filled = [c for c in cols if c.startswith('m_') or any(c in DIMS[n][0] for n in PARTS)]   # 同原計法：維度分同底層分補最早訓練段中位數，原始資料留空
    fill = t.loc[day < first, filled].astype(float).median().fillna(60.)
    Z = t[cols].astype(float)
    Z[filled] = Z[filled].fillna(fill)
    serve = np.zeros(len(t)) if 'serve' in drop else t.m_serve.to_numpy(float)
    return dict(y=y, day=day, folds=folds, cols=cols, fill={c: float(v) for c, v in fill.items()}, Z=Z.to_numpy(),
                X=np.column_stack([t.b1, t.b2, serve]), unit=pd.factorize(t.unit)[0])


def calibrated(t, s):
    """v2 底：b1、b2 喺同一套按日重訓入面重新校準。"""
    B, z = np.column_stack([np.ones(len(t)), t.b1, t.b2]), np.full(len(t), np.nan)
    for tr, te in s['folds']:
        z[te] = B[te] @ fit(B[tr], s['y'][tr], np.full(3, 1e-6))
    return z


def stat(delta, day):
    from scipy.stats import norm
    m, se = summary(delta, day)
    part = np.searchsorted(np.quantile(np.unique(day), [.25, .5, .75]), day, side='right')
    return dict(delta=m, se=se, lo=m - 1.96 * se, hi=m + 1.96 * se, p=float(norm.cdf(m / se)), detectable=-4 * se,
                parts=[float(delta[part == k].mean()) for k in range(4)])


def shuffled(unit, i):
    """同原計法一樣：同場（同開始日、同巡迴賽）入面調位。"""
    rng, order, perm = np.random.default_rng([20261224, i]), np.argsort(unit, kind='stable'), np.empty(len(unit), int)
    perm[order] = np.lexsort((rng.random(len(unit)), unit))
    return perm


def tree_value(node, x):
    """純 Python 計一棵 LightGBM 樹（上線用同一段）。"""
    while 'leaf_value' not in node:
        v, kind = x[node['split_feature']], node['missing_type']
        if math.isnan(v) and kind != 'NaN':
            v = 0.
        left = node['default_left'] if (kind == 'NaN' and math.isnan(v)) or (kind == 'Zero' and abs(v) <= 1e-35) else v <= node['threshold']
        node = node['left_child' if left else 'right_child']
    return node['leaf_value']


def freeze(t, s, drop):
    """上線版：全部有賽果嘅場、同一個程序 fit 一次；證明 ① 共用 trees() 重跑一模一樣 ② 純 Python 計返 LightGBM 個數。"""
    import lightgbm as lgb
    y, X, Z, tr = s['y'], s['X'], s['Z'], np.isfinite(s['y'])
    mu, sd = X[tr].mean(0), X[tr].std(0)
    sd = np.where(sd > 1e-9, sd, 1.)
    q = np.column_stack([np.ones(len(X)), (X - mu) / sd])
    b = fit(q[tr], y[tr], np.r_[np.full(q.shape[1] - 1, 1e-6), 10.])
    m = lgb.train(LGB, lgb.Dataset(Z[tr], y[tr], init_score=q[tr] @ b), 150)
    B = np.column_stack([np.ones(len(y)), t.b1, t.b2])
    b0 = fit(B[tr], y[tr], np.full(3, 1e-6))
    info = m.dump_model()['tree_info']

    def nodes(n):
        yield n
        for k in ('left_child', 'right_child'):
            if k in n:
                yield from nodes(n[k])
    assert all(n.get('decision_type', '<=') == '<=' for x in info for n in nodes(x['tree_structure']))
    raw = m.predict(Z, raw_score=True)
    py = np.array([sum(tree_value(x['tree_structure'], row) for x in info) for row in Z])
    again = trees(y, X, Z, [(tr, np.ones(len(y), bool))])
    check = dict(same_as_walk_forward=float(np.abs(again - (q @ b + raw)).max()), python_vs_lightgbm=float(np.abs(py - raw).max()))
    d = (q @ b + raw - B @ b0)[tr]
    frozen = dict(experiment='EXP-20261226-11', drop=list(drop), columns=s['cols'], fill=s['fill'], mu=mu.tolist(), sd=sd.tolist(), b=b.tolist(), b0=b0.tolist(),
                  lightgbm=lgb.__version__, params=LGB, rounds=150, rows=int(tr.sum()), date_to=str(t.date[tr].max()),
                  tours=sorted(t.tour.astype(str).unique()), tiers=sorted(t.tier.fillna('').astype(str).unique()),
                  side='主體 = b1 ≥ 0 嗰位；所有 z_ 欄乘方向；b2 = |b1|×挑戰賽', trees=info)
    return frozen, check, dict(sd=float(d.std()), q=np.quantile(d, [.01, .1, .5, .9, .99]).tolist(), over_02=float((np.abs(d) > .2).mean()))


def main_tree(job, folder, out):
    started = time.time()
    drop = tuple(job.get('drop', ()))
    if set(PARTS) <= set(drop):
        raise ValueError('五條樹線索全部剷走：淨發球或者冇特徵，依登記放低')
    files = sorted(Path(folder).glob('tennis.*.csv'))
    if not files:
        raise FileNotFoundError('搵唔到輸入表')
    t = prepare(pd.concat([pd.read_csv(f) for f in files], ignore_index=True))
    assert set(drop) <= set(ARMS)
    s = setup(t, drop)
    z0 = calibrated(t, s)
    ok = np.isfinite(z0)
    y, day = s['y'][ok], s['day'][ok]
    l0 = losses(y, z0[ok])
    res = dict(job=job, rows=int(ok.sum()), days=int(len(np.unique(day))), refits=len(s['folds']), date_from=str(t.date[ok].min()),
               date_to=str(t.date[ok].max()), columns=s['cols'], base_loss=float(l0.mean()))
    if job['part'] == 'null':
        res['nulls'] = {}
        for i in range(*job['nulls']):
            p = shuffled(s['unit'], i)
            X = s['X'].copy()
            X[:, 2] = X[p, 2]
            res['nulls'][i] = float((losses(y, trees(s['y'], X, s['Z'][p], s['folds'])[ok]) - l0).mean())
            print('null', i, round(res['nulls'][i], 6), f'{time.time() - started:.0f}s', flush=True)
    else:
        B, ran = np.column_stack([np.ones(len(t)), t.b1, t.b2]), np.isfinite(s['y'])
        z6 = np.full(len(t), np.nan)
        for tr, te in folds_of(s['day']):                                 # 接線核對：要等於 EXP-20261226-10 網球 base_loss
            z6[te & ran] = B[te & ran] @ fit(B[tr & ran], s['y'][tr & ran], np.full(3, 1e-6))
        res['wiring_base_loss_6fold'] = float(losses(s['y'][np.isfinite(z6)], z6[np.isfinite(z6)]).mean())
        tick = time.time()
        full = trees(s['y'], s['X'], s['Z'], s['folds'])
        res['seconds_per_arm'] = time.time() - tick
        lf, raw = losses(y, full[ok]), t.b1.to_numpy(float)[ok]
        res['primary'] = stat(lf - l0, day)
        res['ship'] = stat(losses(y, raw + full[ok] - z0[ok]) - losses(y, raw), day)          # 上線形式：現行 v2 加「候選減校準底」
        cohorts, g = {}, t[ok]
        for name, col in (('tour', g.tour), ('challenger', g.tier.eq('CHALLENGER')), ('surface', g.surface)):
            col = col.fillna('').astype(str).to_numpy()
            for v in sorted(set(col)):
                cohorts[f'{name}={v}'] = dict(n=int((col == v).sum()), delta=float((lf - l0)[col == v].mean()))
        res['report'] = dict(stale=stat(l0 - losses(y, raw), day), cohorts=cohorts,
                             serve_linear=stat(losses(y, linear(s['y'], B, s['X'][:, 2:], s['folds'])[ok]) - l0, day))
        print('primary', {k: v for k, v in res['primary'].items() if k != 'parts'}, f'{res["seconds_per_arm"]:.0f}s/arm', flush=True)
        if not drop:
            res['ablation'] = {}
            for k in ARMS:
                sk = setup(t, (k,))
                gone = [c for c in s['cols'] if c not in sk['cols']] + (['m_serve'] if k == 'serve' else [])
                res['ablation'][k] = dict(removed=gone, **stat(lf - losses(y, trees(sk['y'], sk['X'], sk['Z'], sk['folds'])[ok]), day))
                print('ablation', k, round(res['ablation'][k]['delta'], 6), f'{time.time() - started:.0f}s', flush=True)
        res['frozen'], res['check'], res['delta_fav'] = freeze(t, s, drop)
    res['seconds'] = time.time() - started
    Path(out).write_text(json.dumps(res, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__' and 'JOB_TREE' in globals():
    main_tree(JOB_TREE, '/content', '/content/tree.json')
