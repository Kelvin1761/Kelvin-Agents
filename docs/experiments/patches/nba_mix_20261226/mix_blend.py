"""四個混合候選對現行正式機率 p_ms4：逐日向前擬合，按日成對 bootstrap 比 log-loss。"""
from __future__ import annotations

import numpy as np

from mix_data import STATS, InputError, boot, take, usable_before

CANDIDATES = {"market_s4": "市場＋p_s4", "market_new": "市場＋新模型",
              "market_s4_new": "市場＋p_s4＋新模型", "by_stat": "三樣一齊，逐項數各自係數"}
# 對照：同一個結構但冇新模型。贏 p_ms4 可能只係因為重新校準，要再贏呢個先可以話係新模型嘅功勞。
REFERENCE = {"market_new": "market_s4", "market_s4_new": "market_s4", "by_stat": "by_stat_no_new"}
WARM_DAYS, MIN_DAYS = 6, 15
CLIP = (.02, .98)      # 同正式 ms2_layer 一樣


def logit(p):
    p = np.clip(p, *CLIP)
    return np.log(p / (1 - p))


def sigmoid(z):
    return 1 / (1 + np.exp(-np.clip(z, -35, 35)))


def loss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def fit(x, y):
    """冇懲罰 logistic（Newton）。唔收斂或者分得太開就出錯，唔會靜靜交個壞係數。"""
    w = np.zeros(x.shape[1])
    for _ in range(50):
        p = sigmoid(x @ w)
        try:
            step = np.linalg.solve((x * (p * (1 - p))[:, None]).T @ x, x.T @ (y - p))
        except np.linalg.LinAlgError:
            raise InputError("擬合失敗：輸入欄完全重疊或者資料太少") from None
        w = w + step
        if not np.isfinite(w).all() or np.abs(w).max() > 50:
            break
        if np.abs(step).max() < 1e-8:
            return w
    raise InputError("擬合唔收斂")


def predict(train, target, name):
    parts = {"market_s4": ("m", "s"), "market_new": ("m", "n"), "market_s4_new": ("m", "s", "n"),
             "by_stat": ("m", "s", "n"), "by_stat_no_new": ("m", "s")}[name]

    def columns(d):
        source = {"m": 1 / d["price"], "s": d["p_s4"], "n": d["p_new"]}
        return np.column_stack([logit(source[c]) for c in parts])

    out, coef = np.empty(len(target["y"])), {}
    dummies = lambda d: (d["stat"][:, None] == np.array(STATS)).astype(float)  # noqa: E731
    for s in STATS:
        if len(set(train["y"][train["stat"] == s])) != 2:
            raise InputError(f"{s} 訓練資料唔夠（要有中同唔中）")
    if not name.startswith("by_stat"):
        w = fit(np.c_[dummies(train), columns(train)], train["y"])
        return sigmoid(np.c_[dummies(target), columns(target)] @ w), {"all": w.round(4).tolist()}
    for s in STATS:
        a, b = train["stat"] == s, target["stat"] == s
        w = fit(np.c_[np.ones(a.sum()), columns(train)[a]], train["y"][a])
        out[b] = sigmoid(np.c_[np.ones(b.sum()), columns(target)[b]] @ w)
        coef[s] = w.round(4).tolist()
    return out, coef


def walk(data, names, start=None, warm=WARM_DAYS):
    """逐日向前。回傳每行機率（熱身日 = NaN）、最後係數、因結果遲到而冇用嘅行數。"""
    scored = data["outcome"] != "void"
    days = sorted(set(data["date"]))
    out = {n: np.full(len(data["y"]), np.nan) for n in names}
    coef, late = {}, 0
    for i, day in enumerate(days):
        if i < warm or (start and day < start):
            continue
        ok, now = usable_before(data, day) & scored, data["date"] == day
        late = max(late, int(((data["date"] < day) & scored & ~ok).sum()))
        if len(set(data["date"][ok])) < warm:
            raise InputError(f"{day} 之前有齊結果嘅日數唔夠 {warm} 日")
        train, target = take(data, ok), take(data, now)
        for n in names:
            out[n][now], coef[n] = predict(train, target, n)
    return out, coef, late


def judge(data, start=None, only=None, min_days=MIN_DAYS):
    """only = 12 月確認嗰個單一候選（用 95%）；None = dev，四個候選用 Bonferroni 闊界。"""
    names = [only] if only else list(CANDIDATES)
    refs = sorted({REFERENCE[n] for n in names if n in REFERENCE} - set(names))
    pred, coef, late = walk(data, names + refs, start)
    k = np.isfinite(pred[names[0]]) & (data["outcome"] != "void")
    if not k.any():
        raise InputError("冇判決日")
    day, y = data["date"][k], data["y"][k]
    losses = {n: loss(p[k], y) for n, p in pred.items()}
    base, family = loss(data["p_ms4"][k], y), len(names)
    out = {"base": "p_ms4", "logloss_p_ms4": float(base.mean()), "eval_from": min(map(str, day)), "eval_to": max(map(str, day)),
           "late_training_rows": late, "family": family, "candidates": {}}
    for n in names:
        d = losses[n] - base
        row = {"label": CANDIDATES[n], "vs_p_ms4": boot(day, d, family=family), "last_coef": coef[n],
               "by_stat_report_only": {s: boot(day[m], d[m]) for s in STATS if (m := data["stat"][k] == s).any()}}
        beats = row["vs_p_ms4"]["ci_family"][1] < 0
        if n in REFERENCE:
            row["vs_same_without_new"] = boot(day, losses[n] - losses[REFERENCE[n]], family=family)
            row["passes"] = beats and row["vs_same_without_new"]["ci_family"][1] < 0
            row["reading"] = ("新模型有額外幫助" if row["passes"] else
                              "好過正式機率，但似係重新校準嘅功勞，唔算新模型" if beats else "未見好過正式機率")
        else:
            row["passes"] = False      # 對照組：就算贏，都只係講明要重新校準
            row["reading"] = "冇新模型、只係重新校準都好過正式機率" if beats else "未見好過正式機率"
        out["candidates"][n] = row
    days = len(set(day))
    if days < min_days:
        for row in out["candidates"].values():
            row["passes"] = None
            row["reading"] = "樣本唔夠，唔判；區間只作診斷"
    winners = [n for n in names if out["candidates"][n]["passes"]] if days >= min_days else []
    out["chosen"] = min(winners, key=lambda n: out["candidates"][n]["vs_p_ms4"]["delta"]) if winners else None
    out["verdict"] = ("過關" if winners else f"樣本唔夠（得 {days} 日，要 {min_days} 日），唔判" if days < min_days else "唔過")
    return out, pred
