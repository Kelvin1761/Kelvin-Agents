"""AU／HKJC 混合底重擬共用數學核心（純 numpy／scipy／pandas，零 repo 依賴，可原封嵌入 Colab 腳本）。

設計原則：
1. 單一真源：pack_au.py／pack_hkjc.py 會將呢份 core 嵌入單檔 Colab 腳本，避免本機同雲端出現兩份公式。
2. 零改動精確還原：參數化 θ = (w − w0) · sd；當 θ = 0 時，score 逐位等於現行引擎分（offset 保留其他加成與捨入）。
3. 嚴格防時間洩漏：選 λ 嘅時間前推只喺訓練段內部切分；零變異欄自動鎖定喺 w0。
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np
from scipy.optimize import minimize

DEFAULT_LAMBDAS = (0.001, 0.005, 0.02, 0.1, 0.5, 2.0, 10.0, 100.0)


def logit_clip(p: np.ndarray, clip: float = 1e-4) -> np.ndarray:
    """安全 logit，同 blend_receipt／model_blend 口徑一致。"""
    pc = np.clip(np.asarray(p, dtype=float), float(clip), 1.0 - float(clip))
    return np.log(pc / (1.0 - pc))


def build_dead_heat_target(race_codes: np.ndarray, finish_pos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """回傳 (y, has_winner_race_mask)：平頭頭馬等分 1/k；欠名次馬 y=0 但仍留喺 softmax 分母。"""
    pos = np.asarray(finish_pos, dtype=float)
    is_win = np.isfinite(pos) & (pos == 1.0)
    n_races = int(race_codes.max()) + 1 if len(race_codes) else 0
    k = np.bincount(race_codes, weights=is_win.astype(float), minlength=n_races)
    has_win = k > 0.0
    denom = np.where(has_win, k, 1.0)[race_codes]
    y = np.where(is_win, 1.0 / denom, 0.0)
    return y, has_win


def center_within_race(X: np.ndarray, race_codes: np.ndarray) -> np.ndarray:
    """場內減平均（全場鎖定出賽名單）；缺失偏差填 0。"""
    arr = np.asarray(X, dtype=float)
    if arr.ndim != 2 or len(arr) == 0:
        return arr.copy()
    n_races = int(race_codes.max()) + 1
    out = np.empty_like(arr, dtype=float)
    counts = np.bincount(race_codes, minlength=n_races).astype(float)
    counts_safe = np.maximum(counts, 1.0)
    for j in range(arr.shape[1]):
        col = arr[:, j]
        valid = np.isfinite(col)
        sums = np.bincount(race_codes[valid], weights=col[valid], minlength=n_races)
        cnt_v = np.bincount(race_codes[valid], minlength=n_races)
        means = np.where(cnt_v > 0, sums / np.maximum(cnt_v, 1.0), 0.0)
        diff = np.where(valid, col - means[race_codes], 0.0)
        # 驗證counts_safe避免靜默除零；若成場全缺則 diff 已為 0
        _ = counts_safe
        out[:, j] = diff
    return out


def train_std(Z_train: np.ndarray, floor: float = 1e-12) -> tuple[np.ndarray, np.ndarray]:
    """只用訓練段計欄位標準差（ddof=1）；回傳 (sd_safe, active_mask)。"""
    if len(Z_train) <= 1:
        sd = np.zeros(Z_train.shape[1], dtype=float)
    else:
        sd = np.std(Z_train, axis=0, ddof=1)
    active = np.isfinite(sd) & (sd > floor)
    sd_safe = np.where(active, sd, 1.0)
    return sd_safe, active


def _softmax_nll_and_grad(u: np.ndarray, race_codes: np.ndarray, y: np.ndarray,
                          n_races: int, race_mask: np.ndarray) -> tuple[float, np.ndarray]:
    """場內條件 logit 平均負對數似然及對 u 嘅梯度。"""
    mx = np.full(n_races, -np.inf, dtype=float)
    np.maximum.at(mx, race_codes, u)
    e = np.exp(np.clip(u - mx[race_codes], -60.0, 0.0))
    s = np.bincount(race_codes, weights=e, minlength=n_races)
    q = e / np.maximum(s[race_codes], 1e-300)
    n_eff = float(max(int(race_mask.sum()), 1))
    rm = race_mask[race_codes]
    race_nll = np.log(np.maximum(s[race_mask], 1e-300)) + mx[race_mask]
    loss = (float(race_nll.sum()) - float((u[rm] * y[rm]).sum())) / n_eff
    grad_u = np.where(rm, (q - y) / n_eff, 0.0)
    return loss, grad_u


def fit_engine_temp(raw_centered: np.ndarray, race_codes: np.ndarray, y: np.ndarray,
                    has_win_race: np.ndarray, offset_extra: np.ndarray | None = None,
                    scale: float = 10.0) -> float:
    """喺訓練段擬合單維 softmax 斜率 β（非負）；預設 raw/10。"""
    x = np.asarray(raw_centered, dtype=float) / float(scale)
    off = np.zeros_like(x) if offset_extra is None else np.asarray(offset_extra, dtype=float)
    n_races = len(has_win_race)

    def obj(params: np.ndarray) -> tuple[float, np.ndarray]:
        beta = float(params[0])
        u = off + beta * x
        loss, grad_u = _softmax_nll_and_grad(u, race_codes, y, n_races, has_win_race)
        return loss, np.array([float(grad_u @ x)], dtype=float)

    res = minimize(obj, np.array([1.0], dtype=float), jac=True, method="L-BFGS-B", bounds=[(0.0, 20.0)])
    val = float(res.x[0])
    if not math.isfinite(val) or val <= 0.0:
        return 1.0
    return val


def fit_shrunk_conditional_logit(
    Z_centered: np.ndarray,
    race_codes: np.ndarray,
    y: np.ndarray,
    has_win_race: np.ndarray,
    offset_base: np.ndarray,
    w0: np.ndarray,
    lam: float,
    free_mask: np.ndarray | None = None,
    sd: np.ndarray | None = None,
) -> tuple[np.ndarray, float]:
    """向現行比重 w0 收縮嘅場內條件 logit：

        min_{θ}  mean_race_NLL(offset_base + Z @ w0 + (Z_free / sd_free) @ θ) + lam * ||θ||^2
        回傳 w = w0 + θ / sd（非 free 或零變異欄嚴格保持 w0）。
    """
    n_feat = Z_centered.shape[1]
    w0_arr = np.asarray(w0, dtype=float).copy()
    if sd is None:
        sd_safe, active = train_std(Z_centered)
    else:
        sd_arr = np.asarray(sd, dtype=float)
        active = np.isfinite(sd_arr) & (sd_arr > 1e-12)
        sd_safe = np.where(active, sd_arr, 1.0)
    mask = active if free_mask is None else (active & np.asarray(free_mask, dtype=bool))
    offset_eff = np.asarray(offset_base, dtype=float) + Z_centered @ w0_arr
    n_races = len(has_win_race)
    if not mask.any() or not has_win_race.any():
        loss0, _ = _softmax_nll_and_grad(offset_eff, race_codes, y, n_races, has_win_race)
        return w0_arr, float(loss0)
    Zf = Z_centered[:, mask] / sd_safe[mask]
    lam_f = float(lam)

    def obj(theta: np.ndarray) -> tuple[float, np.ndarray]:
        u = offset_eff + Zf @ theta
        loss, grad_u = _softmax_nll_and_grad(u, race_codes, y, n_races, has_win_race)
        reg = lam_f * float(theta @ theta)
        grad = Zf.T @ grad_u + 2.0 * lam_f * theta
        return float(loss + reg), grad

    res = minimize(obj, np.zeros(Zf.shape[1], dtype=float), jac=True, method="L-BFGS-B")
    theta = np.asarray(res.x, dtype=float)
    w = w0_arr.copy()
    w[mask] = w0_arr[mask] + theta / sd_safe[mask]
    return w, float(res.fun)


def _eval_nll(Z_centered: np.ndarray, race_codes: np.ndarray, y: np.ndarray,
              has_win_race: np.ndarray, offset_base: np.ndarray, w: np.ndarray) -> float:
    u = offset_base + Z_centered @ w
    loss, _ = _softmax_nll_and_grad(u, race_codes, y, len(has_win_race), has_win_race)
    return float(loss)


def _reindex_subset(race_codes: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """抽取子集後重編 race_codes 0..R-1，回傳 (sub_codes, unique_orig_indices)。"""
    sub = race_codes[mask]
    uniq, inv = np.unique(sub, return_inverse=True)
    return inv, uniq


def select_lambda_timeforward(
    Z_centered: np.ndarray,
    race_codes: np.ndarray,
    dates: np.ndarray,
    y: np.ndarray,
    has_win_race: np.ndarray,
    offset_base: np.ndarray,
    w0: np.ndarray,
    free_mask: np.ndarray | None = None,
    lambdas: Sequence[float] = DEFAULT_LAMBDAS,
    n_chunks: int = 3,
) -> tuple[float, dict[str, float]]:
    """訓練段內做時間前推 2 折（3 段：1→2、1+2→3）揀 λ；同分取較大（較保守）λ。

    如果賽日唔夠分 3 段，安全退返最大 λ（最接近現行比重 w0）。
    """
    lam_list = sorted((float(x) for x in lambdas))
    if not lam_list:
        raise ValueError("lambdas cannot be empty")
    uniq_days = np.sort(np.unique(dates))
    if len(uniq_days) < n_chunks:
        return lam_list[-1], {"fallback_insufficient_days": float(len(uniq_days))}
    chunks = [c for c in np.array_split(uniq_days, n_chunks) if len(c) > 0]
    if len(chunks) < 2:
        return lam_list[-1], {"fallback_insufficient_chunks": float(len(chunks))}
    splits = []
    for i in range(1, len(chunks)):
        tr_end = chunks[i][0]
        va_lo, va_hi = chunks[i][0], chunks[i][-1]
        tr_mask = dates < tr_end
        va_mask = (dates >= va_lo) & (dates <= va_hi)
        if not tr_mask.any() or not va_mask.any():
            continue
        tr_rc, tr_u = _reindex_subset(race_codes, tr_mask)
        va_rc, va_u = _reindex_subset(race_codes, va_mask)
        tr_hw = has_win_race[tr_u]
        va_hw = has_win_race[va_u]
        if not tr_hw.any() or not va_hw.any():
            continue
        sd_tr, _ = train_std(Z_centered[tr_mask])
        splits.append((tr_mask, tr_rc, tr_hw, va_mask, va_rc, va_hw, sd_tr))
    if not splits:
        return lam_list[-1], {"fallback_empty_splits": 1.0}
    scores: dict[float, float] = {}
    for lam in lam_list:
        losses = []
        for tr_mask, tr_rc, tr_hw, va_mask, va_rc, va_hw, sd_tr in splits:
            w, _ = fit_shrunk_conditional_logit(
                Z_centered[tr_mask], tr_rc, y[tr_mask], tr_hw,
                offset_base[tr_mask], w0, lam, free_mask=free_mask, sd=sd_tr,
            )
            losses.append(_eval_nll(Z_centered[va_mask], va_rc, y[va_mask], va_hw, offset_base[va_mask], w))
        scores[lam] = float(np.mean(losses))
    # 同分（1e-12 內）取較大 λ（最保守收縮）
    best_score = min(scores.values())
    best_lam = max(lam for lam, sc in scores.items() if sc <= best_score + 1e-12)
    return float(best_lam), {str(k): round(v, 8) for k, v in scores.items()}


def blend_delta_vectorized(
    raw: np.ndarray,
    prob: np.ndarray,
    race_codes: np.ndarray,
    a: float,
    b: float,
    beta0: float,
    clip: float = 1e-4,
) -> np.ndarray:
    """場內零和混合加減分，逐式對齊 blend_receipt.deltas／model_blend.deltas。

        u = a * raw / 10 + b * logit(clip(prob, clip, 1-clip))
        delta = 10 * u / beta0 - raw，再減全場均值。
    """
    r = np.asarray(raw, dtype=float)
    p = np.asarray(prob, dtype=float)
    if not (np.isfinite(r).all() and np.isfinite(p).all()):
        raise ValueError("blend input contains non-finite values")
    if (p < 0.0).any() or (p > 1.0).any():
        raise ValueError("blend probability outside [0, 1]")
    if not math.isfinite(beta0) or beta0 <= 0.0:
        raise ValueError("beta0 must be positive finite")
    u = float(a) * r / 10.0 + float(b) * logit_clip(p, clip)
    d = 10.0 * u / float(beta0) - r
    return center_within_race(d[:, None], race_codes)[:, 0]


def holm_adjust(p_values: dict[str, float]) -> dict[str, float]:
    """標準 Holm–Bonferroni step-down 校正（回傳 {name: p_adj}）。"""
    items = sorted(p_values.items(), key=lambda kv: float(kv[1]))
    m = len(items)
    out: dict[str, float] = {}
    running = 0.0
    for idx, (name, p) in enumerate(items):
        adj = min(1.0, float(p) * (m - idx))
        running = max(running, adj)
        out[name] = float(running)
    return out


def encode_races(race_ids: Iterable) -> tuple[np.ndarray, np.ndarray]:
    """將任意 race_id 序列編碼為 0..R-1；回傳 (unique_ids, codes)。"""
    arr = np.asarray(list(race_ids))
    uniq, codes = np.unique(arr, return_inverse=True)
    return uniq, codes
