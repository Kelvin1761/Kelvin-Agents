# ruff: noqa: F821 - 接喺原本計法（dimension_deep_remote.py ＋ 該旺財嗰份）後面一齊跑
"""EXP-20261226-10 確認：原計法一字不改，只換對照底；每條線索另計對底淨得益、四段時間同賽馬護欄。永遠唔改評分。
JOB_CONFIRM = dict(domain, clues=[[維度, 問題]…], alt=第二個底：aumix 或者 z_rate_alt，冇就空, nulls) 由派工寫入檔頭。"""
import time

CALLS = []
CALL_NO = dict(weight=0, shape=1, unused=2)        # run() 入面第幾次預測係候選（第一輪未打亂）
_linear, _trees = linear, trees


def keep(z):
    if len(CALLS) < 3:                             # 之後全部係打亂對照，唔使留
        CALLS.append(z)
    return z


def linear(*a):
    return keep(_linear(*a))


def trees(*a):
    return keep(_trees(*a))


def base_of(t):
    y = t.y.to_numpy(float)
    day = t.date.rank(method='dense').astype(int).to_numpy() - 1
    B, ran, z = np.column_stack([np.ones(len(y)), t.b1, t.b2]), np.isfinite(y), np.full(len(y), np.nan)
    for tr, te in folds_of(day):
        z[te & ran] = B[te & ran] @ fit(B[tr & ran], y[tr & ran], np.full(3, 1e-6))
    return y, day, z


def race_stats(y, z0, z1, unit, day):
    """場內 AUC、Gold（真頭三全部喺首四選）、Good（首兩選都入三甲）：候選減底。"""
    from scipy.stats import rankdata
    rows = []
    for _, g in pd.DataFrame(dict(y=y, a=z0, b=z1, u=unit, d=day)).groupby('u'):
        n1 = int(g.y.sum())
        if n1 < 3 or n1 == len(g):
            continue
        r = []
        for z in (g.a.to_numpy(), g.b.to_numpy()):
            rank, top = rankdata(z), np.argsort(-z, kind='stable')
            hit = g.y.to_numpy()[top]
            r.append(((rank[g.y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * (len(g) - n1)), hit[:4].sum() == n1, hit[:2].sum() == 2))
        rows.append((g.d.iloc[0], *(float(q) - float(p) for p, q in zip(*r))))
    v = np.array(rows, float)
    m, se = summary(v[:, 1], v[:, 0])
    return dict(races=len(v), auc=m, auc_lo=m - 1.96 * se, gold_pp=100 * v[:, 2].mean(), good_pp=100 * v[:, 3].mean())


def one(t, dim, question, nulls, racing):
    global QUESTIONS
    from scipy.stats import norm
    QUESTIONS = (question,)
    CALLS.clear()
    y, day, z0 = base_of(t)
    result = run(dim, t, nulls)
    new, ok = CALLS[CALL_NO[question]], np.isfinite(z0)
    net = losses(y[ok], new[ok]) - losses(y[ok], z0[ok])
    m, se = summary(net, day[ok])
    own = result['checks'][question]
    part = np.searchsorted(np.quantile(np.unique(day[ok]), [.25, .5, .75]), day[ok], side='right')
    out = dict(dimension=dim, question=question, rows=result['rows'], days=result['days'], date_from=result['date_from'], date_to=result['date_to'],
               nulls=nulls, base_loss=float(losses(y[ok], z0[ok]).mean()), own=own,
               net=dict(delta=m, se=se, lo=m - 1.96 * se, hi=m + 1.96 * se, p=float(norm.cdf(m / se))),
               parts=[float(net[part == k].mean()) for k in range(4)])
    if racing:
        out['race'] = race_stats(y[ok], z0[ok], new[ok], pd.factorize(t.unit)[0][ok], day[ok])
    return out


def main_confirm(job, folder, out):
    started, domain, results = time.time(), job['domain'], []

    def read(name):
        files = sorted(Path(folder).glob(f'{name}.*.csv*'))
        if not files:
            raise FileNotFoundError('搵唔到輸入表')
        return pd.concat([pd.read_csv(f) for f in files], ignore_index=True)

    raw = read(domain)
    ready = globals().get('prepare', lambda t: t)
    for base in ('main', *([job['alt']] if job.get('alt') else [])):
        t = raw
        if base == 'aumix':                                              # 澳洲第二個底 = 另一份表（ability 欄放混合分）
            t = read('aumix')
        elif base != 'main':
            t = raw.assign(z_rate_model=raw[base])
        t = ready(t.copy())
        for dim, question in job['clues']:
            r = one(t, dim, question, job['nulls'] if base == 'main' else 0, domain in ('au', 'hkjc'))
            results.append(dict(base=base, **r))
            print(base, dim, question, 'own', round(r['own']['delta'], 6), 'net', round(r['net']['delta'], 6), f'{time.time() - started:.0f}s', flush=True)
    Path(out).write_text(json.dumps(dict(domain=domain, job=job, results=results), ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__' and 'JOB_CONFIRM' in globals():
    main_confirm(JOB_CONFIRM, '/content', '/content/confirm.json')
