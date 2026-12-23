"""HKJC 歷史回放尺 v5（Kelvin 2026-11-22；docs/model-evaluation-contract.md「HKJC 歷史回放尺 v5」）。

同 v4 一模一樣，只改一樣：校準加馬匹數。
v4：p = σ(a + α·(raw − 場均))。一場 N 匹只有 3 個位，所以 6 匹場每匹基準 50%、14 匹場 21%；
v4 唔知 N，細場系統性估低、大場估高 → log-loss 同殘差診斷都帶住場次大細雜訊（EXP-20261122-22／23 發現）。
v5：p = σ(a + α·(raw − 場均) + γ·logit(3/N))，(a, α, γ) 由訓練段 fit（γ 理論值 ≈1）。
v5.1（EXP-20261122-33）：護欄 2 改為「場內 AUC Δ CI 下界 > −0.0015，而且 Gold、Good 點估計 > −1.0pp」。
v5.2（EXP-20261123-03）：加護欄 4「爭勝馬頭二 Plackett–Luce 損失唔准顯著變差」（兩個模型頭四聯集入面，邊兩匹跑頭二）；每次照印。

主指標：入頭三 log-loss（逐匹）。(a, α, γ) 由訓練段 fit：
  dev 窗 → 逐季 walk-forward（測 2021/22–2023/24，各用之前季，最早 2020/21）；holdout／terminal 窗 → 用全 dev fit。
  baseline 同候選各自 fit（公平：兩邊都有自己嘅校準）。
判法（v4）：
  1. Δlog-loss（候選 − baseline）95% CI 上界 < 0（按賽日 bootstrap 2,000）
  2. 護欄：Gold、Good 各自 95% CI 下界 > −1.0pp
  3. Δlog-loss 好過 95% 場內洗牌 null（同幅度、冇資訊；200 次）
  另報場內 AUC Δ、capture@5、頭二選有中。
用法：python3 hkjc_replay_compare_v5.py <base.jsonl> <cand.jsonl> [--window dev|holdout|terminal] [--null 200] [--calib <cand_full.jsonl>]
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / ".agents/skills/shared_racing"))
try:
    from eval_metrics import race_metrics  # noqa: E402
except ImportError:
    sys.path.insert(0, "/Users/imac/Antigravity-repo/.agents/skills/shared_racing")
    from eval_metrics import race_metrics  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine_fingerprint  # noqa: E402

AUC_GUARD = -0.0015          # v5.1：場內 AUC Δ 95% CI 下界要高過呢個（EXP-20261122-33）
GOLD_GOOD_GUARD_PP = -1.0    # v5.1：Gold、Good 點估計要高過呢個（pp，EXP-20261122-33）
TOP2_PL_GUARD = 0.0          # v5.2：爭勝馬頭二 PL 損失 Δ 95% CI 下界要 ≤ 0（EXP-20261123-03）
BOOTSTRAP = 2000
WIN = {"dev": ("2020-09-01", "2024-07-31"), "holdout": ("2024-09-01", "2026-07-31"), "terminal": ("2026-08-01", "2099-12-31")}


def season(d):
    return int(d[:4]) if int(d[5:7]) >= 9 else int(d[:4]) - 1


def dev_scored_keys(baseline, keys):
    """Keys the development evaluator scores after season calibration."""
    lo, hi = WIN['dev']
    return [k for k in keys if lo <= baseline[k]['date'] <= hi
            and season(baseline[k]['date']) in (2021, 2022, 2023)
            and sum(1 for h in baseline[k]['horses'] if h['pos'] and h['pos'] <= 3) >= 3]


def load(p):
    return {(x["meeting"], x["race"]): x for x in map(json.loads, open(p)) if "horses" in x}


def field_logit(n: int) -> float:
    """logit(3/N)：N 匹只有 3 個位嘅基準；N ≤ 3 當 N = 4（實際冇呢種場）。"""
    n = max(int(n), 4)
    return float(np.log(3.0 / (n - 3.0)))


def race_xy(x, raws=None):
    hs = [h for h in x["horses"] if h["pos"]]
    r = np.array([h["raw"] for h in hs]) if raws is None else raws
    return r - r.mean(), np.array([int(h["pos"] <= 3) for h in hs])


def race_x2(x, raws=None):
    xc, y = race_xy(x, raws)
    return np.column_stack([xc, np.full(len(xc), field_logit(len(xc)))]), y


def fit(races):
    X = np.vstack([race_x2(x)[0] for x in races])
    Y = np.concatenate([race_x2(x)[1] for x in races])
    m = LogisticRegression(C=1e6, max_iter=5000).fit(X, Y)
    return float(m.intercept_[0]), float(m.coef_[0][0]), float(m.coef_[0][1])


def ll(x, ab, raws=None):
    a, b, g = ab
    X, y = race_x2(x, raws)
    xc = X[:, 0]
    p = 1 / (1 + np.exp(-(a + b * xc + g * X[:, 1])))
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).sum()), len(y)


def auc(x, raws=None):
    xc, y = race_xy(x, raws)
    pos, neg = xc[y == 1], xc[y == 0]
    if not len(pos) or not len(neg):
        return None
    return float(np.mean([(p > n) + 0.5 * (p == n) for p in pos for n in neg]))


# ---- v5.2 頭二護欄（EXP-20261123-03）：爭勝馬頭二 Plackett–Luce 損失 ----
# 爭勝馬 = baseline 同候選各自頭四名嘅聯集；喺呢班馬入面，P(第一) = softmax(β·(raw − 集內平均))，
# P(第二 | 第一已走) 同一個 softmax 剷走頭馬再正規化；損失 = −log P(第一) − log P(第二 | 第一)。β 由訓練段 fit（各自）。
def _top2_parts(x, raws=None):
    hs = [h for h in x["horses"] if h["pos"]]
    r = np.array([h["raw"] for h in hs]) if raws is None else np.asarray(raws, float)
    return r, np.array([h["pos"] for h in hs]), [h["n"] for h in hs]


def _top4(r, ids):
    return {ids[i] for i in np.argsort(-r, kind="stable")[:4]}


def top2_loss(r, pos, ids, cset, b):
    idx = [i for i, n in enumerate(ids) if n in cset]
    rr, pp = r[idx], pos[idx]
    order = np.argsort(pp, kind="stable")
    i1, i2 = order[0], order[1]
    z = b * (rr - rr.mean())
    z = z - z.max()
    log_s1 = float(np.log(np.exp(z).sum()))
    rem = np.delete(z, i1)
    m2 = float(rem.max())
    log_s2 = m2 + float(np.log(np.exp(rem - m2).sum()))
    return float(-((z[i1] - log_s1) + (z[i2] - log_s2)))


def _is_finite_number(value) -> bool:
    return isinstance(value, (int, float, np.number)) and not isinstance(value, (bool, np.bool_)) and bool(np.isfinite(value))


def v52_guardrail_verdict(*, auc_ci_low: float, gold_delta_pp: float,
                          good_delta_pp: float, top2_pl_ci_low: float) -> dict:
    """HKJC v5.2 護欄 2（場內 AUC CI 下界＋Gold/Good 點估計）同護欄 4（爭勝馬頭二 PL）唯一判決入口。"""
    thresholds = {
        "auc_ci_low_gt": AUC_GUARD,
        "gold_good_pp_gt": GOLD_GOOD_GUARD_PP,
        "top2_pl_ci_low_le": TOP2_PL_GUARD,
    }
    if not all(_is_finite_number(v) for v in (auc_ci_low, gold_delta_pp, good_delta_pp, top2_pl_ci_low)):
        return {
            "passed": False,
            "guardrail_2": False,
            "guardrail_4": False,
            "checks": {
                "auc_ci_low_gt_guard": False,
                "gold_point_gt_guard": False,
                "good_point_gt_guard": False,
                "top2_pl_ci_low_le_0": False,
            },
            "thresholds": thresholds,
        }
    auc_ok = bool(float(auc_ci_low) > AUC_GUARD)
    gold_ok = bool(float(gold_delta_pp) > GOLD_GOOD_GUARD_PP)
    good_ok = bool(float(good_delta_pp) > GOLD_GOOD_GUARD_PP)
    g2 = bool(auc_ok and gold_ok and good_ok)
    g4 = bool(float(top2_pl_ci_low) <= TOP2_PL_GUARD)
    return {
        "passed": bool(g2 and g4),
        "guardrail_2": g2,
        "guardrail_4": g4,
        "checks": {
            "auc_ci_low_gt_guard": auc_ok,
            "gold_point_gt_guard": gold_ok,
            "good_point_gt_guard": good_ok,
            "top2_pl_ci_low_le_0": g4,
        },
        "thresholds": thresholds,
    }


def _normalize_race_map(races) -> dict:
    if isinstance(races, dict):
        return dict(races)
    out = {}
    for row in races:
        key = (row["meeting"], row["race"])
        if key in out:
            raise ValueError(f"duplicate race key: {key}")
        out[key] = row
    return out


def _picks_for_race(x: dict) -> list:
    if x.get("picks"):
        return list(x["picks"])
    hs = [h for h in x["horses"] if h.get("pos")]
    return [h["n"] for h in sorted(hs, key=lambda h: (-float(h["raw"]), h["n"]))]


def evaluate_v52_guardrails(
    base_races,
    cand_races,
    *,
    keys=None,
    top2_beta=None,
    bootstrap: int = BOOTSTRAP,
    seed: int = 0,
) -> dict:
    """Evaluate HKJC v5.2 guardrails (護欄 2 & 護欄 4) on paired race records.

    Single reusable entry point shared across replay and forward adjudication.
    Caller must supply `top2_beta` as `(tb, tc)` or `callable(key) -> (tb, tc)`
    so top-2 Plackett-Luce slopes are never fit in-sample on the evaluation window.
    """
    B = _normalize_race_map(base_races)
    C = _normalize_race_map(cand_races)
    if keys is None:
        if set(B) != set(C):
            raise ValueError("unpaired baseline and candidate races")
        keys = sorted(B, key=lambda k: (B[k]["date"], k))
    else:
        keys = list(keys)
    if top2_beta is None:
        raise ValueError("top2_beta is required")
    beta_fn = top2_beta if callable(top2_beta) else (lambda _k: top2_beta)

    rows = []
    auc_races = 0
    top2_races = 0
    for k in keys:
        if k not in B or k not in C:
            raise ValueError(f"missing paired race: {k}")
        bx, cx = B[k], C[k]
        if bx.get("date") != cx.get("date"):
            raise ValueError(f"date mismatch for race: {k}")
        bhs = [h for h in bx.get("horses") or [] if h.get("pos")]
        chs = [h for h in cx.get("horses") or [] if h.get("pos")]
        if any(not _is_finite_number(h.get("raw")) for h in (*bhs, *chs)):
            raise ValueError(f"non-finite raw score for race: {k}")
        b_pos = {h["n"]: int(h["pos"]) for h in bhs}
        c_pos = {h["n"]: int(h["pos"]) for h in chs}
        if len(b_pos) != len(bhs) or len(c_pos) != len(chs) or b_pos != c_pos:
            raise ValueError(f"runner/placing mismatch for race: {k}")
        if sum(1 for p in b_pos.values() if p <= 3) < 3:
            continue
        top = [n_ for n_, p in b_pos.items() if p <= 3]
        mb = race_metrics(_picks_for_race(bx), top, actual_pos=b_pos)
        mc = race_metrics(_picks_for_race(cx), top, actual_pos=b_pos)
        ab, ac = auc(bx), auc(cx)
        if ab is not None and ac is not None:
            auc_races += 1
            auc_d = ac - ab
        else:
            auc_d = 0.0
        t2d = 0.0
        if _top2_ok(bx):
            rb2, pos2, ids2 = _top2_parts(bx)
            cmap = {h["n"]: float(h["raw"]) for h in chs}
            rc2 = np.array([cmap[n_] for n_ in ids2], dtype=float)
            cs2 = _top4(rb2, ids2) | _top4(rc2, ids2)
            if len(cs2) >= 2:
                tb, tc = beta_fn(k)
                if not (_is_finite_number(tb) and _is_finite_number(tc)):
                    raise ValueError("non-finite top2_beta")
                t2d = top2_loss(rc2, pos2, ids2, cs2, float(tc)) - top2_loss(rb2, pos2, ids2, cs2, float(tb))
                top2_races += 1
        rows.append({
            "k": k,
            "date": bx["date"],
            "gold": float(mc["gold"]) - float(mb["gold"]),
            "good": float(mc["good_positional"]) - float(mb["good_positional"]),
            "auc": float(auc_d),
            "t2": float(t2d),
        })

    thresholds = {
        "auc_ci_low_gt": AUC_GUARD,
        "gold_good_pp_gt": GOLD_GOOD_GUARD_PP,
        "top2_pl_ci_low_le": TOP2_PL_GUARD,
    }
    if not rows or auc_races == 0 or top2_races == 0:
        return {
            "status": "unavailable",
            "ruler": "hkjc_replay_compare_v5.2",
            "passed": False,
            "guardrail_2": False,
            "guardrail_4": False,
            "reason": "insufficient_races_for_v52_guardrail",
            "races": len(rows),
            "days": len({r["date"] for r in rows}),
            "auc_races": auc_races,
            "top2_races": top2_races,
            "thresholds": thresholds,
        }

    days = sorted({r["date"] for r in rows})
    by_day = defaultdict(list)
    for i, r in enumerate(rows):
        by_day[r["date"]].append(i)
    gold_arr = np.array([r["gold"] for r in rows], dtype=float)
    good_arr = np.array([r["good"] for r in rows], dtype=float)
    auc_arr = np.array([r["auc"] for r in rows], dtype=float)
    t2_arr = np.array([r["t2"] for r in rows], dtype=float)

    rng = np.random.default_rng(seed)
    bs_a = np.empty(bootstrap, dtype=float)
    bs_t2 = np.empty(bootstrap, dtype=float)
    for b_idx in range(bootstrap):
        ii = np.concatenate([by_day[days[j]] for j in rng.integers(0, len(days), len(days))])
        bs_a[b_idx] = auc_arr[ii].mean()
        bs_t2[b_idx] = t2_arr[ii].mean()

    auc_lo, auc_hi = map(float, np.percentile(bs_a, [2.5, 97.5]))
    t2_lo, t2_hi = map(float, np.percentile(bs_t2, [2.5, 97.5]))
    gold_pp = float(gold_arr.mean() * 100.0)
    good_pp = float(good_arr.mean() * 100.0)
    verdict = v52_guardrail_verdict(
        auc_ci_low=auc_lo,
        gold_delta_pp=gold_pp,
        good_delta_pp=good_pp,
        top2_pl_ci_low=t2_lo,
    )
    return {
        "status": "available",
        "ruler": "hkjc_replay_compare_v5.2",
        **verdict,
        "races": len(rows),
        "days": len(days),
        "auc_races": auc_races,
        "top2_races": top2_races,
        "bootstrap_replicates": int(bootstrap),
        "seed": int(seed),
        "metrics": {
            "auc_delta": float(auc_arr.mean()),
            "auc_ci": [auc_lo, auc_hi],
            "gold_delta_pp": gold_pp,
            "good_delta_pp": good_pp,
            "top2_pl_delta": float(t2_arr.mean()),
            "top2_pl_ci": [t2_lo, t2_hi],
        },
    }


def _top2_ok(x):
    pos = [h["pos"] for h in x["horses"] if h["pos"]]
    return pos.count(1) == 1 and 2 in pos


def fit_top2(B, C, keys, use_c):
    from scipy.optimize import minimize_scalar
    rows = []
    for k in keys:
        if k not in C or not _top2_ok(B[k]):
            continue
        rb, pos, ids = _top2_parts(B[k])
        cmap = {h["n"]: h["raw"] for h in C[k]["horses"]}
        rc = np.array([cmap.get(n, v) for n, v in zip(ids, rb)])
        cset = _top4(rb, ids) | _top4(rc, ids)
        rows.append((rc if use_c else rb, pos, ids, cset))
    f = lambda b: sum(top2_loss(r, pos, ids, cs, b) for r, pos, ids, cs in rows)   # noqa: E731
    return float(minimize_scalar(f, bounds=(0.0, 2.0), method="bounded").x)


def venue_coverage(B, C, keys):
    """逐場地數候選有幾多場真係改咗分 → {場地: (有變場數, 場數)}；只做接線診斷，唔影響判決。

    EXP-20261222-02：組件唔認得「沙田AWT」，325 場泥地一場都冇生效，但合計 PASS 睇唔出。
    """
    out = {}
    for k in keys:
        venue = "泥地" if B[k].get("awt") else {"沙田": "沙田草地"}.get(B[k].get("venue"), B[k].get("venue") or "未知")
        raws = [{h["n"]: h["raw"] for h in x[k]["horses"]} for x in (B, C)]
        changed, total = out.get(venue, (0, 0))
        out[venue] = (changed + (raws[0] != raws[1]), total + 1)
    return out


def coverage_lines(coverage):
    if not coverage:
        return []
    lines = ["生效範圍（有改分場數）：" + "｜".join(f"{v} {c}/{n}" for v, (c, n) in sorted(coverage.items()))]
    dead = [v for v, (c, n) in sorted(coverage.items()) if n and not c]
    if dead:
        lines.append(f"⚠️ {'、'.join(dead)} 一場都冇改分：如果唔係設計只計其他場地，就係接線漏咗；判決唔涵蓋呢啲場地。")
    return lines


def main():
    a = sys.argv
    window = a[a.index("--window") + 1] if "--window" in a else "dev"
    nnull = int(a[a.index("--null") + 1]) if "--null" in a else 200
    B, C = load(a[1]), load(a[2])
    # --calib：候選校準用嘅檔（walk-forward 檔冇訓練季時用全季版本；只影響 (a, α) 兩個純量）
    CC = load(a[a.index("--calib") + 1]) if "--calib" in a else C
    keys = sorted(set(B) & set(C))
    lo, hi = WIN[window]
    test = [k for k in keys if lo <= B[k]["date"] <= hi and sum(1 for h in B[k]["horses"] if h["pos"] and h["pos"] <= 3) >= 3]
    devk = [k for k in sorted(B) if WIN["dev"][0] <= B[k]["date"] <= WIN["dev"][1]]   # 校準用 baseline 全部 dev（唔受候選檔覆蓋影響）
    if window == "dev":
        params = {}
        for ts in (2021, 2022, 2023):
            tr = [k for k in devk if season(B[k]["date"]) < ts]
            params[ts] = (fit([B[k] for k in tr]), fit([CC[k] for k in tr if k in CC]))
        test = dev_scored_keys(B, keys)
        par = lambda k: params[season(B[k]["date"])]
        t2par = {ts: (fit_top2(B, CC, [k for k in devk if season(B[k]["date"]) < ts], False),
                      fit_top2(B, CC, [k for k in devk if season(B[k]["date"]) < ts], True)) for ts in params}
        t2 = lambda k: t2par[season(B[k]["date"])]
    else:
        pb, pc = fit([B[k] for k in devk]), fit([CC[k] for k in devk if k in CC])
        par = lambda k: (pb, pc)
        t2b, t2c = fit_top2(B, CC, devk, False), fit_top2(B, CC, devk, True)
        t2 = lambda k: (t2b, t2c)
    rows = []
    for k in test:
        pb, pc = par(k)
        lb, n = ll(B[k], pb)
        lc, _ = ll(C[k], pc)
        hs = [h for h in B[k]["horses"] if h["pos"]]
        pos = {h["n"]: h["pos"] for h in hs}
        top = [n_ for n_, p in pos.items() if p <= 3]
        mb = race_metrics(B[k]["picks"], top, actual_pos=pos)
        mc = race_metrics(C[k]["picks"], top, actual_pos=pos)
        ab, ac = auc(B[k]), auc(C[k])
        t2d = 0.0
        if _top2_ok(B[k]):
            rb2, pos2, ids2 = _top2_parts(B[k])
            cmap = {h["n"]: h["raw"] for h in C[k]["horses"]}
            rc2 = np.array([cmap.get(n_, v) for n_, v in zip(ids2, rb2)])
            cs2 = _top4(rb2, ids2) | _top4(rc2, ids2)
            tb, tc = t2(k)
            t2d = top2_loss(rc2, pos2, ids2, cs2, tc) - top2_loss(rb2, pos2, ids2, cs2, tb)
        def _hits(picks):   # Kelvin 2026-11-23：頭二入面入頭三匹數、首選贏
            p2 = [n_ for n_ in picks if n_ in pos][:2]
            return [sum(pos[n_] <= 3 for n_ in p2), float(bool(p2) and pos[p2[0]] == 1)]
        hb, hc = _hits(B[k]["picks"]), _hits(C[k]["picks"])
        rows.append({"k": k, "date": B[k]["date"], "dl": (lc - lb), "n": n, "auc": (ac - ab) if ab is not None else 0.0, "t2": t2d,
                     "hit": [hc[0] - hb[0], hc[1] - hb[1]],
                     "m": [float(mc[q]) - float(mb[q]) for q in ("gold", "good_positional", "top3_capture_at5", "top2_any_hit")]})
    days = sorted({r["date"] for r in rows})
    by_day = defaultdict(list)
    for i, r in enumerate(rows):
        by_day[r["date"]].append(i)
    dl = np.array([r["dl"] for r in rows])
    nn = np.array([r["n"] for r in rows])
    M = np.array([r["m"] for r in rows])
    AU = np.array([r["auc"] for r in rows])
    T2 = np.array([r["t2"] for r in rows])
    HT = np.array([r["hit"] for r in rows], dtype=float)
    rng = np.random.default_rng(0)
    bs_l, bs_m, bs_a, bs_t2, bs_h = [], [], [], [], []
    for _ in range(BOOTSTRAP):
        ii = np.concatenate([by_day[days[j]] for j in rng.integers(0, len(days), len(days))])
        bs_l.append(dl[ii].sum() / nn[ii].sum())
        bs_m.append(M[ii].mean(0))
        bs_a.append(AU[ii].mean())
        bs_t2.append(T2[ii].mean())
        bs_h.append(HT[ii].sum(0))
    bs_l, bs_m, bs_a, bs_t2, bs_h = np.array(bs_l), np.array(bs_m), np.array(bs_a), np.array(bs_t2), np.array(bs_h)
    d_ll = dl.sum() / nn.sum()
    # null：候選對 baseline 嘅 raw Δ 喺場內洗牌，加返落 baseline，同一套校準（用候選嘅 α）
    null = []
    for _ in range(nnull):
        tot = 0.0
        for r in rows:
            k = r["k"]
            bh = {h["n"]: h for h in B[k]["horses"]}
            ch = {h["n"]: h for h in C[k]["horses"]}
            hs = [h for h in B[k]["horses"] if h["pos"]]
            dlt = np.array([ch[h["n"]]["raw"] - bh[h["n"]]["raw"] for h in hs])
            raws = np.array([h["raw"] for h in hs]) + rng.permutation(dlt)
            pb, pc = par(k)
            lnull, _ = ll(B[k], pc, raws)
            lb, _ = ll(B[k], pb)
            tot += lnull - lb
        null.append(tot / nn.sum())
    null = np.array(null)
    lo_m = np.percentile(bs_m, 2.5, axis=0) * 100
    pass1 = np.percentile(bs_l, 97.5) < 0
    # v5.1 護欄（EXP-20261122-33，2026-11-22）：排名護欄改用場內 AUC（Gold／Good CI 太闊：剷走成個狀態維度都差啲捉唔到）；
    # Gold／Good 只做明顯傷害護欄（點估計 > −1.0pp）。舊 v5 護欄照印，方便對照。
    auc_lo = np.percentile(bs_a, 2.5)
    pts = M.mean(0) * 100
    old_pass2 = lo_m[0] > GOLD_GOOD_GUARD_PP and lo_m[1] > GOLD_GOOD_GUARD_PP
    pass3 = (null > d_ll).mean() >= 0.95
    # v5.2 頭二護欄（EXP-20261123-03）：爭勝馬頭二 PL 損失唔准顯著變差（95% CI 下界 > 0 = 差咗 → REJECT）
    t2_lo, t2_hi = np.percentile(bs_t2, [2.5, 97.5])
    guard = v52_guardrail_verdict(auc_ci_low=auc_lo, gold_delta_pp=pts[0],
                                  good_delta_pp=pts[1], top2_pl_ci_low=t2_lo)
    pass2 = guard["guardrail_2"]
    pass4 = guard["guardrail_4"]
    print(f"窗 {window}：{len(rows)} 場、{len(days)} 日｜v5 校準（baseline）{par(rows[0]['k'])[0]}" if rows else "冇場")
    print(f"baseline 絕對 log-loss（每匹）{sum(ll(B[r['k']], par(r['k'])[0])[0] for r in rows) / nn.sum():.5f}")
    print(f"Δlog-loss（每匹）{d_ll:+.5f} [{np.percentile(bs_l, 2.5):+.5f},{np.percentile(bs_l, 97.5):+.5f}]｜好過 null {(null > d_ll).mean() * 100:.0f}%")
    print(f"Δ場內 AUC {AU.mean():+.4f} [{np.percentile(bs_a, 2.5):+.4f},{np.percentile(bs_a, 97.5):+.4f}]")
    for i, lab in enumerate(("Gold", "Good", "capture@5", "頭二選有中")):
        print(f"{lab} {M[:, i].mean() * 100:+.2f} [{lo_m[i]:+.2f},{np.percentile(bs_m[:, i], 97.5) * 100:+.2f}]")
    print(f"Δ爭勝馬頭二 PL 損失（每場，負 = 頭二排得準啲）{T2.mean():+.4f} [{t2_lo:+.4f},{t2_hi:+.4f}]")
    h_lo, h_hi = np.percentile(bs_h, 2.5, axis=0), np.percentile(bs_h, 97.5, axis=0)
    print(f"頭二入面入頭三（總匹數差，Kelvin 上線參考）{HT[:, 0].sum():+.0f} [{h_lo[0]:+.0f},{h_hi[0]:+.0f}]｜首選贏 {HT[:, 1].sum():+.0f} [{h_lo[1]:+.0f},{h_hi[1]:+.0f}]")
    verdict = "PASS" if (pass1 and pass2 and pass3 and pass4) else "REJECT"
    print(f"v5.2 判決：{verdict}（log-loss CI 上界<0 {'✅' if pass1 else '❌'}｜AUC 下界>{AUC_GUARD} 而且 Gold／Good 點估計>−1pp {'✅' if pass2 else '❌'}｜好過 95% null {'✅' if pass3 else '❌'}｜頭二唔顯著變差 {'✅' if pass4 else '❌'}）")
    print(f"（舊 v5 護欄 Gold／Good CI 下界>−1pp：{'✅' if old_pass2 else '❌'} —— 只供對照）")
    for line in coverage_lines(venue_coverage(B, C, test)) + engine_fingerprint.warnings([B[k] for k in {*devk, *test}], engine_fingerprint.production()):
        print(line)


if __name__ == "__main__":
    main()
