"""EXP-待定 網球 A 過分自信（logit 縮放）。Python 3.9，只用 numpy。

    python3 ovconf.py power --rows <export.py 輸出 CSV>   # 只印 SE 同功效；唔用真賽果
    python3 ovconf.py judge --rows <export.py 輸出 CSV>   # 先印結果同判決

候選（同現行 A 比）：
  c1  z' = k·z                               （整體縮放；唯一候選，家族數 1）
  c3  z' = (k0 + k1·|σ(z) − p_mkt|)·z          （用市場價，只做診斷，唔判、唔當純模型）
  （原 c2「隨賽前場數縮放」已剔走：賽前場數做唔到簡單可靠嘅雙方身份同時點核對，見草稿 §3。）
冇截距：A 係原始方向（match_id 指紋）嘅反對稱 logit，截距冇意義。
參數按曆月向前擬合：計某月嘅訓練段 = 開始日 ≤ 該月 1 號 − 14 日嘅行；訓練行數唔夠就嗰月只做暖身。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import date

import numpy as np

WINDOW = (date(2022, 1, 1), date(2023, 12, 31))
COLUMNS = ("match_id", "date", "y", "a", "p_mkt", "book_day")
ARMS = ("c1",)
GAP_DAYS = 14
MIN_TRAIN = 1000          # c1：全部 A 場
MIN_TRAIN_MKT = 300       # c3：只有市場配對場
BAND = 0.10               # 分歧 ≥10pp（同 EXP-20270101-03 一樣，左邊包含）
SAME_A_BIN = 0.05         # 相同 A 勝率分組：A 偏好邊機率每 5pp 一格
Z95 = 1.959963984540054
ALPHA = 0.05
SEED = 20270102
REPS = 200
GATE_SCENARIO, GATE_ARM, GATE_POWER = "k090", "c1", 0.80
# EXP-20270101-03 dev.json（primary）；用嚟證明輸入表同嗰次係同一批場。
EXP03 = dict(n=2668, n_band=622, a_side=0.566309223150148, m_side=0.41311836708110955,
             hit=0.3971061093247588, ll_a=0.6167852309577386, ll_m=0.5962117636958918)
TOL = 1e-9
# 輸入表行數一定要等於獨立 dev 檔（總指揮抽嘅 walk_dev_2023.csv）全部行數；唔等（例如殘檔）即停。
EXPECTED_ROWS = 8979


# ---------- 讀入同核對 ----------
def _day(text, field, mid):
    try:
        d = date.fromisoformat(text)
    except ValueError:
        raise SystemExit(f"{mid}：{field} 唔係 ISO 日期 {text!r}")
    if not WINDOW[0] <= d <= WINDOW[1]:
        raise SystemExit(f"{mid}：{field} {d} 喺資料窗 {WINDOW[0]}–{WINDOW[1]} 以外，即停")
    return d


def load(path, expected_rows=None):
    """expected_rows 預設用 EXPECTED_ROWS（呼叫時先讀）；合成測試先傳其他數。"""
    want = EXPECTED_ROWS if expected_rows is None else expected_rows
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None or sorted(reader.fieldnames) != sorted(COLUMNS):
            raise SystemExit(f"欄位要啱啱係 {COLUMNS}，而家係 {reader.fieldnames}")
        seen, out = set(), {k: [] for k in ("mid", "day", "y", "a", "p")}
        for i, r in enumerate(reader, 2):
            if any(r[k] is None for k in COLUMNS):
                raise SystemExit(f"第 {i} 行欄數唔夠")
            try:
                mid = int(r["match_id"])
            except ValueError:
                raise SystemExit(f"第 {i} 行 match_id 缺或者唔係整數")
            if mid in seen:
                raise SystemExit(f"重複 match_id {mid}，即停")
            seen.add(mid)
            day = _day(r["date"], "date", mid)
            try:
                y, a = float(r["y"]), float(r["a"])
            except ValueError:
                raise SystemExit(f"{mid}：y／a 缺值或者唔係數字")
            if y not in (0.0, 1.0) or not math.isfinite(a):
                raise SystemExit(f"{mid}：y 要 0/1、a 要有限")
            if r["p_mkt"] == "":
                if r["book_day"] != "":
                    raise SystemExit(f"{mid}：冇市場價但有 book_day")
                p = math.nan
            else:
                try:
                    p = float(r["p_mkt"])
                except ValueError:
                    raise SystemExit(f"{mid}：p_mkt 唔係數字")
                if not 0 < p < 1:
                    raise SystemExit(f"{mid}：p_mkt 唔喺 (0,1)")
                _day(r["book_day"], "book_day", mid)
            for k, v in (("mid", mid), ("day", day.isoformat()), ("y", y), ("a", a), ("p", p)):
                out[k].append(v)
    if not seen:
        raise SystemExit("輸入冇行")
    if len(seen) != want:
        raise SystemExit(f"輸入 {len(seen)} 行，唔等於獨立 dev 檔 {want} 行（可能係殘檔），即停")
    d = {k: np.array(v) for k, v in out.items()}
    d["day"] = d["day"].astype("datetime64[D]")
    d["y"], d["a"], d["p"] = (d[k].astype(float) for k in ("y", "a", "p"))
    d["mkt"] = np.isfinite(d["p"])
    return d


# ---------- 數學 ----------
def expit(x):
    # 同 scipy.special.expit 一樣寫法，等 ≥10pp 邊界同 EXP-20270101-03 逐位一致
    return 1.0 / (1.0 + np.exp(-np.asarray(x, float)))


def loss(z, y):
    return np.logaddexp(0.0, (1.0 - 2.0 * y) * z)


def fit(X, y, iters=100):
    """冇截距 logistic MLE（Newton），由 w=(1,0,…) 起。"""
    w = np.zeros(X.shape[1])
    w[0] = 1.0
    for _ in range(iters):
        s = expit(X @ w)
        g = X.T @ (s - y) / len(y)
        H = (X * (s * (1.0 - s))[:, None]).T @ X / len(y)
        try:
            step = np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            raise SystemExit("擬合 Hessian 奇異")
        w = w - step
        if not np.all(np.isfinite(w)):
            raise SystemExit("擬合發散")
        if np.max(np.abs(step)) < 1e-10:
            return w
    raise SystemExit("擬合唔收斂")


def design(arm, d, idx=None):
    z, p = d["a"], d["p"]
    if idx is not None:
        z, p = z[idx], p[idx]
    if arm == "c1":
        return z[:, None]
    if arm == "c3":
        if not np.all(np.isfinite(p)):
            raise SystemExit("c3 只可以用有市場價嘅行")
        return np.column_stack([z, z * np.abs(expit(z) - p)])
    raise ValueError(arm)


def folds(day, min_train):
    """只睇日期同行數（唔睇賽果）。回傳 [(月, 訓練 mask, 計分 mask)]。"""
    month = day.astype("datetime64[M]")
    out = []
    for m in np.unique(month):
        cutoff = m.astype("datetime64[D]") - np.timedelta64(GAP_DAYS, "D")
        train = day <= cutoff
        if train.sum() >= min_train:
            out.append((str(m), train, month == m))
    return out


def walk(X, y, fs):
    zh = np.full(len(y), np.nan)
    coefs = {}
    for label, train, test in fs:
        w = fit(X[train], y[train])
        zh[test] = X[test] @ w
        coefs[label] = [float(v) for v in w]
    return zh, coefs


def cluster(day, v):
    v = np.asarray(v, float)
    mean = float(np.mean(v))
    _, inv = np.unique(day, return_inverse=True)
    tot = np.bincount(inv, v - mean)
    k = len(tot)
    se = math.sqrt(k / (k - 1) * float(np.sum(tot ** 2))) / len(v) if k > 1 else math.nan
    return dict(n=int(len(v)), days=int(k), mean=mean, se=se, lo=mean - Z95 * se, hi=mean + Z95 * se)


def _phi(x):
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def one_sided(st):
    """改善（Δ<0）嘅單邊 p = Φ(mean/se)。"""
    if not st["se"] > 0:
        return 0.5 if st["mean"] == 0 else (0.0 if st["mean"] < 0 else 1.0)
    return _phi(st["mean"] / st["se"])


def holm(ps):
    order = sorted(ps, key=lambda k: ps[k])
    m, running, out = len(order), 0.0, {}
    for i, k in enumerate(order):
        running = max(running, min(1.0, (m - i) * ps[k]))
        out[k] = running
    return out


def verdict(st, adj):
    if st["hi"] < 0 and adj < ALPHA:
        return "PASS（值得另開 holdout 驗證）"
    if st["lo"] > 0:
        return "REJECT（明顯變差）"
    return "分唔到"


def sides(d):
    """偏好邊 = A 相對市場估高嗰邊（只市場行有意義）。"""
    a = expit(d["a"])
    pref = np.sign(a - d["p"])
    bets = pref > 0
    band = d["mkt"] & (pref != 0) & (np.round(np.abs(a - d["p"]), 14) >= BAND)
    return bets, band


def side(q, bets):
    return np.where(bets, q, 1.0 - q)


def same_a_compare(day, q, hit, band, other, width=SAME_A_BIN):
    """相同 A 勝率分組：分歧組 − 其他場嘅實中率。
    格 = A 偏好邊機率每 width 一格；逐格 (分歧組實中 − 其他場實中)，按分歧組每格場數加權。
    格內冇其他場嘅分歧組行剔走並報數。SE：線性化影響值按開始日聚類（同 cluster() 一樣）。"""
    bins = np.floor(np.round(q / width, 9)).astype(int)
    used = [k for k in np.unique(bins[band]) if (other & (bins == k)).any()]
    nb = int(sum((band & (bins == k)).sum() for k in used))
    if nb == 0:
        return None
    est = a_gap = 0.0
    contrib = np.zeros(len(q))
    rows = np.zeros(len(q), bool)
    for k in used:
        b, o = band & (bins == k), other & (bins == k)
        w = b.sum() / nb
        hb, ho = hit[b].mean(), hit[o].mean()
        est += w * (hb - ho)
        a_gap += w * (q[b].mean() - q[o].mean())
        contrib[b] = (hit[b] - hb) / nb
        contrib[o] = -w * (hit[o] - ho) / o.sum()
        rows |= b | o
    _, inv = np.unique(day[rows], return_inverse=True)
    tot = np.bincount(inv, contrib[rows])
    k = len(tot)
    se = math.sqrt(k / (k - 1) * float(np.sum(tot ** 2))) if k > 1 else math.nan
    return dict(n=nb, n_other=int((rows & ~band).sum()), dropped_band=int(band.sum()) - nb, days=int(k),
                mean=float(est), se=se, lo=est - Z95 * se, hi=est + Z95 * se, a_gap_within_bins=float(a_gap))


# ---------- 核對 EXP-20270101-03 ----------
def wiring(d, with_y):
    m = d["mkt"]
    bets, band = sides(d)
    a = expit(d["a"])
    got = dict(n=int(m.sum()), n_band=int(band.sum()),
               a_side=float(side(a, bets)[band].mean()) if band.any() else math.nan,
               m_side=float(side(d["p"], bets)[band].mean()) if band.any() else math.nan)
    if with_y:
        got.update(hit=float(side(d["y"], bets)[band].mean()),
                   ll_a=float(loss(d["a"][m], d["y"][m]).mean()),
                   ll_m=float(loss(np.log(d["p"][m] / (1 - d["p"][m])), d["y"][m]).mean()))
    return got


def exp03_check(d, with_y):
    """唔啱即停；啱就靜靜回傳核過嘅項目名（由 caller 決定印唔印）。"""
    got = wiring(d, with_y)
    for k, v in got.items():
        ok = v == EXP03[k] if isinstance(v, int) else abs(v - EXP03[k]) <= TOL
        if not ok:
            raise SystemExit(f"輸入表同 EXP-20270101-03 唔係同一批（{k}），即停")
    return list(got)


# ---------- power：只用協變量同模擬賽果 ----------
SCENARIOS = (
    ("k100", "真 k=1.00（冇過分自信，睇誤報率）"),
    ("k095", "真 k=0.95"),
    ("k090", "真 k=0.90（停止條件用呢個）"),
)


def truth_k(key, d):
    return np.full(len(d["a"]), {"k100": 1.00, "k095": 0.95, "k090": 0.90}[key])


def simulate(d, key, reps=REPS, min_train=MIN_TRAIN):
    """賽果由 Bernoulli(σ(k_true·z)) 抽；完全唔用真 y。"""
    idx = [k for k, _ in SCENARIOS].index(key)
    rng = np.random.default_rng([SEED, idx])
    fs = folds(d["day"], min_train)
    if not fs:
        raise SystemExit("冇任何月份有足夠訓練行")
    scored = np.zeros(len(d["a"]), bool)
    for _, _, t in fs:
        scored |= t
    truth = expit(truth_k(key, d) * d["a"])
    X = {c: design(c, d) for c in ARMS}
    se = {c: [] for c in X}
    passes = {c: 0 for c in X}
    for _ in range(reps):
        ys = (rng.random(len(truth)) < truth).astype(float)
        base = loss(d["a"][scored], ys[scored])
        st = {}
        for c in X:
            zh, _ = walk(X[c], ys, fs)
            st[c] = cluster(d["day"][scored], loss(zh[scored], ys[scored]) - base)
            se[c].append(st[c]["se"])
        adj = holm({c: one_sided(st[c]) for c in st})
        for c in st:
            passes[c] += int(st[c]["hi"] < 0 and adj[c] < ALPHA)
    return {c: dict(mean_se=float(np.mean(se[c])), power=passes[c] / reps) for c in X}


def power(d, reps=REPS, min_train=MIN_TRAIN, check=True):
    if check:
        exp03_check(d, with_y=False)          # 唔啱即停；啱就唔印
    report = dict(scenarios={})
    for key, label in SCENARIOS:
        report["scenarios"][key] = dict(label=label, **simulate(d, key, reps, min_train))
    g = report["scenarios"][GATE_SCENARIO][GATE_ARM]["power"]
    report["gate"] = dict(scenario=GATE_SCENARIO, arm=GATE_ARM, need=GATE_POWER, power=g, ok=g >= GATE_POWER)
    return report


def print_power(rep):
    """只印 SE 同功效。"""
    for key, s in rep["scenarios"].items():
        print(f"{s['label']}：c1 平均 SE {s['c1']['mean_se']:.6f} 功效 {s['c1']['power']:.3f}")
    g = rep["gate"]
    print(f"停止條件：{g['scenario']} 下 {g['arm']} 功效 {g['power']:.3f}，要 ≥ {g['need']:.2f} →", "可以跑 judge" if g["ok"] else "功效不足：停，唔好跑 judge")


# ---------- judge ----------
def judge(d, min_train=MIN_TRAIN, min_train_mkt=MIN_TRAIN_MKT, check=True, gate_reps=REPS):
    if check:
        print("EXP-20270101-03 接線核對：通過（" + "、".join(exp03_check(d, with_y=True)) + "）")
    if gate_reps:
        g = simulate(d, GATE_SCENARIO, gate_reps, min_train)[GATE_ARM]["power"]
        if g < GATE_POWER:
            raise SystemExit(f"停止條件：功效 {g:.3f} < {GATE_POWER}，唔判")
    y, z, day = d["y"], d["a"], d["day"]
    fs = folds(day, min_train)
    if not fs:
        raise SystemExit("冇計分月份")
    pred, coefs = {}, {}
    for c in ARMS:
        pred[c], coefs[c] = walk(design(c, d), y, fs)
    sc = np.isfinite(pred["c1"])
    base = loss(z, y)
    out = dict(folds=[f[0] for f in fs], coefs=coefs)

    # 主判準：公開賽果 log-loss，候選 − A（負 = 候選準啲），全部 A 場、計分月；家族數 1
    prim, ps = {}, {}
    for c in ARMS:
        delta = loss(pred[c][sc], y[sc]) - base[sc]
        prim[c] = cluster(day[sc], delta)
        month = day[sc].astype("datetime64[M]")
        prim[c]["months_negative"] = int(sum(delta[month == m].sum() < 0 for m in np.unique(month)))
        prim[c]["months"] = int(len(np.unique(month)))
        ps[c] = one_sided(prim[c])
    adj = holm(ps)
    for c in prim:
        prim[c].update(p=ps[c], holm_p=adj[c], verdict=verdict(prim[c], adj[c]))
    out["primary"] = prim

    # 甲：整體校準
    a = expit(z)
    fav = a != 0.5
    fav_side = a > 0.5
    k_in = float(fit(z[:, None], y)[0])
    out["overall"] = dict(
        k_in_sample_all_rows=k_in,
        fav_A_minus_hit_all=cluster(day[fav], side(a, fav_side)[fav] - side(y, fav_side)[fav]),
        fav_A_minus_hit_scored=cluster(day[fav & sc], side(a, fav_side)[fav & sc] - side(y, fav_side)[fav & sc]),
        fav_c1_minus_hit_scored=cluster(day[fav & sc], side(expit(pred["c1"]), fav_side)[fav & sc] - side(y, fav_side)[fav & sc]))

    # 分歧 ≥10pp 組（偏好邊由原 A 對市場定，K253 唔郁）
    bets, band = sides(d)
    hit = side(y, bets)
    g_all, g_sc = band, band & sc
    q_in = expit(k_in * z)
    other = d["mkt"] & (np.sign(a - d["p"]) != 0) & ~band     # 市場配對、非打和、分歧 <10pp
    out["band_all_months"] = dict(
        A=cluster(day[g_all], side(a, bets)[g_all]), hit=cluster(day[g_all], hit[g_all]),
        market=cluster(day[g_all], side(d["p"], bets)[g_all]),
        jia_in_sample=cluster(day[g_all], side(a, bets)[g_all] - side(q_in, bets)[g_all]),
        yi_in_sample=cluster(day[g_all], side(q_in, bets)[g_all] - hit[g_all]),
        # 相同 A 勝率分組入面，分歧組 − 其他場嘅實中（討論選擇效應用呢個，唔用乙）
        same_A_band_vs_other=same_a_compare(day, side(a, bets), hit, band, other))
    bs = dict(A=cluster(day[g_sc], side(a, bets)[g_sc]), hit=cluster(day[g_sc], hit[g_sc]),
              market=cluster(day[g_sc], side(d["p"], bets)[g_sc]))
    for c in ARMS:
        q = side(expit(pred[c]), bets)[g_sc]
        bs[c] = cluster(day[g_sc], q)
        bs[c + "_gap"] = cluster(day[g_sc], q - hit[g_sc])                   # 次要判準：估計 − 實際
        bs["jia_" + c] = cluster(day[g_sc], side(a, bets)[g_sc] - q)         # 甲：整體縮放解釋到嘅
        bs["yi_" + c] = cluster(day[g_sc], q - hit[g_sc])                    # 乙：整體縮放後未解釋差距（唔等於選擇偏差）
    bs["A_gap"] = cluster(day[g_sc], side(a, bets)[g_sc] - hit[g_sc])
    bs["market_gap"] = cluster(day[g_sc], side(d["p"], bets)[g_sc] - hit[g_sc])
    out["band_scored"] = bs

    # 校準好唔等於贏市場：市場配對、計分月
    ms = d["mkt"] & sc
    lm = np.full(len(y), np.nan)
    lm[d["mkt"]] = loss(np.log(d["p"][d["mkt"]] / (1 - d["p"][d["mkt"]])), y[d["mkt"]])   # 只計有價行，免 NaN 警告
    out["vs_market"] = {c: cluster(day[ms], (loss(pred[c][ms], y[ms]) if c != "A" else base[ms]) - lm[ms])
                        for c in ("A",) + ARMS}

    # c3 診斷（用市場價）
    mi = np.flatnonzero(d["mkt"])
    dm = {k: (v[mi] if isinstance(v, np.ndarray) else v) for k, v in d.items()}
    f3 = folds(dm["day"], min_train_mkt)
    diag = dict(folds=[f[0] for f in f3])
    if f3:
        z3, c3 = walk(design("c3", dm), dm["y"], f3)
        s3 = np.isfinite(z3)
        diag["coefs"] = c3
        diag["minus_A"] = cluster(dm["day"][s3], loss(z3[s3], dm["y"][s3]) - loss(dm["a"][s3], dm["y"][s3]))
        both = s3 & np.isfinite(pred["c1"][mi])
        if both.any():
            diag["minus_c1"] = cluster(dm["day"][both], loss(z3[both], dm["y"][both]) - loss(pred["c1"][mi][both], dm["y"][both]))
        b3, band3 = sides(dm)
        g3 = band3 & s3
        if g3.any():
            diag["band_gap"] = cluster(dm["day"][g3], side(expit(z3), b3)[g3] - side(dm["y"], b3)[g3])
        diag["vs_market"] = cluster(dm["day"][s3], loss(z3[s3], dm["y"][s3]) - lm[mi][s3])
    out["c3_diagnostic"] = diag
    return out


def fmt(st, pp=False):
    f = 100.0 if pp else 1.0
    u = "pp" if pp else ""
    return f"{st['mean']*f:+.5f}{u} [{st['lo']*f:+.5f}, {st['hi']*f:+.5f}]（{st['n']} 場／{st['days']} 日）"


def print_judge(r):
    print("計分月份", r["folds"])
    print("\n== 甲 整體校準（全部 A 場；已睇過資料，描述）==")
    o = r["overall"]
    print(f"全 2022–2023 同樣本 k（in-sample，只描述）：{o['k_in_sample_all_rows']:.4f}")
    print("較睇好一邊 A − 實際，全部：", fmt(o["fav_A_minus_hit_all"], True))
    print("較睇好一邊 A − 實際，計分月：", fmt(o["fav_A_minus_hit_scored"], True))
    print("較睇好一邊 c1 − 實際，計分月：", fmt(o["fav_c1_minus_hit_scored"], True))
    print("\n== 分歧 ≥10pp 組（偏好邊）==")
    b = r["band_all_months"]
    print("全部月份：A", fmt(b["A"], True), "｜實際", fmt(b["hit"], True), "｜市場", fmt(b["market"], True))
    print("  同樣本 k 拆：甲（整體縮放解釋）", fmt(b["jia_in_sample"], True),
          "｜乙（整體縮放後未解釋差距；唔等於選擇偏差）", fmt(b["yi_in_sample"], True))
    sa = b["same_A_band_vs_other"]
    if sa is None:
        print("  相同 A 勝率分組：冇可比較嘅格")
    else:
        print(f"  相同 A 勝率（每 {SAME_A_BIN*100:.0f}pp 一格）分歧組 − 其他場 實中：", fmt(sa, True),
              f"｜其他場 {sa['n_other']}；格內 A 差 {sa['a_gap_within_bins']*100:+.3f}pp；格內冇其他場而剔走分歧組 {sa['dropped_band']} 場")
    s = r["band_scored"]
    print("計分月、向前 k：A − 實際", fmt(s["A_gap"], True), "｜市場 − 實際", fmt(s["market_gap"], True))
    for c in ARMS:
        print(f"  {c}：甲", fmt(s['jia_' + c], True), "｜乙（整體縮放後未解釋差距）", fmt(s['yi_' + c], True))
    print("\n== 主判準：公開賽果 log-loss，候選 − 現行 A（負 = 準啲）；家族數 1 ==")
    for c, st in r["primary"].items():
        print(f"{c}：{fmt(st)} SE {st['se']:.6f}；p {st['holm_p']:.4g}；負月份 {st['months_negative']}/{st['months']} → {st['verdict']}")
    print("\n== 次要：≥10pp 組估計 − 實際（計分月）==")
    for c in ARMS:
        print(f"{c}：", fmt(s[c + "_gap"], True), "｜A：", fmt(s["A_gap"], True))
    print("\n== 對市場 log-loss（正 = 市場準啲）==")
    for c, st in r["vs_market"].items():
        print(f"{c} − 市場：", fmt(st))
    print("校準好唔等於贏市場：上面數字正就係仲輸市場；呢張單唔證明任何落注價值，K253 揀注規則凍結唔郁。")
    dg = r["c3_diagnostic"]
    print("\n== c3 診斷（用咗市場價，唔係純模型，唔判）==")
    if "minus_A" in dg:
        print("c3 − A：", fmt(dg["minus_A"]), "｜c3 − 市場：", fmt(dg["vs_market"]))
        if "minus_c1" in dg:
            print("c3 − c1：", fmt(dg["minus_c1"]))
        if "band_gap" in dg:
            print("c3 ≥10pp 組估計 − 實際：", fmt(dg["band_gap"], True))
    else:
        print("市場配對行唔夠，冇計分月份")
    print("\n完整數字 JSON：")
    print(json.dumps(r, ensure_ascii=False, sort_keys=True, default=float))
    for c, st in r["primary"].items():
        print(f"判決 {c}：{st['verdict']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("power", "judge"))
    ap.add_argument("--rows", required=True)
    args = ap.parse_args(argv)
    d = load(args.rows)
    # 參數喺呼叫時先讀模組常數（測試可以改細 REPS／MIN_TRAIN 跑真 CLI）
    if args.mode == "power":
        print_power(power(d, reps=REPS, min_train=MIN_TRAIN))
    else:
        print_judge(judge(d, min_train=MIN_TRAIN, min_train_mkt=MIN_TRAIN_MKT, gate_reps=REPS))


if __name__ == "__main__":
    main()
