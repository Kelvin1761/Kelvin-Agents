"""NBA 逐球深入（K207，未登記）。base＝底；shotq／rot／mate＝底加一組。讀 /content/nba.*.csv.gz，寫 /content/pred.<組>.csv.gz 同 /content/model.<組>.json。
由 EXP-20261226-03 嘅 train_c.py 改成，淨係換咗特徵分組。上載檔放唔落全部三組，分兩單（pack_d.py：shotq＋mate、rot）；
呢度睇欄名認返今單有邊幾組，每組要齊欄。兩單各自練底（GPU 可能有尾差），judge5.py 只對確定性鍵，每組同自己嗰單嘅底比。
逐季向前：測試季 t 用 t-2 或之前訓練、t-1 揀樹數同校準，再用 t-1 或之前重訓。冇賠率。"""
import glob, json, os, time
import numpy as np, pandas as pd, xgboost as xgb
from scipy.optimize import minimize
from scipy.stats import nbinom

T0, STATS = time.time(), ('PTS', 'REB', 'AST', 'FG3M')
BASE_SET = 'full'                    # EXP-20261226-03：底保留全部 23 個逐球特徵
SMOKE, DEV = bool(os.environ.get('SMOKE')), os.environ.get('XDEV', 'cuda')
ROOT = os.environ.get('NBA_ROOT', '/content')
TESTS = [2026] if SMOKE else [2022, 2023, 2024, 2025, 2026]
EDGES = np.array([0, 6, 10, 14, 18, 21, 24, 27, 30, 33, 36, 39, 100])            # 上場時間分格 (a, b]
YMAX = {'PTS': 90, 'REB': 40, 'AST': 32, 'FG3M': 18}

t = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(f'{ROOT}/nba.*.csv*'))], ignore_index=True)
SIZE, CODE = dict(shotq=6, rot=9, mate=4), dict(shotq='_sq_', rot='_ro_', mate='_mt_')
ARMS = [a for a in SIZE if any(CODE[a] in c for c in t)]
TAG = '_'.join(ARMS)
if not SMOKE and (len(t), t.shape[1], t.date.min(), t.date.max()) != (281354, 130 + sum(SIZE[a] for a in ARMS), '2012-11-05', '2026-06-13'):  # 打包清單
    raise ValueError(f'上載檔唔齊：{t.shape}')
if t.isna().any().any():
    raise ValueError('有缺值，或者某個檔欄名唔同')
if t.duplicated(['game_id', 'player_id']).any():
    raise ValueError('同一球員同一場出現兩次')
y = t.y.str.split('|', expand=True).astype(int)
y.columns = ['MIN', *STATS]
t['season'] = pd.to_datetime(t.date).pipe(lambda d: d.dt.year + (d.dt.month >= 9))
t.loc[(t.date >= '2020-07-01') & (t.date <= '2020-10-31'), 'season'] = 2020      # 疫情季尾場
F = [c for c in t if c.startswith('z_')]
G = {'shot': ['z_rate_pb_' + k for k in ('rim', 'mid', 'three', 'asd', 'trans', 'putb')],                         # 出手點樣嚟
     'chance': ['z_rate_pb_' + k for k in ('ast', 'tmpct', 'drc', 'orc', 'dchm')] + ['z_usage_pb_load'],           # 助攻／籃板機會、球權
     'rotation': [c for c in F if c.startswith('z_minutes_pb_')], 'opp': [c for c in F if c.startswith('z_opp_pb_')]}
assert sorted(sum(G.values(), [])) == sorted(c for c in F if '_pb_' in c) and [len(v) for v in G.values()] == [6, 6, 6, 5]
D3 = {a: [c for c in F if CODE[a] in c] for a in ARMS}                                                       # 今單有嘅組
assert ARMS and all(len(D3[a]) == SIZE[a] for a in ARMS), {a: len(v) for a, v in D3.items()}
DROP = {'full': [], 'keep': G['chance'] + G['opp'], 'old': sum(G.values(), [])}[BASE_SET] + sum(D3.values(), [])
XX = {k: t[[c for c in F if c not in DROP or c in add]].astype('float32').copy() for k, add in {'base': [], **D3}.items()}
X, season = None, t.season.to_numpy()                                              # X = 而家行緊嗰邊嘅特徵表
assert [x.shape[1] - 102 - {'full': 23, 'keep': 12, 'old': 0}[BASE_SET] for x in XX.values()] == [0, *(SIZE[a] for a in ARMS)]
print(len(t), '行', len(F), '欄', sorted(set(season)), flush=True)
BASE = dict(tree_method='hist', device=DEV, eta=.04, max_depth=6, min_child_weight=60, subsample=.7, colsample_bytree=.5, reg_lambda=5., seed=47, max_bin=128)


def fit(params, tr, va, label, extra=None, margin=None, rounds=1500):
    """喺 va 揀樹數，再用 tr+va 重訓。回傳 (va 用模型, 重訓模型)。"""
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


def calibrate(yv, mu, single=True):
    """mu' = exp(a + b·log mu)、k = exp(c + d·log mu')：喺 t-1 季用最大概似擬合。"""
    lm = np.log(np.clip(mu, .02, None))

    def nll(q):
        m = np.exp(q[0] + q[1] * lm)
        k = np.exp(np.clip(q[2] + q[3] * np.log(m), -3, 7))
        return -nbinom.logpmf(yv, k, k / (k + m)).mean() + 1e-4 * (q[3] ** 2)
    result = minimize(nll, [0., 1., 1.5, .3], method='Nelder-Mead', options=dict(maxiter=1500, xatol=1e-4, fatol=1e-7))
    if not result.success or not np.isfinite(result.x).all() or not np.isfinite(result.fun):
        raise ValueError(f'校準失敗: {result.message}')
    return result.x


def apply(q, mu):
    m = np.exp(q[0] + q[1] * np.log(np.clip(mu, .02, None)))
    return m, np.exp(np.clip(q[2] + q[3] * np.log(m), -3, 7))


def mixture(model, ix, pm, mids, stat, q, start):
    """將每個上場時間格嘅計數分佈按機會加權；每格都套同一套完整校準。"""
    out, mean = 0, 0
    x = X.iloc[ix]
    for j, m in enumerate(mids):
        mu, k = apply(q, model.predict(xgb.DMatrix(x.assign(actual=np.float32(m)), base_margin=start[ix] + np.log(m))))
        out = out + pm[:, j:j + 1] * nb_pmf(mu, k, YMAX[stat])
        mean = mean + pm[:, j] * mu
    return out, mean


rows, info = [], {}
for T in TESTS:
    tr, va, te = np.flatnonzero(season <= T - 2), np.flatnonzero(season == T - 1), np.flatnonzero(season == T)
    if SMOKE:
        tr, te = tr[-20000:], te[:4000]
    act = y.MIN.to_numpy().astype(float)
    cls = np.clip(np.searchsorted(EDGES, act, side='left') - 1, 0, len(EDGES) - 2)
    past = np.r_[tr, va]
    mids = np.array([act[past][cls[past] == j].mean() for j in range(len(EDGES) - 1)])
    note, PT = dict(minutes_mae_S=float(np.abs(t.z_minutes_s.to_numpy()[te] - act[te]).mean())), {}
    for arm in XX:
        X = XX[arm]
        a, b, nmin = fit(dict(objective='multi:softprob', num_class=len(EDGES) - 1, eta=.06), tr, va, cls, rounds=600)
        PT[arm] = b.predict(xgb.DMatrix(X.iloc[te]))
        note[f'rounds_minutes_{arm}'], note[f'minutes_mae_{arm}'] = nmin, float(np.abs(PT[arm] @ mids - act[te]).mean())
    keep = t.iloc[te][['game_id', 'date', 'player_id', 'z_minutes_s']].reset_index(drop=True)
    keep['season'], keep['MIN'], keep['em'] = T, act[te].astype(int), PT['base'] @ mids
    for arm in list(XX)[1:]:
        keep['em_' + arm] = PT[arm] @ mids
    for s in STATS:
        lab = y[s].to_numpy().astype(float)
        smu = np.clip(t[f'z_rate_s_{s.lower()}'].to_numpy(), .05, None)
        start = np.log(smu / t.z_minutes_s.to_numpy())                         # 起點 = 正式 S 嘅每分鐘產量，樹只學修正
        D, note[s] = {}, {}
        for arm in XX:
            X = XX[arm]
            # 兩段式：先每分鐘產量（知道實際上場時間去學），再按上場時間分佈加權
            a, b, n1 = fit(dict(objective='count:poisson'), tr, va, lab, act, start + np.log(act))
            mu = a.predict(xgb.DMatrix(X.iloc[va].assign(actual=act[va].astype('float32')), base_margin=(start + np.log(act))[va]))
            q = calibrate(lab[va], mu)
            dist, mean = mixture(b, te, PT[arm], mids, s, q, start)
            # 直接式：唔拆上場時間
            a, b, n2 = fit(dict(objective='count:poisson'), tr, va, lab, None, np.log(smu))
            q3 = calibrate(lab[va], a.predict(xgb.DMatrix(X.iloc[va], base_margin=np.log(smu[va]))))
            md, kd = apply(q3, b.predict(xgb.DMatrix(X.iloc[te], base_margin=np.log(smu[te]))))
            D[arm] = (dist + nb_pmf(md, kd, YMAX[s])) / 2
            note[s][arm] = dict(rounds=[n1, n2], cal_two=q.tolist(), cal_direct=q3.tolist(),
                                gain={k: float(v) for k, v in sorted(b.get_score(importance_type='gain').items(), key=lambda x: -x[1])[:25]})
        # 基準：正式 S 公式，用同一季重新校準；另留原裝 S
        z, zk = t[f'z_rate_s_{s.lower()}'].to_numpy(), t[f'z_rate_k_{s.lower()}'].to_numpy()
        q4 = calibrate(lab[va], z[va])
        ms, ks = apply(q4, z[te])
        line = np.stack([np.clip(np.floor(ms * f + .5), 1, YMAX[s]) for f in (.7, 1., 1.3)], 1).astype(int)   # 只由校準後基準定，兩邊一樣
        D['s'] = nb_pmf(ms, ks, YMAX[s])
        cap = np.minimum(lab[te].astype(int), YMAX[s])
        g = keep.assign(stat=s, y=lab[te].astype(int), mu_base=ms)
        for name, p in D.items():
            tail = 1 - np.cumsum(p, 1)
            g[f'nll_{name}'] = -np.log(p[np.arange(len(te)), cap])
            for j in range(3):
                g[f'p{j}_{name}'] = tail[np.arange(len(te)), line[:, j] - 1]
        for j in range(3):
            g[f'l{j}'] = line[:, j]
        rows.append(g)
        print(T, s, {k: round(float(g[f'nll_{k}'].mean()), 4) for k in D}, f'{time.time() - T0:.0f}s', flush=True)
    info[T] = note
pd.concat(rows).to_csv(f'{ROOT}/pred.{TAG}.csv.gz', index=False, float_format='%.5g')
json.dump(dict(info=info, base_set=BASE_SET, arms=ARMS, rows=len(t), columns=F, seconds=time.time() - T0), open(f'{ROOT}/model.{TAG}.json', 'w'), indent=1)
