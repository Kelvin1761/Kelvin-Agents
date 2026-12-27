# ruff: noqa: F821 - 接喺 dimension_deep_remote.py ＋ dimension_deep_tennis.py ＋ tennis_tree_20261226/remote.py 後面一齊跑；np／pd／LGB／DIMS／prepare／setup／calibrated／trees／fit／losses／folds_of／START_DAY 由前面提供
"""EXP-20261227-02：網球機器學習單獨用定合併好。四臂 V／M／A／S 用 -11 同一輸入表、同一批計分場次、同一套按開始日重訓（隔 14 日）。
A／S 由原始表砌（主體 = match_id 指紋決定嗰位，同 v2 無關），每場正反兩個方向都訓練，預測取 (f(x)−f(−x))/2，令 v2 方向零影響。
輸出每臂每個開始日嘅 log-loss 總和（任何兩臂差值嘅按日總和 = 兩臂按日總和相減），唔輸出逐場表。永遠唔改評分。
JOB_ALONE = dict(arms=[...]) 由派工寫入檔頭。"""

GRID = (150, 300, 600, 1200)
SERVE = ['z_serve_edge', *DIMS['serve'][1]]
CONTEXT = ['x_hv', 'x_awt', 'x_dist']          # 挑戰賽、女子、硬地：唔係差值，掉轉主體唔變


def alone_inputs(raw, s, with_b1=False):
    """A（S 再加 b1）嘅欄。prepare 用全部 +1 方向 = 唔轉方向，m_ 欄同賽事條件照 -11 計法；z_rating_model 唔會入任何一欄。
    差值欄補 0（= 冇分別；正反兩方向合埋嘅中位數本身就係 0，同 -11「補最早段中位數」一致），原始資料留空。"""
    t = prepare(raw.assign(z_rating_model=1.))
    cols = [*s['cols'], *SERVE, *CONTEXT]
    Z = t[cols].astype(float)
    filled = [*s['fill'], 'z_serve_edge']
    Z[filled] = Z[filled].fillna(0.)
    if with_b1:
        Z['b1'] = raw.z_rating_model.astype(float)
    diff = np.array([c not in CONTEXT for c in Z.columns])
    assert not {'b1', 'b2', 'z_rating_model'} & set(cols) and 'z_h2h_n' not in Z
    assert all(c.startswith(('z_', 'm_')) or c == 'b1' for c in Z.columns[diff]), '差值欄要係「主體減對手」'
    return t.y.to_numpy(float), Z.to_numpy(), diff, list(Z.columns)


def mirror(Z, diff):
    W = Z.copy()
    W[:, diff] *= -1
    return W


def booster(y, Z, diff, tr, rounds):
    """每場正反兩個方向都放：差值反號、y 反轉、賽事條件唔變。參數照 -11（LGB），由零開始。"""
    import lightgbm as lgb
    return lgb.train(LGB, lgb.Dataset(np.vstack([Z[tr], mirror(Z[tr], diff)]), np.r_[y[tr], 1 - y[tr]]), rounds)


def odd(m, Z, diff, rounds=None):
    """(f(x) − f(−x))/2：主體掉轉，預測剛好反號。"""
    return (m.predict(Z, raw_score=True, num_iteration=rounds) - m.predict(mirror(Z, diff), raw_score=True, num_iteration=rounds)) / 2


def selection_split(y, day, first):
    """揀樹數只用最早訓練段（頭 40% 日子）：尾 20% 日子做驗證，訓練要早過驗證第一個開始日 14 日或以上。"""
    first_date = START_DAY[day >= first].min()
    early = np.isfinite(y) & (day < first) & (START_DAY < first_date - np.timedelta64(13, 'D'))
    eligible_days = np.unique(day[early])
    if len(eligible_days) < 2:
        raise ValueError('揀樹數資料不足')
    va = early & (day >= eligible_days[int(len(eligible_days) * .8)])
    tr = early & (START_DAY < START_DAY[va].min() - np.timedelta64(13, 'D'))
    if not tr.any():
        raise ValueError('揀樹數訓練資料不足')
    return tr, va


def pick_rounds(y, Z, diff, day, first):
    tr, va = selection_split(y, day, first)
    m = booster(y, Z, diff, tr, max(GRID))
    val = {k: float(losses(y[va], odd(m, Z[va], diff, k)).mean()) for k in GRID}
    return min(GRID, key=lambda k: (val[k], k)), val


def alone(y, Z, diff, folds, rounds):
    out = np.full(len(y), np.nan)
    for tr, te in folds:
        out[te] = odd(booster(y, Z, diff, tr, rounds), Z[te], diff)
    return out


def report(y, z, groups):
    """平均 log-loss、AUC、十格校準、分組；全部用原始表方向（主體同 v2 無關）。"""
    p, r, pos = 1 / (1 + np.exp(-z)), pd.Series(z).rank().to_numpy(), y == 1
    b = np.minimum((p * 10).astype(int), 9)
    return dict(loss=float(losses(y, z).mean()), auc=float((r[pos].sum() - pos.sum() * (pos.sum() + 1) / 2) / (pos.sum() * (~pos).sum())),
                calib=[dict(bin=k, n=int((b == k).sum()), p=float(p[b == k].mean()), y=float(y[b == k].mean())) for k in range(10) if (b == k).any()],
                groups={k: dict(n=int(g.sum()), loss=float(losses(y[g], z[g]).mean())) for k, g in groups.items() if g.any()})


def main_alone(job, folder, out):
    started = time.time()
    arms = list(job['arms'])
    assert arms[0] == 'V' and set(arms) <= {'V', 'M', 'A', 'S'}
    files = sorted(Path(folder).glob('tennis.*.csv'))
    if not files:
        raise FileNotFoundError('搵唔到輸入表')
    raw = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    t = prepare(raw)
    s = setup(t)
    z0 = calibrated(t, s)
    ok, yr = np.isfinite(z0), raw.y.to_numpy(float)
    side = np.where(raw.z_rating_model < 0, -1., 1.)            # 同 prepare 一樣；只用嚟將 V／M 轉返原始方向（log-loss 唔變）
    B, ran = np.column_stack([np.ones(len(t)), t.b1, t.b2]), np.isfinite(s['y'])
    z6 = np.full(len(t), np.nan)
    for tr, te in folds_of(s['day']):                             # 接線核對：要等於 EXP-20261226-10 網球 base_loss（同 -11 一樣）
        z6[te & ran] = B[te & ran] @ fit(B[tr & ran], s['y'][tr & ran], np.full(3, 1e-6))
    res = dict(job=job, wiring_base_loss_6fold=float(losses(s['y'][np.isfinite(z6)], z6[np.isfinite(z6)]).mean()), columns=dict(M=s['cols']), rounds={}, val_loss={}, seconds_per_arm={})
    z = dict(V=side * z0)
    first = int(s['day'].max() * .4) + 1
    for arm in arms[1:]:
        tick = time.time()
        if arm == 'M':
            z['M'] = side * trees(s['y'], s['X'], s['Z'], s['folds'])
        else:
            ya, Z, diff, names = alone_inputs(raw, s, arm == 'S')
            assert np.array_equal(ya, yr, equal_nan=True)
            res['rounds'][arm], res['val_loss'][arm] = pick_rounds(ya, Z, diff, s['day'], first)
            res['columns'][arm] = dict(zip(names, map(bool, diff)))
            z[arm] = alone(ya, Z, diff, s['folds'], res['rounds'][arm])
        assert np.isfinite(z[arm][ok]).all()
        res['seconds_per_arm'][arm] = time.time() - tick
        print(arm, res['rounds'].get(arm, ''), f'{res["seconds_per_arm"][arm]:.0f}s', flush=True)
    d, g = s['day'][ok], raw[ok]
    days = np.unique(d)
    idx = np.searchsorted(days, d)
    groups = dict(ATP=g.tour.eq('ATP').to_numpy(), WTA=g.tour.eq('WTA').to_numpy(), CHALLENGER=g.tier.eq('CHALLENGER').to_numpy())
    res.update(rows=int(ok.sum()), date_from=str(t.date[ok].min()), date_to=str(t.date[ok].max()), days=days.tolist(), n=np.bincount(idx).tolist(),
               part=np.searchsorted(np.quantile(days, [.25, .5, .75]), days, side='right').tolist(),      # 同 -11 stat() 四段一樣
               sums={k: np.bincount(idx, losses(yr[ok], v[ok])).tolist() for k, v in z.items()},
               report={k: report(yr[ok], v[ok], groups) for k, v in z.items()}, seconds=time.time() - started)
    Path(out).write_text(json.dumps(res, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__' and 'JOB_ALONE' in globals():
    main_alone(JOB_ALONE, '/content', '/content/alone.json')
