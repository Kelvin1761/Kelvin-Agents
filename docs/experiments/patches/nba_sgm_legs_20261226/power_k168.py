"""K168 功效：全部假賽果。power_k168.py [--structure 結構檔] [--seeds 1000] [--jobs 4]

結構檔由 `structure()` 出：只有單嘅形狀、報價狀態同作廢率，冇命中、冇賺蝕。冇畀就用下面嘅假設值，**唔可以攞嚟定 N**。
"""
import argparse
import json
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from scipy.special import ndtri

import k168

ASSUMED = {"games_per_day": 7.0, "pair_rate": .6, "shared_legs": [.08, .22, .30, .40], "void_rate": .02,
           "leg_p_mean": .78, "leg_p_sd": .05, "margin": .90, "same_game_rho": .05}
EFFECTS, SIZES = (0.0, .03, .05, .10), (200, 400, 800, 1600)


def structure(freeze, rows, margin):
    """本機量度用。margin = 真 SGM 價 × 模型全中機率嘅平均，要另外由已問價紀錄量；唔讀命中結果。"""
    games = [{"date": r["seal"]["date"], "t": r["seal"]["tickets"],
              "ok": {a: k168.first_quote(r["seal"], r["quotes"], r["seal"]["tickets"][a])[0] == "ok" for a in ("current", "new")},
              "void": [v == "void" for v in ((r["result"] or {}).get("outcomes") or {}).values()]} for r in rows]
    pairs = [g for g in games if all(g["ok"].values())]
    if not pairs:
        raise k168.K168Error("冇雙邊真報價，量唔到結構")
    shared = np.bincount([len({x["key"] for x in g["t"]["current"]["legs"]} & {x["key"] for x in g["t"]["new"]["legs"]}) for g in pairs], minlength=4)
    p = [x["p"] for g in pairs for a in ("current", "new") for x in g["t"][a]["legs"]]
    void = [v for g in games for v in g["void"]]
    return {**ASSUMED, "games_per_day": len(games) / len({g["date"] for g in games}), "pair_rate": len(pairs) / len(games),
            "shared_legs": (shared / shared.sum()).tolist(), "void_rate": float(np.mean(void)) if void else ASSUMED["void_rate"],
            "leg_p_mean": float(np.mean(p)), "leg_p_sd": float(np.std(p)), "margin": margin}


def pairs(s, effect, n, rng):
    """n 對單嘅 B−A 普通回報。effect = 全部配對（連同單）嘅平均真差，所以換咗嗰啲要好得更多。"""
    shared = rng.choice(4, n, p=s["shared_legs"])
    changed = 1 - s["shared_legs"][3]
    changed *= (1 - s["void_rate"]) ** 3                     # 作廢嗰啲 B 單攞唔到改善
    p = np.clip(rng.normal(s["leg_p_mean"], s["leg_p_sd"], (n, 6)), .55, .92)
    uses_b = np.arange(3)[None] >= shared[:, None]              # B 第 j 腳係咪自己嗰隻
    pa, pb = p[:, :3], np.where(uses_b, p[:, 3:], p[:, :3])
    price_a = np.maximum(s["margin"] / pa.prod(1), k168.MIN_SGM_PRICE)
    price_b = np.where(shared == 3, price_a, np.maximum(s["margin"] / pb.prod(1), k168.MIN_SGM_PRICE))
    target = pb.prod(1) + np.where(shared == 3, 0, (effect / changed if changed else 0) / price_b)
    # 兩邊底價都畀 2 倍封底時 EV 唔同：先拉返 B 同 A 一樣，再加 effect
    target += np.where(shared == 3, 0, (price_a * pa.prod(1) - price_b * pb.prod(1)) / price_b)
    own = np.maximum(uses_b.sum(1), 1)
    true_b = np.where(uses_b, np.clip(pb * (target / pb.prod(1))[:, None] ** (1 / own)[:, None], .01, .995), pb)
    rho = s["same_game_rho"]
    z = np.sqrt(rho) * rng.standard_normal((n, 1)) + np.sqrt(1 - rho) * rng.standard_normal((n, 6))
    void = rng.random((n, 6)) < s["void_rate"]
    hit_a = z[:, :3] < ndtri(pa)
    hit_b = np.where(uses_b, z[:, 3:] < ndtri(true_b), hit_a)
    void_b = np.where(uses_b, void[:, 3:], void[:, :3])
    a = np.where(void[:, :3].any(1), 0, np.where(hit_a.all(1), price_a, 0) - 1)
    b = np.where(void_b.any(1), 0, np.where(hit_b.all(1), price_b, 0) - 1)
    return b - a


@lru_cache(maxsize=64)
def _weights(days):
    return k168.day_weights(days)


def one(job):
    s, effect, size, seed = job
    rng, counts = np.random.default_rng([seed, size, int(effect * 1000)]), []
    while sum(counts) < size or sum(c > 0 for c in counts) < k168.MIN_DAYS:
        counts.append(rng.binomial(max(1, rng.poisson(s["games_per_day"])), s["pair_rate"]))
    day = np.repeat(np.arange(len(counts)), counts)
    d = pairs(s, effect, len(day), rng)
    r = k168.bootstrap(day, d, weights=_weights(len(np.unique(day))))
    return r["ci95"][0] > 0, r["ci95"][1] < 0, r["mean"], len(day), len(counts)


def run(s, seeds=1000, jobs=4, effects=EFFECTS, sizes=SIZES):
    out = []
    with Pool(jobs) as pool:
        for size in sizes:
            for effect in effects:
                r = np.array(pool.map(one, [(s, effect, size, i) for i in range(seeds)], chunksize=20), float).mean(0)
                out.append({"pairs_rule": size, "effect": effect, "says_new": round(r[0], 3), "says_current": round(r[1], 3),
                            "mean_diff": round(r[2], 4), "pairs": round(r[3]), "calendar_days": round(r[4])})
                print(json.dumps(out[-1]), flush=True)
    return out


def choose_n(table, effect, power=.8):
    """達到 80% 嘅最小樣本；最大樣本都低過 50% = 唔好開；中間 = 未夠，唔可以自己當過關。"""
    rows = sorted((r for r in table if r["effect"] == effect), key=lambda r: r["pairs_rule"])
    good = [r for r in rows if r["says_new"] >= power]
    if good:
        return {"n_pairs": good[0]["pairs_rule"], "advice": "可以登記"}
    return {"n_pairs": None, "advice": "唔好開" if rows[-1]["says_new"] < .5 else "未達 80%，要更大樣本或者改計劃"}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--structure")
    ap.add_argument("--seeds", type=int, default=1000)
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    if args.seeds < 1000:
        print("少過 1,000 個種子：只供試行")
    table = run(json.loads(Path(args.structure).read_text()) if args.structure else ASSUMED, args.seeds, args.jobs)
    print(json.dumps({str(e): choose_n(table, e) for e in EFFECTS[1:]}, ensure_ascii=False))
