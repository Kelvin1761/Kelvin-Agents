#!/usr/bin/env python3
"""每日維度深入查（EXP-20261224-01）：Colab 上面跑嘅一份，一次一個維度。永遠唔改評分。

比較對象 = 現行混合排名分（引擎分＋新模型，逐季向前預測）；問「知道混合分之後，呢個維度仲有冇剩餘資訊」。
第一條（比重）對混合分；二至四條對「混合分＋比重」，其中分場地再加埋賽事條件、互相影響再加埋兩邊本身嘅作用（連曲線）做對照，
咁先唔會將對方自己嘅作用當成互相影響；第五條（未用資料）比較同一個樹模型加原始資料前後。
每條只問自己嗰樣嘢，免得一個訊號令幾條一齊過關。
場內平均用全部出賽馬；未完成嘅馬 y 係空，唔訓練亦唔計分。
五條問題預先寫死；時間向前 6 折；賽日聚類標準誤；另將維度資料喺同場馬之間打亂做假訊號對照。
用法：dimension_deep_remote.py <維度> <輸入資料夾> <輸出 json> [對照次數]；冇參數 = Colab（JOB_DIMENSION 由派工寫入檔頭）。
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

NULLS = 200
MIN_ROWS = 2000
PAST = range(1, 7)
past = lambda *names: [f'x_l{i}_{n}' for n in names for i in PAST]  # noqa: E731
# 維度 → (引擎底層分, 未直接入維度嘅原始資料)
DIMS = {
    'race_shape': (['f_draw_score', 'f_race_shape_context_score'], ['x_draw', 'x_field', 'x_dist', 'x_hv', 'x_awt', *past('draw', 'pos')]),
    'stability': (['f_form_score', 'f_consistency_score', 'f_margin_trend_score'], ['x_n_past', *past('pos', 'lbw')]),
    'form_line': (['f_formline_strength_score'], ['x_cls', *past('cls', 'pos')]),
    'class_advantage': (['f_class_score', 'f_weight_score'], ['x_rating', 'x_wt', 'x_cls', *past('rating', 'wt', 'cls')]),
    'horse_health': (['f_risk_score'], ['x_days', 'x_n_past']),
    'distance_fit': (['f_distance_score', 'f_same_distance_signal_score'], ['x_dist', 'x_same_n', 'x_same_pos', *past('ddist', 'pos')]),
    'sectional': (['f_speed_score'], ['x_dist', 'x_hv', 'x_awt', *past('lbw')]),
    'trainer_signal': (['f_jockey_score', 'f_trainer_score'], ['x_days', 'x_n_past', 'x_cls', 'x_dist', 'x_l1_cls', 'x_l1_ddist', 'x_l1_same_surf']),
}
LGB = dict(objective='binary', learning_rate=.03, num_leaves=8, min_data_in_leaf=200, lambda_l2=10, bagging_fraction=.8,
           bagging_freq=1, verbosity=-1, seed=20261224, deterministic=True, force_row_wise=True)


def fit(X, y, ridge, steps=50):
    b = np.zeros(X.shape[1])
    for _ in range(steps):
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))
        step = np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X + np.diag(ridge), X.T @ (y - p) - ridge * b)
        b += step
        if np.abs(step).max() < 1e-7:
            break
    return b


def losses(y, z):
    return np.logaddexp(0, z) - y * z


def folds_of(day):
    first, last = int(day.max() * .4) + 1, day.max() + 1
    edge = np.linspace(first, last, 7).round().astype(int)
    return [(day < a, (day >= a) & (day < b)) for a, b in zip(edge[:-1], edge[1:])]


def linear(y, B, Z, folds):
    """候選 = 混合分校準 + 維度欄；標準化只用訓練段；ridge 只縮新加嗰部分。"""
    out = np.full(len(y), np.nan)
    for tr, te in folds:
        mu, sd = Z[tr].mean(0), Z[tr].std(0)
        q = (Z - mu) / np.where(sd > 1e-9, sd, 1.)
        X = np.column_stack([B, q])
        out[te] = X[te] @ fit(X[tr], y[tr], np.r_[np.full(B.shape[1], 1e-6), np.full(Z.shape[1], 10.)])
    return out


def trees(y, X, Z, folds):
    """由「混合分＋比重」起步，再畀樹睇原始資料。"""
    import lightgbm as lgb
    out = np.full(len(y), np.nan)
    for tr, te in folds:
        mu, sd = X[tr].mean(0), X[tr].std(0)
        q = np.column_stack([np.ones(len(X)), (X - mu) / np.where(sd > 1e-9, sd, 1.)])
        b = fit(q[tr], y[tr], np.r_[np.full(q.shape[1] - 1, 1e-6), 10.])
        m = lgb.train(LGB, lgb.Dataset(Z[tr], y[tr], init_score=q[tr] @ b), 150)
        out[te] = q[te] @ b + m.predict(Z[te], raw_score=True)
    return out


def summary(delta, day):
    g = pd.DataFrame(dict(d=day, x=delta)).groupby('d').x.agg(['sum', 'size']).to_numpy()
    m, k = delta.mean(), len(g)
    return float(m), float(np.sqrt(((g[:, 0] - m * g[:, 1]) ** 2).sum() * k / (k - 1)) / len(delta))


def inside(v, unit):
    """同場減平均：只留場內差別。"""
    return v - (np.bincount(unit, v) / np.bincount(unit))[unit]


def columns(name, own, raw, d, unit):
    """五條問題各自嘅新加欄。own = 該維度分＋底層分；d = 唔打亂嘅賽事條件同其他維度。"""
    m = own[:, 0]
    if name == 'weight':
        return inside(m, unit)[:, None]
    if name == 'shape':
        cols = [inside(m, unit)]
        for v in own[:, 1:].T:
            knots = np.unique(np.quantile(v[d['early']], [.2, .4, .6, .8]))
            cols += [inside(v, unit), *(inside(np.maximum(v - k, 0), unit) for k in knots[:-1])]
        return np.column_stack(cols)
    if name in ALONE:                                                    # 頭幾欄 = 對照，之後先係相乘欄
        c, alone = inside(m, unit), d[ALONE[name]]
        if name == 'interaction':                                        # 對照連自己同對方嘅曲線都包埋，免得「太高太低都差」當成互相影響
            bend = np.column_stack([inside(np.maximum(v - k, 0), unit) for v in (m, *d['raw_others'].T) for k in np.unique(np.quantile(v[d['early']], [.2, .5, .8]))])
            alone, pair = np.column_stack([alone, bend]), alone
        both = c[:, None] * d['ctx'] if name == 'venue' else np.column_stack([inside(c * v, unit) for v in pair.T])
        return np.column_stack([c, alone, both]), 1 + alone.shape[1]
    return np.column_stack([own, *(inside(v, unit) for v in own.T), raw])


ALONE = dict(venue='ctx', interaction='others')
QUESTIONS = ('weight', 'shape', 'venue', 'interaction', 'unused')


def run(dim, table, nulls=NULLS):
    from scipy.stats import norm
    leaves, raws = DIMS[dim]
    y, unit = table.y.to_numpy(float), pd.factorize(table.unit)[0]
    day = table.date.rank(method='dense').astype(int).to_numpy() - 1
    if len(table) < MIN_ROWS or table[['b1', 'b2', f'm_{dim}']].isna().any().any():
        raise ValueError('表太細或者主要欄有缺值')
    B = np.column_stack([np.ones(len(y)), table.b1, table.b2])
    ran = np.isfinite(y)
    folds = [(tr & ran, te & ran) for tr, te in folds_of(day)]
    base_fits = [fit(B[tr], y[tr], np.full(3, 1e-6)) for tr, _ in folds]
    z0 = np.full(len(y), np.nan)
    for (_, te), b in zip(folds, base_fits):
        z0[te] = B[te] @ b
    ok, early = np.isfinite(z0), day < day[folds[0][1]].min()
    own = table[[f'm_{dim}', *leaves]].astype(float)
    coverage = {c: dict(fill=float(own[c].notna().mean()), neutral=float((own[c] == 60).mean()), sd=float(own[c].std())) for c in own}
    own = own.fillna(own[early].median()).fillna(60.).to_numpy()
    if own[:, 0].std() < 1e-9:
        raise ValueError('維度分係常數，冇嘢可以查')
    raw = table[raws].to_numpy(float)
    varied = table[raws].groupby(unit).nunique().gt(1).any(axis=1).mean()
    if varied < .9:                                                      # 場內個個一樣，打亂對照就冇作用
        raise ValueError('原始資料場內冇差異，第五條查唔到')
    scale = lambda v: (v - v[early].mean(0)) / np.where(v[early].std(0) > 1e-9, v[early].std(0), 1.)  # noqa: E731 - 只用最早訓練段定單位
    others = table[[f'm_{k}' for k in DIMS if k != dim]].fillna(60.).to_numpy(float)
    d = dict(early=early, ctx=scale(table[['x_hv', 'x_awt', 'x_dist']].to_numpy(float)),
             others=scale(np.column_stack([inside(v, unit) for v in others.T])), raw_others=scale(others))

    linear_names = [q for q in QUESTIONS if q != 'unused']
    weight = columns('weight', own, raw, d, unit)
    start = np.column_stack([B[:, 1:], weight])
    tree_own = losses(y[ok], trees(y, start, columns('unused', own, raw[:, :0], d, unit), folds)[ok]) if 'unused' in QUESTIONS else None

    def scores(perm):
        o, w = own[perm], weight if perm is every else columns('weight', own[perm], raw, d, unit)
        zw, out = linear(y, B, w, folds), {}
        for name in linear_names:
            if name in ALONE:
                Z, keep = columns(name, o, raw, d, unit)
                new, old = linear(y, B, Z, folds), linear(y, B, Z[:, :keep], folds)
            else:
                new, old = (zw, z0) if name == 'weight' else (linear(y, B, columns(name, o, raw, d, unit), folds), zw)
            out[name] = losses(y[ok], new[ok]) - losses(y[ok], old[ok])
        if tree_own is not None:                                         # 對照只打亂原始資料，維度分照舊
            out['unused'] = losses(y[ok], trees(y, start, columns('unused', own, raw[perm], d, unit), folds)[ok]) - tree_own
        return out

    every = np.arange(len(y))
    real, fake = scores(every), {name: [] for name in QUESTIONS}
    order = np.argsort(unit, kind='stable')
    for i in range(nulls):
        rng = np.random.default_rng([20261224, i])
        perm = np.empty(len(y), int)
        perm[order] = np.lexsort((rng.random(len(y)), unit))
        for name, v in scores(perm).items():
            fake[name].append(v.mean())
    checks = {}
    for name in QUESTIONS:
        mean, se = summary(real[name], day[ok])
        checks[name] = dict(delta=mean, se=se, lo=mean - 1.96 * se, hi=mean + 1.96 * se, p=float(norm.cdf(mean / se)), detectable=-4 * se,
                            fake_better=float((1 + sum(f <= mean for f in fake[name])) / (1 + nulls)))
        print(dim, name, {k: round(v, 6) for k, v in checks[name].items()}, flush=True)
    m, p0 = own[:, 0], 1 / (1 + np.exp(-z0))
    cut = np.unique(np.quantile(m[early], [.2, .4, .6, .8]))
    group = np.searchsorted(cut, m, side='right')
    bins = [dict(n=int(q.sum()), predicted=float(p0[q].mean()), actual=float(y[q].mean())) for g in range(len(cut) + 1) if (q := ok & (group == g)).any()]
    return dict(dimension=dim, rows=int(ok.sum()), days=len(set(day[ok])), date_from=str(table.date[ok].min()), date_to=str(table.date[ok].max()),
                nulls=nulls, checks=checks, bins=bins, coverage=coverage)


def main(argv):
    dim, folder, out = (argv[0], Path(argv[1]), Path(argv[2])) if argv else (globals()['JOB_DIMENSION'], Path('/content'), Path('/content/dimension.json'))
    files = sorted(folder.glob('hkjc.*.csv.gz'))
    if not files:
        raise FileNotFoundError('搵唔到輸入表')
    table = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    out.write_text(json.dumps(run(dim, table, int(argv[3]) if len(argv) > 3 else NULLS), ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__':
    main(sys.argv[1:] if len(sys.argv) >= 4 else [])
