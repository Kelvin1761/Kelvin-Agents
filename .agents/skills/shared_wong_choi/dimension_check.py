#!/usr/bin/env python3
"""HKJC 全部入分維度體檢：每個維度有冇用、比重偏輕定偏重、三個場地使唔使分開（EXP-20261223-01）。

只做診斷，永遠唔改評分。輸入係修正後回放 dump（每匹 raw／m／f），只准 dev 期。
比重試算用 raw + (k−1)·w·(m−60)，即係假設其他調整唔變；要改分之前一定要用引擎重跑核實。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

SKILLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SKILLS / 'hkjc_racing/hkjc_wong_choi_auto/scripts'), str(SKILLS / 'hkjc_racing/hkjc_reflector/scripts')]

START, END = '2020-09-01', '2024-07-31'
VENUES = ('沙田草地', '跑馬地', '泥地')
VERSION = 'dimension-check-v2'
FDR = .05
SEED, BOOT = 20261223, 500


def output_path(control: Path) -> Path:
    return Path(control) / 'learning/dimension_checks/hkjc.json'


def latest(control: Path) -> dict | None:
    try:
        d = json.loads(output_path(control).read_text(encoding='utf-8'))
        return d if d.get('version') == VERSION else None
    except (OSError, ValueError, AttributeError):
        return None


def read_dump(path):
    blob = Path(path).read_bytes()
    races = [json.loads(line) for line in blob.splitlines() if line.strip()]
    if not races or any(not START <= r['date'] <= END for r in races):
        raise ValueError('dump 有 dev 期以外嘅賽事，拒絕')
    return races, hashlib.sha256(blob).hexdigest()


def fit(X, y, w=None, start=None, ridge=1e-6, steps=50):
    """Newton logistic；w = 每行權重（賽日重抽用），ridge 只為數值穩定。"""
    b = np.zeros(X.shape[1]) if start is None else start.copy()
    w = np.ones(len(y)) if w is None else w
    eye = np.eye(X.shape[1]) * ridge
    for _ in range(steps):
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))
        step = np.linalg.solve(X.T @ (X * (w * p * (1 - p))[:, None]) + eye, X.T @ (w * (y - p)) - ridge * b)
        b += step
        if np.abs(step).max() < 1e-8:
            break
    return b


def multipliers(X, base, y, day, venue):
    """全部維度一齊擬合：係數 ÷ 現行總分尺度。賽日整組重抽，分子、分母、三個場地每次一齊重新擬合。"""
    masks = [np.ones(len(y), bool)] + [venue == v for v in range(3)]
    data = [(X[k], base[k], y[k], day[k]) for k in masks]
    full = [(fit(a, c), fit(b, c)) for a, b, c, _ in data]
    est = np.array([f[3:] / g[2] for f, g in full])
    rng, n = np.random.default_rng(SEED), day.max() + 1
    boot = np.empty((BOOT, *est.shape))
    for i in range(BOOT):
        w = np.bincount(rng.integers(0, n, n), minlength=n).astype(float)
        for m, ((a, b, c, d), (f, g)) in enumerate(zip(data, full)):
            boot[i, m] = fit(a, c, w[d], f, steps=6)[3:] / fit(b, c, w[d], g, steps=6)[2]
    return est, boot


def loss(X, y, b):
    z = X @ b
    return np.logaddexp(0, z) - y * z


def forward(design0, design1, y, season):
    """逐季向前：只用之前季擬合；回傳每匹候選減原式嘅 log-loss（負數＝好）。"""
    out = np.full(len(y), np.nan)
    for s in sorted(set(season))[1:]:
        tr, te = season < s, season == s
        out[te] = loss(design1[te], y[te], fit(design1[tr], y[tr])) - loss(design0[te], y[te], fit(design0[tr], y[tr]))
    return out


def summary(delta, day, season):
    ok = np.isfinite(delta)
    d, g = delta[ok], day[ok]
    n = np.bincount(g, minlength=day.max() + 1)
    s = np.bincount(g, weights=d, minlength=day.max() + 1)
    keep = n > 0
    mean = d.mean()
    k = keep.sum()
    se = float(np.sqrt(((s[keep] - mean * n[keep]) ** 2).sum() * k / (k - 1)) / len(d))
    return dict(delta=float(mean), lo=float(mean - 1.96 * se), hi=float(mean + 1.96 * se), p=pval(mean / se if se else 0.),
                seasons={int(q): float(delta[ok & (season == q)].mean()) for q in sorted(set(season[ok]))})


def pval(z):
    from scipy.stats import norm
    return float(2 * norm.sf(abs(z)))


def bh(items):
    """Benjamini–Hochberg；就地寫 q 同 passes。"""
    order = sorted(items, key=lambda x: x['p'])
    q = 1.
    for i in range(len(order) - 1, -1, -1):
        q = min(q, order[i]['p'] * len(order) / (i + 1))
        order[i]['q'], order[i]['passes'] = q, bool(q < FDR)


def table(races, dims, weights, debut_weights):
    import hkjc_replay_compare_v5 as ruler
    leaves = list(dict.fromkeys(n for d in dims for n, w in d.leaves + tuple(d.debut_leaves or ()) if w))
    rows, eff, leaf = [], [], []
    for r in races:
        hs = [h for h in r['horses'] if h.get('pos')]       # 同判決尺：未完成／退出唔計
        if sum(h['pos'] <= 3 for h in hs) < 3:
            continue
        raw = np.array([h['raw'] for h in hs], float)
        e = np.array([[(debut_weights if h.get('debut') else weights).get(d.key, 0.) * (h['m'].get(d.key, 60.) - 60) for d in dims] for h in hs])
        v = 2 if r['awt'] else 0 if r['venue'] == '沙田' else 1
        for h, x, ee in zip(hs, raw - raw.mean(), e - e.mean(0)):
            rows.append((r['date'], ruler.season(r['date']), v, x, ruler.field_logit(len(hs)), h['pos'] <= 3))
            eff.append(ee)
            leaf.append([h['f'].get(n, np.nan) for n in leaves])
    date, season, venue, x, field, y = map(np.array, zip(*rows))
    _, day = np.unique(date, return_inverse=True)
    return dict(day=day, season=season, venue=venue, x=x, field=field, y=y.astype(float), eff=np.array(eff), leaf=np.array(leaf, float), leaves=leaves)


def basis(v, season, first):
    """分段線性；分界只用第一季（永遠早過所有測試季）。"""
    ref = v[season == first]
    knots = np.unique(np.quantile(ref, [.2, .4, .6, .8]))
    sd = ref.std() or 1.
    return np.column_stack([(v - ref.mean()) / sd] + [np.maximum(v - k, 0) / sd for k in knots[:-1]])


def analyse(t, dims):
    one = np.ones(len(t['y']))
    base = np.column_stack([one, t['field'], t['x']])
    y, day, season = t['y'], t['day'], t['season']
    live = [i for i in range(len(dims)) if t['eff'][:, i].std() > 1e-9]
    E = t['eff'][:, live]
    # 維度之間相關（狀態對總分 0.87），所以全部維度一齊擬合；倍率＝自己係數 ÷ 現行總分嘅整體尺度，
    # 1 即係「同現行總分平均一樣值錢」。其餘調整（overlays）做獨立控制項。
    X = np.column_stack([one, t['field'], t['x'] - E.sum(1), E])
    est, boot = multipliers(X, base, y, day, t['venue'])
    sd = boot.std(0, ddof=1)
    out = []
    for i, d in enumerate(dims):
        row = dict(key=d.key, label=d.label, leaves=[n for n, w in d.leaves + tuple(d.debut_leaves or ()) if w])
        out.append(row)
        if i not in live:
            row['status'] = 'no_data'
            continue
        j = live.index(i)
        e = E[:, j]
        row['status'] = 'ok'
        row['removal'] = summary(forward(base, np.column_stack([one, t['field'], t['x'] - e]), y, season), day, season)
        k, se = float(est[0, j]), float(sd[0, j])
        row['multiplier'] = dict(best=k, lo=k - 1.96 * se, hi=k + 1.96 * se, p=pval((k - 1) / se))
        row['forward'] = summary(forward(base, np.column_stack([base, e]), y, season), day, season)
        A = np.array([[1, -1, 0], [1, 0, -1]])
        gap = A @ est[1:, j]
        wald = float(gap @ np.linalg.solve(A @ np.cov(boot[:, 1:, j].T) @ A.T, gap))
        turf = boot[:, 2, j] - boot[:, 1, j]
        diff, dse = float(est[2, j] - est[1, j]), float(turf.std(ddof=1))
        from scipy.stats import chi2
        row['venue'] = dict(p=float(chi2.sf(wald, 2)), hv_minus_st=dict(best=diff, lo=diff - 1.96 * dse, hi=diff + 1.96 * dse),
                            best={VENUES[v]: dict(best=float(est[v + 1, j]), lo=float(est[v + 1, j] - 1.96 * sd[v + 1, j]), hi=float(est[v + 1, j] + 1.96 * sd[v + 1, j])) for v in range(3)})
    leaves = []
    for j, name in enumerate(t['leaves']):
        v = t['leaf'][:, j]
        ok = np.isfinite(v)
        row = dict(leaf=name, coverage=float(ok.mean()), neutral=float((v[ok] == 60).mean()) if ok.any() else None,
                   sd={int(s): float(v[ok & (season == s)].std()) for s in sorted(set(season)) if (ok & (season == s)).any()})
        leaves.append(row)
        if ok.mean() < .5 or min(row['sd'].values()) < 1e-9:
            row['status'] = 'no_data'
            continue
        row['status'] = 'ok'
        v = np.where(ok, v, np.nanmean(v[season == season.min()]))
        row['shape'] = summary(forward(base, np.column_stack([base, basis(v, season, season.min())]), y, season), day, season)
    good = [r for r in out if r['status'] == 'ok']
    for pick in (lambda r: r['removal'], lambda r: r['multiplier'], lambda r: r['forward'], lambda r: r['venue']):
        bh([pick(r) for r in good])
    bh([r['shape'] for r in leaves if r['status'] == 'ok'])
    for r in out:
        r['conclusion'] = conclude(r)
    for r in leaves:
        if r['status'] == 'ok':
            r['shape']['improves'] = bool(r['shape']['passes'] and r['shape']['delta'] < 0)
    return out, leaves


def conclude(r):
    if r['status'] != 'ok':
        return '呢批舊賽事冇呢項資料，查唔到'
    rm, m, v = r['removal'], r['multiplier'], r['venue']
    use = '有用' if rm['passes'] and rm['delta'] > 0 else '拎走反而好啲' if rm['passes'] else '未證實有用'
    f = r['forward']
    weight = '未有足夠證據判斷比重偏差'
    if m['passes']:
        weight = f"比重可能{'偏輕' if m['best'] > 1 else '偏重'}" + ('' if f['passes'] and f['delta'] < 0 else '，但向前測試未證實有改善')
    place = '；三個場地需要嘅比重可能唔同' if v['passes'] else ''
    return f'{use}；{weight}{place}'


def run(dump, control):
    from hkjc_racing_engine import dimensions, scoring
    races, sha = read_dump(dump)
    weights = {**scoring.MATRIX_WEIGHTS, **scoring.CENTRED_MATRIX_WEIGHTS}
    code = hashlib.sha256(b''.join(Path(p).read_bytes() for p in (__file__, dimensions.__file__, scoring.__file__))).hexdigest()
    old = latest(control)
    if old and old['dump_sha256'] == sha and old['code_sha256'] == code:
        return old
    dims = [d for d in dimensions.DIMENSIONS if weights.get(d.key) or scoring.DEBUT_MATRIX_WEIGHTS.get(d.key)]
    t = table(races, dims, weights, scoring.DEBUT_MATRIX_WEIGHTS)
    rows, leaves = analyse(t, dims)
    out = dict(version=VERSION, domain='hkjc', generated_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), exploratory=True,
               dump_sha256=sha, code_sha256=code, date_from=races[0]['date'], date_to=races[-1]['date'], races=len(races), horses=len(t['y']),
               dimensions=rows, leaves=leaves)
    dest = output_path(control)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f'.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    os.replace(tmp, dest)
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dump', required=True)
    ap.add_argument('--control', required=True)
    a = ap.parse_args()
    o = run(a.dump, a.control)
    for r in o['dimensions']:
        print(r['label'], '|', r['conclusion'])
        if r['status'] == 'ok':
            m = r['multiplier']
            print(f"   拎走 {r['removal']['delta']:+.5f} q={r['removal']['q']:.3g} | 倍率 {m['best']:.2f} [{m['lo']:.2f},{m['hi']:.2f}] q={m['q']:.3g} 向前 {r['forward']['delta']:+.5f} [{r['forward']['lo']:+.5f},{r['forward']['hi']:+.5f}] q={r['forward']['q']:.3g} | 場地 q={r['venue']['q']:.3g}",
                  {k: f"{v['best']:.2f}±{v['hi'] - v['best']:.2f}" for k, v in r['venue']['best'].items()})
    for r in o['leaves']:
        s = r.get('shape')
        print(f"{r['leaf']:30s} 中性 {r['neutral'] if r['neutral'] is None else round(r['neutral'], 3)}", f"{s['delta']:+.5f} [{s['lo']:+.5f},{s['hi']:+.5f}] q={s['q']:.3g} {s['seasons']}" if s else r['status'])
