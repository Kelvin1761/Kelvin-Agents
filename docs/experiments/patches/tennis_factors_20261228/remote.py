# ruff: noqa: F821 - 接喺 dimension_deep_remote.py ＋ dimension_deep_tennis.py ＋ tennis_tree_20261226/remote.py ＋ tennis_mlalone_20261227/remote.py 後面一齊跑
"""網球單獨用機器學習（A）逐組因素邊際貢獻 ＋ 未用賽前公開因素。
重用 -11 setup() 同 EXP-20261227-02 嘅 alone_inputs()／mirror()／booster()／odd()／pick_rounds()／alone()／report()，唔重複定義。
統一方向（由 judge.py 計）：drop 臂 = A − drop_k，add 臂 = add_k − A，負數一律代表嗰組因素有幫助。
輸出每臂每個開始日嘅 log-loss 總和（唔存逐場表）。永遠唔改評分。
JOB_FACTOR = dict(arms=[...], rounds=<int|None>, phase=1|2, extra_groups=[...]) 由派工寫入檔頭。"""

FACTOR_GROUPS = ('serve', 'rating', 'form', 'rank', 'level', 'round')
DROP_ARMS = tuple(f'drop_{k}' for k in FACTOR_GROUPS)
ADD_ARMS = ('add_h2h', 'add_pressure')
EXTRA_COLS = {
    'switch': ['z_switch_diff', 'z_switch_surface_streak', 'z_switch_n30_surface'],
    'fatigue': ['z_fatigue_days_gap', 'z_fatigue_m30', 'z_fatigue_svg30', 'z_fatigue_deciding30'],
    'extra': ['z_extra_df_rate', 'z_extra_hold_rate', 'z_extra_break_rate', 'z_extra_bp_conv', 'z_extra_deciding', 'z_extra_comeback', 'z_extra_rank_pts'],
}
EXTRA_ARMS = tuple(f'add_{k}' for k in EXTRA_COLS)
ALL_FACTOR_ARMS = (*DROP_ARMS, *ADD_ARMS, *EXTRA_ARMS)
BASE_PRESSURE_FILL = ('m_pressure', 'z_pressure_edge', 'z_pressure_big')


def factor_owners(s):
    """同 -11 setup() 完全同一套擁有權表，只係多加 serve 組。"""
    owner = {}
    for name in PARTS:
        leaves, raws = DIMS[name]
        for c in (f'm_{name}', *leaves, *raws):
            owner.setdefault(c, set()).add(name)
    for c in SERVE:
        owner.setdefault(c, set()).add('serve')
    return owner


def load_tables(folder, extra_groups=()):
    """讀 tennis2/tennis.*.csv；如有 extra_groups 就讀 sidecar tennis_ext.*.csv 並逐行核對 match_id／date／tour。"""
    base_files = sorted(Path(folder).glob('tennis.*.csv'))
    if not base_files:
        raise FileNotFoundError('搵唔到輸入表 tennis.*.csv')
    raw = pd.concat([pd.read_csv(f) for f in base_files], ignore_index=True)
    if not extra_groups:
        return raw
    ext_files = sorted(Path(folder).glob('tennis_ext.*.csv'))
    if not ext_files:
        raise FileNotFoundError('指定咗 extra_groups 但搵唔到 tennis_ext.*.csv')
    ext = pd.concat([pd.read_csv(f) for f in ext_files], ignore_index=True)
    if len(ext) != len(raw) or not (ext['match_id'].to_numpy() == raw['match_id'].to_numpy()).all() \
            or not (ext['date'].astype(str).to_numpy() == raw['date'].astype(str).to_numpy()).all() \
            or not (ext['tour'].astype(str).to_numpy() == raw['tour'].astype(str).to_numpy()).all():
        raise ValueError('tennis_ext 同 tennis 主表唔係逐行對齊')
    need = [c for g in extra_groups for c in EXTRA_COLS[g]]
    missing = [c for c in need if c not in ext.columns]
    if missing:
        raise ValueError(f'tennis_ext 缺少欄位：{missing}')
    return pd.concat([raw.reset_index(drop=True), ext[need].reset_index(drop=True)], axis=1)


def factor_inputs(raw, s, arm):
    """回傳 (y, Z, diff, names, removed, added)。所有臂都完全唔睇 v2（冇 b1/b2/z_rating_model/z_h2h_n/m_serve）。"""
    ya, Za, diff_a, names_a = alone_inputs(raw, s, with_b1=False)
    if arm == 'A':
        return ya, Za, diff_a, names_a, [], []
    if arm in DROP_ARMS:
        group = arm[len('drop_'):]
        owners = factor_owners(s)
        removed = [c for c in names_a if c in owners and not (owners[c] - {group})]
        assert removed, f'{arm} 冇任何專屬欄位可以剷走'
        keep_idx = [i for i, c in enumerate(names_a) if c not in removed]
        names = [names_a[i] for i in keep_idx]
        diff = diff_a[keep_idx]
        Z = Za[:, keep_idx]
        added = []
    elif arm == 'add_h2h':
        t = prepare(raw.assign(z_rating_model=1.))
        add_df = pd.DataFrame({'z_h2h_edge': t['z_h2h_edge'].astype(float).fillna(0.)})
        Z = np.column_stack([Za, add_df.to_numpy()])
        names = [*names_a, 'z_h2h_edge']
        diff = np.r_[diff_a, True]
        removed, added = [], ['z_h2h_edge']
    elif arm == 'add_pressure':
        t = prepare(raw.assign(z_rating_model=1.))
        cols = ['m_pressure', 'z_pressure_edge', 'z_pressure_big', 'z_pressure_tiebreak', 'z_pressure_saved']
        add_df = t[cols].astype(float)
        for c in BASE_PRESSURE_FILL:
            add_df[c] = add_df[c].fillna(0.)
        Z = np.column_stack([Za, add_df.to_numpy()])
        names = [*names_a, *cols]
        diff = np.r_[diff_a, np.ones(len(cols), dtype=bool)]
        removed, added = [], cols
    elif arm in EXTRA_ARMS:
        group = arm[len('add_'):]
        cols = list(EXTRA_COLS[group])
        add_df = raw[cols].astype(float)                              # 原始賽前差值：缺就留空，唔補常數
        Z = np.column_stack([Za, add_df.to_numpy()])
        names = [*names_a, *cols]
        diff = np.r_[diff_a, np.ones(len(cols), dtype=bool)]
        removed, added = [], cols
    else:
        raise ValueError(f'唔識嘅臂：{arm}')
    assert not {'b1', 'b2', 'z_rating_model', 'z_h2h_n', 'm_serve'} & set(names)
    assert all(c.startswith(('z_', 'm_')) for c in np.array(names)[diff]), '差值欄要係「主體減對手」'
    assert [c for c, d in zip(names, diff) if not d] == CONTEXT
    return ya, Z, diff, names, removed, added


def col_coverage(raw, cols):
    out = {}
    for c in cols:
        if c in raw.columns:
            out[c] = float(pd.to_numeric(raw[c], errors='coerce').notna().mean())
    return out


def main_factors(job, folder, out):
    started = time.time()
    arms = list(job['arms'])
    extra_groups = list(job.get('extra_groups') or ())
    rounds = job.get('rounds')
    assert arms and arms[0] == 'V'
    allowed = {'V', 'A', *DROP_ARMS, *ADD_ARMS, *(f'add_{g}' for g in extra_groups)}
    assert set(arms) <= allowed, f'臂唔喺今次範圍：{set(arms) - allowed}'
    if rounds is not None and rounds not in GRID:
        raise ValueError(f'rounds 唔喺名單：{rounds}')
    if rounds is None and 'A' not in arms:
        raise ValueError('冇指定 rounds 就一定要喺同一張單跑 A')
    raw = load_tables(folder, extra_groups)
    t = prepare(raw)
    s = setup(t)
    z0 = calibrated(t, s)
    ok, yr = np.isfinite(z0), raw.y.to_numpy(float)
    side = np.where(raw.z_rating_model < 0, -1., 1.)
    B, ran = np.column_stack([np.ones(len(t)), t.b1, t.b2]), np.isfinite(s['y'])
    z6 = np.full(len(t), np.nan)
    for tr, te in folds_of(s['day']):
        z6[te & ran] = B[te & ran] @ fit(B[tr & ran], s['y'][tr & ran], np.full(3, 1e-6))
    res = dict(
        job=job,
        wiring_base_loss_6fold=float(losses(s['y'][np.isfinite(z6)], z6[np.isfinite(z6)]).mean()),
        columns=dict(M=s['cols']),
        removed={},
        added={},
        rounds=rounds,
        val_loss={},
        coverage={},
        seconds_per_arm={},
    )
    z = dict(V=side * z0)
    first = int(s['day'].max() * .4) + 1
    if rounds is None:
        ya, Za, diff_a, _, _, _ = factor_inputs(raw, s, 'A')
        assert np.array_equal(ya, yr, equal_nan=True)
        rounds, res['val_loss']['A'] = pick_rounds(ya, Za, diff_a, s['day'], first)
        res['rounds'] = int(rounds)
    for arm in arms[1:]:
        tick = time.time()
        ya, Z, diff, names, removed, added = factor_inputs(raw, s, arm)
        assert np.array_equal(ya, yr, equal_nan=True)
        res['columns'][arm] = dict(zip(names, map(bool, diff)))
        if removed:
            res['removed'][arm] = removed
        if added:
            res['added'][arm] = added
            res['coverage'][arm] = col_coverage(raw[ok], added)
        z[arm] = alone(ya, Z, diff, s['folds'], int(rounds))
        assert np.isfinite(z[arm][ok]).all()
        res['seconds_per_arm'][arm] = time.time() - tick
        print(arm, f'cols={len(names)}', f'rounds={rounds}', f'{res["seconds_per_arm"][arm]:.0f}s', flush=True)
    d, g = s['day'][ok], raw[ok]
    days = np.unique(d)
    idx = np.searchsorted(days, d)
    groups = dict(ATP=g.tour.eq('ATP').to_numpy(), WTA=g.tour.eq('WTA').to_numpy(), CHALLENGER=g.tier.eq('CHALLENGER').to_numpy())
    res.update(
        rows=int(ok.sum()),
        date_from=str(t.date[ok].min()),
        date_to=str(t.date[ok].max()),
        days=days.tolist(),
        n=np.bincount(idx).tolist(),
        part=np.searchsorted(np.quantile(days, [.25, .5, .75]), days, side='right').tolist(),
        sums={k: np.bincount(idx, losses(yr[ok], v[ok])).tolist() for k, v in z.items()},
        report={k: report(yr[ok], v[ok], groups) for k, v in z.items()},
        seconds=time.time() - started,
    )
    Path(out).write_text(json.dumps(res, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__' and 'JOB_FACTOR' in globals():
    main_factors(JOB_FACTOR, '/content', '/content/factors.json')
