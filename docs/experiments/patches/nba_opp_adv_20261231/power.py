"""EXP-20261231-02 功效（本機，開 Colab 之前跑；只讀 EXP-20261224-47 已公開嘅樣本外預測同今次新欄，冇盤口、冇 Colab 結果）。

  python -I power.py --pred <EXP-47 pred.csv.gz> --adv <adv 資料夾> --first 2021 --out <power.json>

做法（跑之前寫死；唔准睇完再改）：
- 行：EXP-47 pred.csv.gz（game_id player_id date season stat y l0..l2 p0_avg..p2_avg …）入面 season ≥ FIRST 嘅全部行。
  每行用 game_id＋player_id 接 adv.{season}.csv；日期、季都要對得上，**一行接唔到或者有缺值就停**（代理要配齊 100% 行）。
- 逐季向前線性代理：測試季 t ∈ {FIRST+2 … 2026}，用 season < t 嘅行擬合，逐項（PTS／REB／AST／FG3M）各自一條邏輯迴歸，
  三條線疊埋：
    base：  y≥l_j ~ 1 + logit(p_j_avg)
    臂 g：  y≥l_j ~ 1 + logit(p_j_avg) + 嗰組新欄（訓練季 0.5%／99.5% 截尾再標準化；新欄係數 ridge λ = 1）
  Δll = 臂 − base 嘅大細 log-loss（三條線平均，機率截 [1e-4, 1−1e-4]，同 judge.py 一樣）。
- 組：O、D、B、A（build.py 嘅欄）同 all = O+D+B+A。K（今場真正選）唔計功效、唔判。
- SE：測試行按比賽日 cluster bootstrap 2,000 次（seed 20261231），ratio of sums。
- 主判家族（功效之前寫死，之後唔准縮細）= FAMILY 五臂，Holm，單邊 α = 0.05。功效 = 當真實改善 = 代理點估計、
  SE = 代理 SE，五臂獨立常態模擬 200,000 次（seed 20261231），嗰臂 Holm 後拒絕（而且改善方向）嘅比例。
- 功效 < 50% 嘅臂唔開單獨訓練；判官當佢 p = 1（家族大細照舊 5）。all < 50% 就連逐組拿走同已知正選都唔跑。
注意：代理係線性、建喺 EXP-47 機率之上，唔係同一個 XGBoost；功效只計 Holm 顯著，唔計「逐季、逐項」條件，所以係上限式估計。
"""
import argparse
import json
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))          # -I 唔會自動加腳本資料夾
import build  # noqa: E402

FAMILY = ('all', 'B', 'O', 'D', 'A')                             # = pack.FAMILY = judge.FAMILY（測試核）
GROUPS = dict(all=build.O_COLS + build.D_COLS + build.B_COLS + build.A_COLS, B=build.B_COLS, O=build.O_COLS, D=build.D_COLS, A=build.A_COLS)
LAST = 2026
STATS = ('PTS', 'REB', 'AST', 'FG3M')
C, RIDGE, ALPHA, DRAWS, SIMS, SEED, POWER_MIN = 1e-4, 1.0, .05, 2000, 200_000, 20261231, .5
PRED_COLS = ['game_id', 'player_id', 'date', 'season', 'stat', 'y', 'l0', 'l1', 'l2', 'p0_avg', 'p1_avg', 'p2_avg']


def logit(p):
    p = np.clip(p, C, 1 - C)
    return np.log(p / (1 - p))


def fit_logistic(X, y, pen, iters=50):
    """牛頓法；pen = 每個係數嘅 ridge 罰（0 = 唔罰）。"""
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        z = X @ w
        p = 1 / (1 + np.exp(-z))
        g = X.T @ (p - y) + pen * w
        H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(pen + 1e-9)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def lines_ll(p, hit):
    p = np.clip(p, C, 1 - C)
    return -np.where(hit, np.log(p), np.log(1 - p))


def join(pred, adv):
    """pred 每行接 adv；一行唔齊就停。"""
    m = pred.merge(adv, on=['game_id', 'player_id'], how='left', suffixes=('', '_adv'), validate='m:1')
    miss = int(m.date_adv.isna().sum())
    if miss:
        raise SystemExit(f'{miss}／{len(m)} 行 EXP-47 預測接唔到新欄：代理要配齊 100% 行，停')
    if (m.date_adv != m.date).any() or (m.season_adv != m.season).any():
        raise SystemExit('EXP-47 預測同新欄日期或者季對唔上：停')
    cols = GROUPS['all']
    if m[cols].isna().any().any() or not np.isfinite(m[cols].to_numpy(float)).all():
        raise SystemExit('新欄有缺值：停')
    return m


def season_delta(m, t):
    """回傳 {臂: 測試季 t 每行 Δll}（同 m[m.season == t] 對齊）同測試行。"""
    test = m[m.season == t]
    out = {a: np.zeros(len(test)) for a in FAMILY}
    for s in STATS:
        tr_i = np.flatnonzero(((m.season < t) & (m.stat == s)).to_numpy())
        te_m = (test.stat == s).to_numpy()
        tr, te = m.iloc[tr_i], test[te_m]
        if not len(te):
            continue
        if not len(tr):
            raise SystemExit(f'{t} 季 {s} 冇訓練行：停')
        off_tr = np.concatenate([logit(tr[f'p{j}_avg'].to_numpy(float)) for j in range(3)])
        off_te = np.concatenate([logit(te[f'p{j}_avg'].to_numpy(float)) for j in range(3)])
        y_tr = np.concatenate([(tr.y >= tr[f'l{j}']).to_numpy() for j in range(3)]).astype(float)
        y_te = np.concatenate([(te.y >= te[f'l{j}']).to_numpy() for j in range(3)])
        X0 = np.c_[np.ones(len(off_tr)), off_tr]
        w0 = fit_logistic(X0, y_tr, np.zeros(2))
        ll0 = lines_ll(1 / (1 + np.exp(-(np.c_[np.ones(len(off_te)), off_te] @ w0))), y_te)
        for a in FAMILY:
            A_tr, A_te = tr[GROUPS[a]].to_numpy(float), te[GROUPS[a]].to_numpy(float)
            lo, hi = np.percentile(A_tr, .5, 0), np.percentile(A_tr, 99.5, 0)
            A_tr, A_te = np.clip(A_tr, lo, hi), np.clip(A_te, lo, hi)
            mu, sd = A_tr.mean(0), A_tr.std(0)
            sd[sd == 0] = 1.
            A_tr, A_te = (A_tr - mu) / sd, (A_te - mu) / sd
            X1 = np.c_[np.ones(len(off_tr)), off_tr, np.tile(A_tr, (3, 1))]
            w1 = fit_logistic(X1, y_tr, np.r_[0., 0., np.full(A_tr.shape[1], RIDGE)])
            ll1 = lines_ll(1 / (1 + np.exp(-(np.c_[np.ones(len(off_te)), off_te, np.tile(A_te, (3, 1))] @ w1))), y_te)
            out[a][te_m] = (ll1 - ll0).reshape(3, -1).mean(0)
    return out, test


def boot(day, x, draws=DRAWS):
    s = pd.DataFrame(dict(v=np.asarray(x, float), d=np.asarray(day))).groupby('d').v.agg(['sum', 'count']).to_numpy()
    r = np.random.default_rng(SEED).integers(0, len(s), (draws, len(s)))
    b = s[r].sum(1)
    b = b[:, 0] / b[:, 1]
    return float(s[:, 0].sum() / s[:, 1].sum()), float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5)), float(b.std(ddof=1))


def holm_power(delta, se, sims=SIMS, alpha=ALPHA):
    """delta、se：family 順序。改善 = delta < 0。回傳每臂 Holm 後（單邊）拒絕而且 z > 0 嘅比例。"""
    mu = np.array([-d / s if s > 0 else 0. for d, s in zip(delta, se)])
    k = len(mu)
    crit = np.array([NormalDist().inv_cdf(1 - alpha / (k - r)) for r in range(k)])
    z = np.random.default_rng(SEED).standard_normal((sims, k)) + mu
    order = np.argsort(-z, 1)
    zs = np.take_along_axis(z, order, 1)
    ok = np.cumprod(zs > crit, 1).astype(bool)                   # stepdown：前面全部拒絕先到你
    rej = np.zeros_like(ok)
    np.put_along_axis(rej, order, ok, 1)
    return [float(v) for v in rej.mean(0)]


def run(pred, adv, first):
    tests = list(range(first + 2, LAST + 1))
    pred = pred[pred.season >= first]
    m = join(pred, adv)
    parts, days, seasons = {a: [] for a in FAMILY}, [], []
    for t in tests:
        d, test = season_delta(m, t)
        for a in FAMILY:
            parts[a].append(d[a])
        days.append(test.date.to_numpy())
        seasons.append(test.season.to_numpy())
    day, sea = np.concatenate(days), np.concatenate(seasons)
    res = {}
    for a in FAMILY:
        x = np.concatenate(parts[a])
        pt, lo, hi, se = boot(day, x)
        res[a] = dict(delta=pt, lo=lo, hi=hi, se=se, seasons={int(t): float(x[sea == t].mean()) for t in tests})
    pw = holm_power([res[a]['delta'] for a in FAMILY], [res[a]['se'] for a in FAMILY])
    for a, p in zip(FAMILY, pw):
        res[a]['power'] = p
    opened = [a for a in FAMILY if res[a]['power'] >= POWER_MIN]
    return dict(family=list(FAMILY), first=first, tests=tests, rows=int(len(day)), rows_all=int(len(m)), days=int(len(set(day))),
                arms=res, open=opened, power_min=POWER_MIN, ridge=RIDGE, draws=DRAWS, sims=SIMS, seed=SEED)


def load_adv(adv_dir, first):
    out = []
    for y in range(first, LAST + 1):
        f = Path(adv_dir) / f'adv.{y}.csv'
        if not f.exists():
            raise SystemExit(f'{f} 唔存在：停')
        a = pd.read_csv(f, usecols=['game_id', 'player_id', 'date'] + GROUPS['all'])
        out.append(a.assign(season=y))
    a = pd.concat(out, ignore_index=True)
    if a.duplicated(['game_id', 'player_id']).any():
        raise SystemExit('新欄同一球員同一場兩行：停')
    return a.rename(columns={'date': 'date_adv', 'season': 'season_adv'})


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--pred', required=True)
    ap.add_argument('--adv', required=True)
    ap.add_argument('--first', type=int, required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    if out.exists():
        raise SystemExit(f'{out} 已存在，唔覆寫')
    if not 2021 <= a.first <= LAST - 4:
        raise SystemExit('FIRST 要 2021–2022（測試季最少 3 季）')
    pred = pd.read_csv(a.pred, usecols=PRED_COLS)
    r = run(pred, load_adv(a.adv, a.first), a.first)
    out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'功效代理：{r["rows"]} 行測試（{r["tests"][0]}–{r["tests"][-1]}）、{r["days"]} 日；接表 {r["rows_all"]} 行全部配齊')
    for k in FAMILY:
        v = r['arms'][k]
        print(f'　{k:3s} Δll {v["delta"]:+.6f} [{v["lo"]:+.6f},{v["hi"]:+.6f}] SE {v["se"]:.6f} Holm 功效 {v["power"]:.0%}',
              '逐季', ' '.join(f'{t}:{x:+.6f}' for t, x in v['seasons'].items()), '→ 開' if k in r['open'] else '→ 唔開（判官當 p = 1）')
    print('開單獨訓練：', r['open'] or '冇（唔開 Colab）')


if __name__ == '__main__':
    main()
