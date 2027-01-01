#!/usr/bin/env python3
"""EXP-20270102-11：SpeedPro 能量差排名 arm。要 scipy。

首次判決：arm.py TRAIN.jsonl TEST.jsonl --root <HK_Racing>
混合排名 forward（幅度凍結 BLEND_W，唔重新擬合）：arm.py --blend-forward FORWARD.jsonl --root <HK_Racing>"""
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


BLEND_W = 0.0558   # EXP-20270102-11 凍結：w·a_混合／a_引擎，只由 79 場擬合
FORWARD_SINCE = "2027-01-02"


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
        sealed, trial = blend_inputs(root / r["meeting"], r["race"], hs)
        out.append(dict(day=src["date"], key=(r["meeting"], r["race"]), raw=np.array([h["raw"] / 10 for h in hs]), z=z,
                        q=q, p=sealed, t=trial, pos=np.array([h["pos"] for h in hs]), n=[h["n"] for h in hs]))
    print(path, "場", len(out), "跳過", dict(skipped), "冇賠率", no_odds)
    return out


def blend_inputs(folder, race, hs):
    """正式守門（封印、時間、名單、指紋）過到先有混合機率；同時攞試閘加減分。"""
    found = sorted(folder.glob(f"*Race_{race}_Logic.json"))
    if not found or not (folder / B.FILE_NAME).is_file():
        return None, None
    logic = json.loads(found[0].read_text())
    scored = {k: h for k, h in logic["horses"].items() if isinstance(h, dict)}
    try:
        p = B._load(folder, logic.get("race_analysis") or logic.get("race_context") or {}, scored)
    except (ValueError, KeyError, TypeError) as exc:
        print("  混合唔合格", folder.name, race, exc)
        return None, None
    return (np.array([p[str(h["n"])] for h in hs]),
            np.array([float(scored[str(h["n"])]["python_auto"].get("trial_score_delta") or 0) / 10 for h in hs]))


def lookup(odds, src, hs):
    """市場尺同一條規則：用（日期、場地、場次、名次）攞最終獨贏價；平頭或者欠價 → 成場唔入市場部分。"""
    venue = str(src.get("venue") or "").replace("AWT", "")
    got = [odds.get((src["date"], venue, int(src["race"]), h["pos"])) for h in hs]
    if any(not v or v <= 1 for v in got):
        return None
    q = 1 / np.array(got, float)
    return q / q.sum()


def losses(u, pos, k):
    """頭 k 位 PL 損失；平頭係近似處理（各自對同一分母計）；158 場有 3 場。"""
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
        gold += {x for x in r["pos"] if x <= 3} <= set(o[:4]) and sum(x <= 3 for x in o[:4]) >= 3; good += o[0] <= 3 and o[1] <= 3
    return f"Gold（頭三全入模型頭四）{gold}、頭兩揀都入位 {good}"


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


def blend(rs, w):
    """正式混合排名 ＋ w·z。試閘足額加返（同 model_blend.apply）：a·(raw−t)＋b·logit(p)＋β0·t。"""
    P = B.frozen()
    mx = [r for r in rs if r["p"] is not None]
    if not mx:
        return print("\n== 混合：冇合資格場次")
    lg = lambda p: np.log(np.clip(p, P["clip"], 1 - P["clip"]) / (1 - np.clip(p, P["clip"], 1 - P["clip"])))
    u0 = [P["a"] * (r["raw"] - r["t"]) + P["b"] * lg(r["p"]) + P["beta0"] * r["t"] for r in mx]
    u1 = [u + w * r["z"] for u, r in zip(u0, mx)]
    print(f"\n== 混合 ＋ 能量差 w={w:.4f}：{len(mx)} 場、{len({r['day'] for r in mx})} 日")
    for k, t in ((3, "頭三 PL"), (1, "獨贏 nll")):
        print(f"  Δ{t}", boot(mx, [losses(x, r["pos"], k) - losses(y, r["pos"], k) for x, y, r in zip(u1, u0, mx)]))
    print("  對照", hits(mx, u0), "｜arm", hits(mx, u1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*"); ap.add_argument("--blend-forward"); ap.add_argument("--root", type=Path, required=True)
    a = ap.parse_args()
    if a.blend_forward:
        return blend([r for r in load(a.blend_forward, a.root) if r["day"] >= FORWARD_SINCE], BLEND_W)
    tr, te = (load(f, a.root) for f in a.files)
    assert max(r["day"] for r in tr) < min(r["day"] for r in te)
    _, b1 = compare(tr, te, ["raw"], "引擎（主）")
    compare(tr, te, ["raw", "lq"], "引擎＋市場（描述）")
    for w in (b1[1], b1[1] * B.frozen()["a"] / b1[0]):
        blend(te, w)


if __name__ == "__main__":
    main()
