"""EXP-20261231-01（第二版）：新底配方（EXP-20261224-47：兩段式＋直接式各半）逐臂重訓。讀 <NBA_ROOT>/nba.*.csv.gz，寫 <NBA_OUT>/pred.csv.gz 同 summary.json。
參數、種子、逐季向前切法（測試季 t：t-2 或之前訓練、t-1 揀樹數同校準、再用 t-1 或之前重訓）、三條線（重新校準 S × 0.7／1.0／1.3）
全部照 EXP-47 train.py；唯一分別係每個臂用唔同特徵欄。冇賠率。

份（Colab 冇得傳參數，所以由檔名決定；總指揮 cp 成唔同名）：
  train_p1.py    → base、L                  （主判：家族 = L 一個，同一張單、同一個 base 配對）
  train_p2.py    → base、L1、L2、UB          （消融同上限版；只報）
  train_final.py → base＋FINAL_ARMS 最終模型（用到 2025-26 季完；唔出測試分；寫 final_<臂>.pkl，格式同 EXP-48 make_final）
第一版四臂 V／W／N／S 功效代理 0%，唔開、唔上載。
本機試行：SMOKE=1 PART=p1 NBA_ROOT=<打包資料夾> NBA_OUT=<輸出> python train.py
"""
import glob, json, os, pickle, shutil, sys, time
import numpy as np, pandas as pd, xgboost as xgb
from scipy.optimize import minimize
from scipy.stats import nbinom

T0, STATS = time.time(), ('PTS', 'REB', 'AST', 'FG3M')
SMOKE = bool(os.environ.get('SMOKE'))
DEV = os.environ.get('XDEV') or ('cuda' if shutil.which('nvidia-smi') else 'cpu')
ROOT = os.environ.get('NBA_ROOT', '/content')
OUT = os.environ.get('NBA_OUT', ROOT)
PART = os.environ.get('PART') or os.path.splitext(os.path.basename(__file__))[0].rsplit('_', 1)[-1]
TESTS = [2026] if SMOKE else [2022, 2023, 2024, 2025, 2026]
EDGES = np.array([0, 6, 10, 14, 18, 21, 24, 27, 30, 33, 36, 39, 100])            # 上場時間分格 (a, b]
YMAX = {'PTS': 90, 'REB': 40, 'AST': 32, 'FG3M': 18}

# 打包之後、入隊之前由總指揮填（pack.py 印出）；冇填唔跑。欄數 = EXP-47 108 欄 + 43 個上載新欄（L 25、L2 5、UB 13）。
EXPECT_ROWS, EXPECT_FIRST, EXPECT_COLS, EXPECT_LAST = 241254, '2014-11-03', 151, '2026-06-13'
# 最終模型臂：p1 判決出咗之後先填；只有 L 過關先填 ['L']（家族得 L 一個；L1／L2／UB 只報，唔准做最終模型）。
FINAL_ARMS = ['L']

# 新欄（同 build.py L1_COLS／L_COLS／L2_COLS／UB_COLS 一字不差；test_absence.py 會對）
L1 = ['z_minutes_lvacn', 'z_minutes_lvac', 'z_minutes_lvacbig', 'z_minutes_lvacsml', 'z_minutes_lvacgrp']
L = L1 + ['z_usage_lvac_pts', 'z_usage_lvac_reb', 'z_usage_lvac_oreb', 'z_usage_lvac_dreb', 'z_usage_lvac_ast', 'z_usage_lvac_fg3a',
          'z_usage_lvac_load', 'z_usage_lvacgrp_pts', 'z_usage_lvacgrp_reb', 'z_usage_lvacgrp_oreb', 'z_usage_lvacgrp_dreb',
          'z_usage_lvacgrp_ast', 'z_usage_lvacgrp_fg3a', 'z_usage_lvacgrp_load', 'z_minutes_ldelta', 'z_minutes_ldeltagrp',
          'z_usage_ldelta_pts', 'z_usage_ldelta_reb', 'z_usage_ldelta_ast', 'z_usage_ldelta_load']
L2 = ['z_minutes_gvacn', 'z_minutes_gvac', 'z_minutes_gvacbig', 'z_minutes_gvacsml', 'z_minutes_gvacgrp']
UB = ['z_usage_vacub_pts', 'z_usage_vacub_reb', 'z_usage_vacub_oreb', 'z_usage_vacub_dreb', 'z_usage_vacub_ast', 'z_usage_vacub_fg3a',
      'z_usage_vacub_load', 'z_minutes_vacubn', 'z_minutes_vacub12', 'z_usage_vacubnew_pts', 'z_usage_vacubnew_reb', 'z_usage_vacubnew_ast',
      'z_usage_vacubnew_load']
NEW = L + L2 + UB                                                                 # L1 ⊂ L
PARTS = {'p1': ['base', 'L'], 'p2': ['base', 'L1', 'L2', 'UB'],
         'final': ['base', *[a for a in (FINAL_ARMS or []) if a == 'L']],          # 只有 L；UB 賽前計唔到
         'smoke': ['base', 'L', 'L1', 'L2', 'UB']}
if SMOKE and PART not in PARTS:
    PART = 'smoke'
if PART not in PARTS:
    raise SystemExit('檔名要係 train_p1.py／train_p2.py／train_final.py')
if PART == 'final' and not SMOKE and not FINAL_ARMS:
    raise SystemExit('FINAL_ARMS 未填（要等 p1 判決）')
ARMS = PARTS[PART]

t = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(f'{ROOT}/nba.*.csv*'))], ignore_index=True)
if not SMOKE and (EXPECT_ROWS is None or (len(t), t.shape[1], t.date.min(), t.date.max()) != (EXPECT_ROWS, EXPECT_COLS, EXPECT_FIRST, EXPECT_LAST)):
    raise ValueError(f'上載檔唔齊或者 EXPECT 未填：{t.shape} {t.date.min()} {t.date.max()}')
if t.isna().any().any():
    raise ValueError('有缺值，或者某個檔欄名唔同')
if t.duplicated(['game_id', 'player_id']).any():
    raise ValueError('同一球員同一場出現兩次')
y = t.y.str.split('|', expand=True).astype(int)
y.columns = ['MIN', *STATS]
t['season'] = pd.to_datetime(t.date).pipe(lambda d: d.dt.year + (d.dt.month >= 9))
t.loc[(t.date >= '2020-07-01') & (t.date <= '2020-10-31'), 'season'] = 2020      # 疫情季尾場
F = [c for c in t if c.startswith('z_')]
BASE_COLS = [c for c in F if c not in NEW]
if len(BASE_COLS) != 102 or not set(NEW) <= set(F):
    raise ValueError(f'欄唔啱：舊欄 {len(BASE_COLS)}（要 102）、缺新欄 {sorted(set(NEW) - set(F))}')
COLS = dict(base=BASE_COLS, L=BASE_COLS + L, L1=BASE_COLS + L1, L2=BASE_COLS + L2, UB=BASE_COLS + UB)
season = t.season.to_numpy()
X = None                                                                          # 而家行緊嗰個臂嘅特徵表
print(len(t), '行', len(F), '欄', sorted(set(season)), 'part', PART, ARMS, 'device', DEV, flush=True)
BASE = dict(tree_method='hist', device=DEV, eta=.04, max_depth=6, min_child_weight=60, subsample=.7, colsample_bytree=.5, reg_lambda=5., seed=47, max_bin=128)


def fit(params, tr, va, label, extra=None, margin=None, rounds=1500):
    """喺 va 揀樹數，再用 tr+va 重訓。回傳 (va 用模型, 重訓模型, 樹數)。"""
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
    """mu' = exp(a + b·log mu)、k = exp(c + d·log mu')：喺 t-1 季用最大概似擬合。"""
    lm = np.log(np.clip(mu, .02, None))

    def nll(q):
        m = np.exp(q[0] + q[1] * lm)
        k = np.exp(np.clip(q[2] + q[3] * np.log(m), -3, 7))
        return -nbinom.logpmf(yv, k, k / (k + m)).mean() + 1e-4 * (q[3] ** 2)
    return minimize(nll, [0., 1., 1.5, .3], method='Nelder-Mead', options=dict(maxiter=1500, xatol=1e-4, fatol=1e-7)).x


def apply(q, mu):
    m = np.exp(q[0] + q[1] * np.log(np.clip(mu, .02, None)))
    return m, np.exp(np.clip(q[2] + q[3] * np.log(m), -3, 7))


def mixture(model, ix, pm, mids, stat, q, start):
    """將每個上場時間格嘅計數分佈按機會加權；每格都套同一套完整校準。"""
    out = 0
    x = X.iloc[ix]
    for j, m in enumerate(mids):
        mu, k = apply(q, model.predict(xgb.DMatrix(x.assign(actual=np.float32(m)), base_margin=start[ix] + np.log(m))))
        out = out + pm[:, j:j + 1] * nb_pmf(mu, k, YMAX[stat])
    return out


act = y.MIN.to_numpy().astype(float)
cls = np.clip(np.searchsorted(EDGES, act, side='left') - 1, 0, len(EDGES) - 2)
info = {}

if PART == 'final':
    # 同 EXP-48 make_final.py 一樣：T = 2027，t-2（≤2025）訓練、2026 揀樹數同校準、再用 ≤2026 重訓
    T = 2027
    tr, va = np.flatnonzero(season <= T - 2), np.flatnonzero(season == T - 1)
    if SMOKE:
        tr = tr[-20000:]
    past = np.r_[tr, va]
    mids = [float(act[past][cls[past] == j].mean()) for j in range(len(EDGES) - 1)]
    for arm in ARMS:
        X = t[COLS[arm]].astype('float32')
        out = {'columns': COLS[arm], 'edges': EDGES.tolist(), 'ymax': YMAX, 'mids': mids, 'exp': 'EXP-20261231-01', 'arm': arm}
        _, b, n = fit(dict(objective='multi:softprob', num_class=len(EDGES) - 1, eta=.06), tr, va, cls, rounds=600)
        out['minutes'] = bytes(b.save_raw('ubj'))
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
            print(arm, s, n1, n2, f'{time.time() - T0:.0f}s', flush=True)
        with open(f'{OUT}/final_{arm}.pkl', 'wb') as fh:
            pickle.dump(out, fh)
        info[arm] = dict(rounds_minutes=n, columns=len(COLS[arm]))
    json.dump(dict(part=PART, arms=ARMS, device=DEV, xgboost=xgb.__version__, rows=len(t), info=info, seconds=time.time() - T0),
              open(f'{OUT}/summary.json', 'w'), indent=1)
    sys.exit(0)

rows = []
flags = pd.DataFrame(dict(vac=(t.z_minutes_lvac >= 12).astype(int), big=(t.z_usage_lvac_load >= .15).astype(int),
                          ret=(t.z_minutes_ldelta <= -12).astype(int),
                          ubnew=(t.z_usage_vacubnew_load > 0).astype(int)))      # 子集旗：只由新欄定，所有臂一樣
for T in TESTS:
    tr, va, te = np.flatnonzero(season <= T - 2), np.flatnonzero(season == T - 1), np.flatnonzero(season == T)
    if SMOKE:
        tr, te = tr[-20000:], te[:4000]
    past = np.r_[tr, va]
    mids = np.array([act[past][cls[past] == j].mean() for j in range(len(EDGES) - 1)])
    keep = t.iloc[te][['game_id', 'date', 'player_id']].reset_index(drop=True)
    keep['season'], keep['MIN'] = T, act[te].astype(int)
    keep = pd.concat([keep, flags.iloc[te].reset_index(drop=True)], axis=1)
    G, line, note = {}, {}, dict(minutes_mae_S=float(np.abs(t.z_minutes_s.to_numpy()[te] - act[te]).mean()))
    for s in STATS:                                                               # 三條線只由重新校準 S 定，所有臂一樣
        lab = y[s].to_numpy().astype(float)
        q4 = calibrate(lab[va], t[f'z_rate_s_{s.lower()}'].to_numpy()[va])
        ms, _ = apply(q4, t[f'z_rate_s_{s.lower()}'].to_numpy()[te])
        line[s] = np.stack([np.clip(np.floor(ms * f + .5), 1, YMAX[s]) for f in (.7, 1., 1.3)], 1).astype(int)
        G[s] = keep.assign(stat=s, y=lab[te].astype(int), l0=line[s][:, 0], l1=line[s][:, 1], l2=line[s][:, 2])
    for arm in ARMS:
        X = t[COLS[arm]].astype('float32')
        _, b, nmin = fit(dict(objective='multi:softprob', num_class=len(EDGES) - 1, eta=.06), tr, va, cls, rounds=600)
        pt = b.predict(xgb.DMatrix(X.iloc[te]))
        note[arm] = dict(rounds_minutes=nmin, minutes_mae=float(np.abs(pt @ mids - act[te]).mean()))
        for s in STATS:
            lab = y[s].to_numpy().astype(float)
            smu = np.clip(t[f'z_rate_s_{s.lower()}'].to_numpy(), .05, None)
            start = np.log(smu / t.z_minutes_s.to_numpy())                         # 起點 = 正式 S 嘅每分鐘產量，樹只學修正
            a, b, n1 = fit(dict(objective='count:poisson'), tr, va, lab, act, start + np.log(act))
            q = calibrate(lab[va], a.predict(xgb.DMatrix(X.iloc[va].assign(actual=act[va].astype('float32')), base_margin=(start + np.log(act))[va])))
            two = mixture(b, te, pt, mids, s, q, start)
            a, b, n2 = fit(dict(objective='count:poisson'), tr, va, lab, None, np.log(smu))
            q3 = calibrate(lab[va], a.predict(xgb.DMatrix(X.iloc[va], base_margin=np.log(smu[va]))))
            md, kd = apply(q3, b.predict(xgb.DMatrix(X.iloc[te], base_margin=np.log(smu[te]))))
            p = (two + nb_pmf(md, kd, YMAX[s])) / 2                                # 新底配方：兩者各半
            tail = 1 - np.cumsum(p, 1)
            cap = np.minimum(lab[te].astype(int), YMAX[s])
            g = G[s]
            for j in range(3):
                g[f'p{j}_{arm}'] = tail[np.arange(len(te)), line[s][:, j] - 1]
            g[f'mu_{arm}'] = p @ np.arange(YMAX[s] + 1)
            g[f'nll_{arm}'] = -np.log(p[np.arange(len(te)), cap])
            g[f'em_{arm}'] = pt @ mids
            note[arm][s] = dict(rounds=[n1, n2], cal_two=q.tolist(), cal_direct=q3.tolist(),
                                gain={k: float(v) for k, v in sorted(b.get_score(importance_type='gain').items(), key=lambda x: -x[1])[:25]})
            print(T, arm, s, round(float(g[f'nll_{arm}'].mean()), 5), f'{time.time() - T0:.0f}s', flush=True)
    info[T] = note
    rows += [G[s] for s in STATS]
pred = pd.concat(rows, ignore_index=True)
pred.to_csv(f'{OUT}/pred.csv.gz', index=False, float_format='%.6g')
json.dump(dict(part=PART, arms=ARMS, device=DEV, xgboost=xgb.__version__, rows=len(t), columns={a: len(COLS[a]) for a in ARMS},
               test_rows={int(k): int(v) for k, v in pred[pred.stat == 'PTS'].groupby('season').size().items()},
               first=t.date.min(), last=t.date.max(), info=info, seconds=time.time() - T0),
          open(f'{OUT}/summary.json', 'w'), indent=1)
