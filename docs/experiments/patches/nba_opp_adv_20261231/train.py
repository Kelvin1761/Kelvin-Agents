"""EXP-20261231-02（Colab T4）：新底（EXP-20261224-47 嗰 102 欄）同一批行、同一模型、同一參數同種子，加 O／D／B／A 組新欄。
模板：JOB、ARMS、TESTS、EXPECT、KNOWN 由 pack.py 填（開邊幾臂睇 power.json），模板本身唔准直接跑。
  j1…：逐季向前（測試季 = TESTS；t-2 或之前訓練、t-1 揀樹數同校準、再用 t-1 或之前重訓），寫 /content/pred.csv.gz、model.json
  final：≤2025 訓練、2026 揀樹數同校準再重訓（同 make_final.py），對 2026-27 dev 日出完整分佈，寫 /content/pred27.npz（本機先對盤口）
冇賠率、冇盤口。每張單自己重練一次 base，臂只同自己單嘅 base 比。KNOWN = 上載檔有冇今場真正選 K 欄（淨係 known 嗰張單有；final 一定冇）。
本機試（用 pack 出嘅腳本）：SMOKE=1 XDEV=cpu NBA_ROOT=<資料夾> python <pack>/j1.py
"""
import glob, json, os, time
import numpy as np, pandas as pd, xgboost as xgb
from scipy.optimize import minimize
from scipy.stats import nbinom

JOB = None
ARMS = None
TESTS = None
EXPECT = None                                                  # pack.py 填：(歷史行數, 欄數, 最早日, 最尾日, 2027 行數)
KNOWN = None
if None in (JOB, ARMS, TESTS, EXPECT, KNOWN):
    raise SystemExit('模板未填：用 pack.py 出嘅腳本')
if JOB == 'final' and (KNOWN or 'known' in ARMS):
    raise SystemExit('final 唔准有今場真正選')
if ('known' in ARMS) != KNOWN:
    raise SystemExit('known 臂同 K 欄唔對應')
T0, STATS = time.time(), ('PTS', 'REB', 'AST', 'FG3M')
SMOKE, DEV = bool(os.environ.get('SMOKE')), os.environ.get('XDEV', 'cuda')
ROOT = os.environ.get('NBA_ROOT', '/content')
RUN = TESTS[-1:] if SMOKE else TESTS
EDGES = np.array([0, 6, 10, 14, 18, 21, 24, 27, 30, 33, 36, 39, 100])            # 上場時間分格 (a, b]（同 EXP-47）
YMAX = {'PTS': 90, 'REB': 40, 'AST': 32, 'FG3M': 18}
PREF = dict(O=('z_rate_tm_', 'z_opp_tr_', 'z_opp_mx_'), D=('z_opp_dv_',), B=('z_minutes_sb_', 'z_rate_sb_'), A=('z_usage_adv', 'z_rate_adv_'),
            K=('z_minutes_sbk', 'z_rate_sbk_'))                   # K = 今場真正選（只做上限）
BASE = dict(tree_method='hist', device=DEV, eta=.04, max_depth=6, min_child_weight=60, subsample=.7, colsample_bytree=.5, reg_lambda=5., seed=47, max_bin=128)

t = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(f'{ROOT}/nba.*.csv*'))], ignore_index=True)
if not SMOKE:
    if EXPECT is None:
        raise SystemExit('EXPECT 未填：用 pack.py 出嘅腳本')
    if (len(t), t.shape[1], t.date.min(), t.date.max()) != EXPECT[:4]:
        raise ValueError(f'上載檔唔齊：{t.shape} {t.date.min()} {t.date.max()}')
if t.isna().any().any():
    raise ValueError('有缺值，或者某個檔欄名唔同')
if t.duplicated(['game_id', 'player_id']).any():
    raise ValueError('同一球員同一場出現兩次')
y = t.y.str.split('|', expand=True).astype(int)
y.columns = ['MIN', *STATS]
t['season'] = pd.to_datetime(t.date).pipe(lambda d: d.dt.year + (d.dt.month >= 9))
t.loc[(t.date >= '2020-07-01') & (t.date <= '2020-10-31'), 'season'] = 2020      # 疫情季尾場
F = [c for c in t if c.startswith('z_')]
G = {g: [c for c in F if c.startswith(p)] for g, p in PREF.items()}
assert [len(G[g]) for g in 'ODBAK'] == [32, 14, 18, 15, 6 if KNOWN else 0], {g: len(v) for g, v in G.items()}
NEW = {c for v in G.values() for c in v}
BASEC = [c for c in F if c not in NEW]
assert len(BASEC) == 102 and len(NEW) == 79 + 6 * KNOWN


def arm_cols(arm):
    four = set(G['O'] + G['D'] + G['B'] + G['A'])
    extra = {'base': set(), 'all': four, 'known': four | set(G['K'])}.get(arm)
    if extra is None:
        extra = set(G[arm]) if arm in 'ODBA' else four - set(G[arm[3:]])
    return [c for c in F if c in BASEC or c in extra]


XF = t[F].astype('float32')
XX = {arm: XF[arm_cols(arm)].copy() for arm in ARMS}
season = t.season.to_numpy()
print(JOB, len(t), '行', {a: x.shape[1] for a, x in XX.items()}, sorted(set(season)), flush=True)


def fit(params, X, tr, va, label, extra=None, margin=None, rounds=1500):
    """喺 va 揀樹數，再用 tr+va 重訓。回傳 (va 用模型, 重訓模型, 樹數)。同 EXP-47 一樣。"""
    if SMOKE:
        rounds = 40

    def mat(ix):
        x = X.iloc[ix] if extra is None else X.iloc[ix].assign(actual=extra[ix].astype('float32'))
        return xgb.DMatrix(x, label[ix], base_margin=None if margin is None else margin[ix])
    a = xgb.train({**BASE, **params}, mat(tr), rounds, evals=[(mat(va), 'v')], early_stopping_rounds=40, verbose_eval=False)
    n = a.best_iteration + 1
    a = a[:n]
    return a, xgb.train({**BASE, **params}, mat(np.r_[tr, va]), n), n


def nb_pmf(mu, k, top):
    g = np.arange(top + 1)
    p = nbinom.pmf(g[None], k[:, None], (k / (k + mu))[:, None])
    p[:, -1] += 1 - p.sum(1)
    return np.clip(p, 1e-12, 1)


def calibrate(yv, mu):
    """mu' = exp(a + b·log mu)、k = exp(c + d·log mu')：喺揀樹數嗰季用最大概似擬合。"""
    lm = np.log(np.clip(mu, .02, None))

    def nll(q):
        m = np.exp(q[0] + q[1] * lm)
        k = np.exp(np.clip(q[2] + q[3] * np.log(m), -3, 7))
        return -nbinom.logpmf(yv, k, k / (k + m)).mean() + 1e-4 * (q[3] ** 2)
    return minimize(nll, [0., 1., 1.5, .3], method='Nelder-Mead', options=dict(maxiter=1500, xatol=1e-4, fatol=1e-7)).x


def apply(q, mu):
    m = np.exp(q[0] + q[1] * np.log(np.clip(mu, .02, None)))
    return m, np.exp(np.clip(q[2] + q[3] * np.log(m), -3, 7))


def mixture(model, x, pm, mids, stat, q, start):
    """將每個上場時間格嘅計數分佈按機會加權；每格都套同一套完整校準。x、pm、start 係要預測嗰批行。"""
    out, mean = 0, 0
    for j, m in enumerate(mids):
        mu, k = apply(q, model.predict(xgb.DMatrix(x.assign(actual=np.float32(m)), base_margin=start + np.log(m))))
        out = out + pm[:, j:j + 1] * nb_pmf(mu, k, YMAX[stat])
        mean = mean + pm[:, j] * mu
    return out, mean


def one_arm(X, Xp, tr, va, rowsp, tp):
    """訓練一個臂，對 Xp（rowsp 嘅特徵）出四項分佈同平均。tp = 預測行嘅原表（攞 S 起點）。"""
    act = y.MIN.to_numpy().astype(float)
    cls = np.clip(np.searchsorted(EDGES, act, side='left') - 1, 0, len(EDGES) - 2)
    past = np.r_[tr, va]
    mids = np.array([act[past][cls[past] == j].mean() for j in range(len(EDGES) - 1)])
    _, b, nmin = fit(dict(objective='multi:softprob', num_class=len(EDGES) - 1, eta=.06), X, tr, va, cls, rounds=600)
    pm = b.predict(xgb.DMatrix(Xp))
    res, note = {'em': pm @ mids}, dict(rounds_minutes=nmin)
    for s in STATS:
        lab = y[s].to_numpy().astype(float)
        smu = np.clip(t[f'z_rate_s_{s.lower()}'].to_numpy(), .05, None)
        start = np.log(smu / t.z_minutes_s.to_numpy())                          # 起點 = 正式 S 每分鐘產量
        smp = np.clip(tp[f'z_rate_s_{s.lower()}'].to_numpy(), .05, None)
        stp = np.log(smp / tp.z_minutes_s.to_numpy())
        a, b, n1 = fit(dict(objective='count:poisson'), X, tr, va, lab, act, start + np.log(act))
        mu = a.predict(xgb.DMatrix(X.iloc[va].assign(actual=act[va].astype('float32')), base_margin=(start + np.log(act))[va]))
        q = calibrate(lab[va], mu)
        dist, mean = mixture(b, Xp, pm, mids, s, q, stp)
        a, b, n2 = fit(dict(objective='count:poisson'), X, tr, va, lab, None, np.log(smu))
        q3 = calibrate(lab[va], a.predict(xgb.DMatrix(X.iloc[va], base_margin=np.log(smu[va]))))
        md, kd = apply(q3, b.predict(xgb.DMatrix(Xp, base_margin=np.log(smp))))
        res[s] = ((dist + nb_pmf(md, kd, YMAX[s])) / 2, (mean + md) / 2)
        note[s] = dict(rounds=[n1, n2], cal_two=q.tolist(), cal_direct=q3.tolist(),
                       gain={k: float(v) for k, v in sorted(b.get_score(importance_type='gain').items(), key=lambda x: -x[1])[:30]})
    return res, note


info = {}
if JOB == 'final':
    t27 = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(f'{ROOT}/nba27.*.csv*'))], ignore_index=True)
    if not SMOKE and len(t27) != EXPECT[4]:
        raise ValueError(f'2027 檔唔齊：{len(t27)}')
    if sorted(c for c in t27 if c.startswith('z_')) != sorted(F) or t27[F].isna().any().any() or t27.date.max() > '2026-11-30':
        raise ValueError('2027 檔欄名、缺值或者日期唔啱')
    tr, va = np.flatnonzero(season <= 2025), np.flatnonzero(season == 2026)
    if SMOKE:
        tr = tr[-20000:]
    X27 = t27[F].astype('float32')
    keep = dict(date=t27.date.to_numpy(str), game_id=t27.game_id.to_numpy(), player_id=t27.player_id.to_numpy())
    for arm in ARMS:
        res, info[arm] = one_arm(XX[arm], X27[arm_cols(arm)], tr, va, None, t27)
        for s in STATS:
            keep[f'{arm}__{s}'] = res[s][0].astype('float32')
        keep[f'{arm}__em'] = res['em'].astype('float32')
        print('final', arm, f'{time.time() - T0:.0f}s', flush=True)
    np.savez_compressed(f'{ROOT}/pred27.npz', **keep)
else:
    rows = []
    for T in RUN:
        tr, va, te = np.flatnonzero(season <= T - 2), np.flatnonzero(season == T - 1), np.flatnonzero(season == T)
        if SMOKE:
            tr, te = tr[-20000:], te[:4000]
        tt = t.iloc[te].reset_index(drop=True)
        keep = tt[['game_id', 'date', 'player_id', 'z_minutes_s']].copy()
        keep['season'], keep['MIN'] = T, y.MIN.to_numpy()[te].astype(int)
        for k, c in (('k_start1', 'z_minutes_start1'), ('k_now', 'z_minutes_sbknown'), ('k_sbp', 'z_minutes_sb_p'), ('k_prebr', 'z_opp_mx_prebr')):
            if c in tt:                                                     # k_now 淨係 known 單有
                keep[k] = tt[c].to_numpy()
        keep['k_oppreb'] = (tt.z_opp_tr_orb + tt.z_opp_tr_drb).to_numpy()   # 對手籃板實力（進攻＋防守籃板率）
        R, info[T] = {}, {}
        for arm in ARMS:
            R[arm], info[T][arm] = one_arm(XX[arm], XX[arm].iloc[te], tr, va, te, tt)
            keep['em_' + arm] = R[arm]['em']
            print(T, arm, f'{time.time() - T0:.0f}s', flush=True)
        for s in STATS:
            lab = y[s].to_numpy().astype(float)
            z, zk = t[f'z_rate_s_{s.lower()}'].to_numpy(), t[f'z_rate_k_{s.lower()}'].to_numpy()
            q4 = calibrate(lab[va], z[va])
            ms, ks = apply(q4, z[te])
            line = np.stack([np.clip(np.floor(ms * f + .5), 1, YMAX[s]) for f in (.7, 1., 1.3)], 1).astype(int)   # 只由重新校準 S 定，各臂一樣
            D = {arm: R[arm][s][0] for arm in ARMS}
            D['S'] = nb_pmf(ms, ks, YMAX[s])
            cap = np.minimum(lab[te].astype(int), YMAX[s])
            g = keep.assign(stat=s, y=lab[te].astype(int), mu_S=ms, **{f'mu_{arm}': R[arm][s][1] for arm in ARMS})
            for name, p in D.items():
                tail = 1 - np.cumsum(p, 1)
                g[f'nll_{name}'] = -np.log(p[np.arange(len(te)), cap])
                for j in range(3):
                    g[f'p{j}_{name}'] = tail[np.arange(len(te)), line[:, j] - 1]
            for j in range(3):
                g[f'l{j}'] = line[:, j]
            rows.append(g)
            print(T, s, {k: round(float(g[f'nll_{k}'].mean()), 5) for k in D}, f'{time.time() - T0:.0f}s', flush=True)
    pd.concat(rows).to_csv(f'{ROOT}/pred.csv.gz', index=False, float_format='%.6g')
json.dump(dict(job=JOB, arms=list(ARMS), info=info, rows=len(t), columns={a: arm_cols(a) for a in ARMS}, seconds=time.time() - T0),
          open(f'{ROOT}/model.json', 'w'), indent=1, default=str)
