#!/usr/bin/env python3
"""EXP-20270102-11：SpeedPro 能量差排名 arm。用法：arm.py TRAIN.jsonl TEST.jsonl --root <HK_Racing>（要 scipy）。"""
import argparse, json, math, sys
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO / "docs/experiments/patches"), str(REPO / ".agents/skills/shared_racing/scripts"),
                str(REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts")]
import hkjc_screen_speedpro as S
import market_ruler as M
from hkjc_racing_engine import model_blend as B


def load(path, root):
    races, skipped = S.load(Path(path), root, "", "")
    odds = M.hkjc_odds()
    full = {(r["meeting"], r["race"]): r for r in map(json.loads, Path(path).read_text().splitlines())}
    out, no_odds = [], 0
    for r in races:
        hs = [h for h in r["horses"] if h["pos"] > 0]
        d = np.array([np.nan if h["diff"] is None else h["diff"] for h in hs])
        ok = ~np.isnan(d)
        sd = d[ok].std() if ok.any() else 0
        z = np.where(ok, (d - d[ok].mean()) / sd, 0.0) if sd else np.zeros(len(hs))
        src = full[(r["meeting"], r["race"])]
        q = lookup(odds, src, hs)
        no_odds += q is None
        sealed = None
        f = root / r["meeting"] / B.FILE_NAME
        if f.is_file():
            x = (json.loads(f.read_text())["races"].get(str(r["race"])) or {}).get("horses") or {}
            if all(str(h["n"]) in x for h in hs):
                sealed = np.array([x[str(h["n"])]["p"] for h in hs])
        out.append(dict(day=src["date"], key=(r["meeting"], r["race"]), raw=np.array([h["raw"] / 10 for h in hs]), z=z,
                        q=q, p=sealed, pos=np.array([h["pos"] for h in hs]), n=[h["n"] for h in hs]))
    print(path, "場", len(out), "跳過", dict(skipped), "冇賠率", no_odds)
    return out


def lookup(odds, src, hs):
    """市場尺同一條規則：用（日期、場地、場次、名次）攞最終獨贏價；平頭或者欠價 → 成場唔入市場部分。"""
    venue = str(src.get("venue") or "").replace("AWT", "")
    got = [odds.get((src["date"], venue, int(src["race"]), h["pos"])) for h in hs]
    if any(not v or v <= 1 for v in got):
        return None
    q = 1 / np.array(got, float)
    return q / q.sum()


def losses(u, pos, k):
    """頭 k 位 PL 損失；平頭按次序當同名次（各自對剩餘馬群計，同名次唔互相剔除）。"""
    t = 0.0
    for i in [i for i in np.argsort(pos, kind="stable") if pos[i] <= k]:
        v = u[pos >= pos[i]]
        m = v.max()
        t += m + math.log(np.exp(v - m).sum()) - u[i]
    return t


def fit(rs, cols, k=3):
    f = lambda b: sum(losses(sum(c * r[x] for c, x in zip(b, cols)), r["pos"], k) for r in rs)
    return minimize(f, np.full(len(cols), 0.5), method="BFGS").x


def boot(rs, d, n=10000):
    days = sorted({r["day"] for r in rs}); ix = {x: i for i, x in enumerate(days)}
    s, c = np.zeros(len(days)), np.zeros(len(days))
    for r, v in zip(rs, d): s[ix[r["day"]]] += v; c[ix[r["day"]]] += 1
    g = np.random.default_rng(0).integers(0, len(days), (n, len(days)))
    b = s[g].sum(1) / c[g].sum(1)
    return f"{np.mean(d):+.5f} [{np.quantile(b, .025):+.5f}, {np.quantile(b, .975):+.5f}]"


def hits(rs, us):
    gold = good = 0
    for r, u in zip(rs, us):
        o = [r["pos"][i] for i in np.lexsort((r["n"], -u))]
        gold += set(o[:3]) <= {1, 2, 3}; good += o[0] <= 3 and o[1] <= 3
    return f"三隻全中 {gold}、頭兩揀都入位 {good}"


def compare(tr, te, base, name):
    for r in tr + te:
        r["lq"] = np.log(r["q"]) if r["q"] is not None else None
    tr, te = ([r for r in x if all(r[c] is not None for c in base)] for x in (tr, te))
    b0, b1 = fit(tr, base), fit(tr, base + ["z"])
    U = lambda b, cols: [sum(c * r[x] for c, x in zip(b, cols)) for r in te]
    u0, u1 = U(b0, base), U(b1, base + ["z"])
    print(f"\n== {name}：擬合 {len(tr)} 場、評估 {len(te)} 場；對照 {b0.round(4)} arm {b1.round(4)}")
    for k, t in ((3, "頭三 PL"), (1, "獨贏 nll")):
        d = [losses(a, r["pos"], k) - losses(b, r["pos"], k) for a, b, r in zip(u1, u0, te)]
        print(f"  Δ{t}", boot(te, d))
    print("  對照", hits(te, u0), "｜arm", hits(te, u1))
    return b0, b1


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("train"); ap.add_argument("test"); ap.add_argument("--root", type=Path, required=True)
    a = ap.parse_args(); tr, te = load(a.train, a.root), load(a.test, a.root)
    assert max(r["day"] for r in tr) < min(r["day"] for r in te)
    b0, b1 = compare(tr, te, ["raw"], "引擎（主）")
    compare(tr, te, ["raw", "lq"], "引擎＋市場（描述）")
    P = B.frozen(); lg = lambda p: np.log(np.clip(p, P["clip"], 1 - P["clip"]) / (1 - np.clip(p, P["clip"], 1 - P["clip"])))
    mx = [r for r in te if r["p"] is not None]
    if mx:
        u0 = [P["a"] * r["raw"] + P["b"] * lg(r["p"]) for r in mx]
        for s in (b1[1], b1[1] * P["a"] / b1[0]):
            u1 = [u + s * r["z"] for u, r in zip(u0, mx)]
            print(f"\n== 混合（描述）{len(mx)} 場 w={s:.4f}", [boot(mx, [losses(x, r["pos"], k) - losses(y, r["pos"], k) for x, y, r in zip(u1, u0, mx)]) for k in (3, 1)], hits(mx, u0), "→", hits(mx, u1))


if __name__ == "__main__":
    main()
