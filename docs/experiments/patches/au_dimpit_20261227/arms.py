# ruff: noqa: F821 - 接喺 dimension_deep_remote.py ＋ dimension_deep_au.py ＋ 內嵌正式尺後面一齊跑
"""EXP-20261227-01：澳洲近績穩定性、試閘備戰「未用資料」交 au_logloss_ruler v2 判。
樹模型、折、欄位、seed 同 EXP-20261226-10 一字不改；只將預測交俾正式尺。永遠唔改評分。"""
import time
import au_logloss_ruler as R

GROUPS = {'stability': dict(runs=RUNS, upstat=z('spell', 'first_n', 'first_rate', 'second_n', 'second_rate', 'third_n', 'third_rate'),
                            prize=z('cmove', 'prize_log')),
          'preparation': dict(trial=z('trial', 'n_prep', '1_frac', '1_margin', '1_days', '2_frac', '2_margin', '2_days'), runs=RUNS,
                              debut=z('debut', 'first', 'age', 'male', 'gelding'))}
KEEP = ('verdict', 'reason', 'checks', 'races', 'days', 'dlogloss', 'p_dlogloss_ge0_boot', 'beats_null_share',
        'gold_pp', 'good_pp', 'auc_delta', 'top2_any_hit_pp')


def read_table(folder, name):
    files = sorted(Path(folder).glob(f'{name}.*.csv'))
    if not files:
        raise FileNotFoundError(f'搵唔到 {name} 輸入表')
    return prepare(pd.concat([pd.read_csv(f) for f in files], ignore_index=True))


def setup(t, dim):
    """同 run() 開頭一樣：底校準欄、6 折、計分範圍、底層分補值、比重欄。"""
    y, unit = t.y.to_numpy(float), pd.factorize(t.unit)[0]
    day = t.date.rank(method='dense').astype(int).to_numpy() - 1
    B, ran = np.column_stack([np.ones(len(y)), t.b1, t.b2]), np.isfinite(y)
    folds = [(tr & ran, te & ran) for tr, te in folds_of(day)]
    z0 = np.full(len(y), np.nan)
    for tr, te in folds:
        z0[te] = B[te] @ fit(B[tr], y[tr], np.full(3, 1e-6))
    early = day < day[folds[0][1]].min()
    own = t[[f'm_{dim}', *DIMS[dim][0]]].astype(float)
    own = own.fillna(own[early].median()).fillna(60.).to_numpy()
    start = np.column_stack([B[:, 1:], columns('weight', own, None, None, unit)])
    return dict(y=y, unit=unit, folds=folds, z0=z0, ok=np.isfinite(z0), own=own, start=start)


def tree(t, s, cols):
    raw = t[list(cols)].to_numpy(float).reshape(len(t), -1)
    return trees(s['y'], s['start'], columns('unused', s['own'], raw, None, s['unit']), s['folds'])


def dump(t, ok, score):
    """→ 正式尺輸入（同 au_eval dump：每場 rows = 有名次嘅馬，次序同表一樣）。"""
    g = t.loc[ok, ['race_id', 'date', 'horse_no', 'finish_pos']].assign(ability=np.asarray(score, float)[ok])
    races = [dict(date=str(x.date.iloc[0]), meeting=rid.split('|')[1], race=int(rid.split('|')[2]),
                  rows=[dict(n=int(h), pos=int(p), ability=float(a)) for h, p, a in zip(x.horse_no, x.finish_pos, x.ability)])
             for rid, x in g.groupby('race_id', sort=False)]
    return R.eligible(races)


def arms_of(dim):
    cols = DIMS[dim][1]
    assert [c for v in GROUPS[dim].values() for c in v] == cols, '分組要同原本欄位同次序（樹模型睇欄序）'
    out = {'T0': [], 'T1': cols}
    for g, c in GROUPS[dim].items():
        out[f'T1-{g}'], out[f'T0+{g}'] = [k for k in cols if k not in c], c
    return out


def pairs_of(dim):
    return [('T0', 'T1'), ('A', 'T1'), ('A', 'T0'), *((f'T1-{g}', 'T1') for g in GROUPS[dim]), *(('T0', f'T0+{g}') for g in GROUPS[dim])]


def base_dumps(folder, out):
    """功效預估用：兩個底喺正式尺會計分嗰批馬（唔使 LightGBM）。"""
    for base, name in (('main', 'au'), ('aumix', 'aumix')):
        t = read_table(folder, name)
        Path(out, f'base_{base}.json').write_text(json.dumps(dict(races=dump(t, setup(t, 'stability')['ok'], t.ability))), encoding='utf-8')


def main_dimpit(job, folder, out):
    started, results = time.time(), []
    for base, name in (('main', 'au'), ('aumix', 'aumix')):
        t = read_table(folder, name)
        for dim in job['dims']:
            s = setup(t, dim)
            y, ok = s['y'], s['ok']
            pred = {k: tree(t, s, c) for k, c in arms_of(dim).items()}
            lose = lambda v: losses(y[ok], v[ok])  # noqa: E731
            got = [float((lose(pred['T1']) - lose(pred['T0'])).mean()), float((lose(pred['T1']) - lose(s['z0'])).mean())]
            want = job['expect'][base][dim]
            if any(w is not None and abs(g - w) > 6e-6 for g, w in zip(got, want)):
                raise SystemExit(f'接線核對唔過（{base} {dim}）：得 {got}，EXP-20261226-10 係 {want}；唔判')
            D = {k: dump(t, ok, v) for k, v in pred.items()} | {'A': dump(t, ok, t.ability)}
            for b, c in pairs_of(dim):
                r = R.evaluate(D[b], D[c], nnull=job['nnull'], seed=0, version='v2')
                results.append(dict(base=base, dim=dim, baseline=b, candidate=c, rebuilt=got, **{k: r[k] for k in KEEP if k in r}))
                print(base, dim, b, '→', c, r['verdict'], [round(v, 6) for v in r['dlogloss']], f'{time.time() - started:.0f}s', flush=True)
    Path(out).write_text(json.dumps(dict(job=job, results=results), ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__' and 'JOB_DIMPIT' in globals():
    main_dimpit(JOB_DIMPIT, '/content', '/content/dimpit.json')
