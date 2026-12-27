"""K168 功效：全部假賽果。power_k168.py [--structure 結構檔] [--seeds 1000] [--jobs 4]

結構檔由 `structure()` 出：逐日逐場嘅單形狀、報價狀態同作廢，冇命中、冇賺蝕。模擬逐日成批重抽，所以同一晚嘅場數、
缺價同換單一齊郁。冇畀就用下面嘅假設砌一份假結構，**只供試行，唔會出樣本數**。
"""
import argparse
import json
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from scipy.special import ndtr, ndtri

import k168

ASSUMED = {"games_per_day": 7.0, "pair_rate": .6, "shared_legs": [.08, .22, .30, .40], "void_rate": .02,
           "leg_p_mean": .78, "leg_p_sd": .05, "margin": .90, "same_game_rho": .05, "days": 1000}
EFFECTS, SIZES = (0.0, .03, .05, .10), (200, 400, 800, 1600)
SEEDS, MIN_REAL_DAYS, TOLERANCE = 1000, 20, .001      # 最少真結構日數係建議值，登記前要定
CAP = .995                                            # 單一隻腳嘅真機率上限
_X, _W = np.polynomial.hermite_e.hermegauss(40)


# --- 結構 ---------------------------------------------------------------------
def structure(freeze, days, margin, same_game_rho=ASSUMED["same_game_rho"]):
    """本機量度用（試行封印都得）。margin = 真 SGM 價 × 真全中機會嘅平均，要另外由已問價紀錄量；唔讀中唔中。"""
    games, held, records = k168._expand(freeze, days, pilot=True)
    if held:
        raise k168.K168Error(held)
    kept = {d["date"]: [] for d in records if d["games"]}
    seen = {g["date"] for g in games}
    for g in games:
        t = {a: g["tickets"][a] for a in ("current", "new")}
        if not k168.is_pair(g):
            kept[g["date"]].append(None)              # 缺單、缺價或者低過 2 倍：留低呢場，唔當冇發生
            continue
        if g["result"] is None:
            raise k168.K168Error("有雙邊真價但未有作廢資料，量唔到結構")
        legs = {a: x["ticket"]["legs"] for a, x in t.items()}
        if any(g["result"]["outcomes"].get(x["key"]) not in ("hit", "miss", "void") for arm in legs.values() for x in arm):
            raise k168.K168Error("選中腳未結算，量唔到作廢結構")
        kept[g["date"]].append({**{a: {"keys": [x["key"] for x in legs[a]], "p": [x["p"] for x in legs[a]], "price": t[a]["price"],
                                       "void": [g["result"]["outcomes"][x["key"]] == "void" for x in legs[a]]} for a in legs}})
    return {"assumed": False, "margin": margin, "same_game_rho": same_game_rho, "days": [v for d, v in sorted(kept.items()) if d in seen]}


def assumed_structure(s=ASSUMED, seed=0):
    """用假設值砌假日子；缺價同換單喺呢度係獨立抽，真結構先見到兩者關係。"""
    rng, days = np.random.default_rng(seed), []
    for _ in range(s["days"]):
        day = []
        for _ in range(max(1, rng.poisson(s["games_per_day"]))):
            if rng.random() >= s["pair_rate"]:
                day.append(None)
                continue
            shared = rng.choice(4, p=s["shared_legs"])
            p, void = np.clip(rng.normal(s["leg_p_mean"], s["leg_p_sd"], 6), .55, .92), rng.random(6) < s["void_rate"]
            arm = lambda at: {"keys": [int(i) for i in at], "p": p[at].tolist(), "void": void[at].tolist(),  # noqa: E731
                              "price": float(max(s["margin"] / p[at].prod(), k168.MIN_SGM_PRICE))}
            day.append({"current": arm(np.arange(3)), "new": arm(np.r_[np.arange(shared), np.arange(3 + shared, 6)])})
        days.append(day)
    return {"assumed": True, "margin": s["margin"], "same_game_rho": s["same_game_rho"], "days": days}


def _all_hit(q, rho):
    """三腳同場一齊中嘅真機會（共同因素相關 rho），數值積分，唔使抽樣。"""
    z = (ndtri(q)[..., None] - np.sqrt(rho) * _X) / np.sqrt(1 - rho)
    return (ndtr(z).prod(-2) * _W).sum(-1) / _W.sum()


def prepare(s, effect):
    """定每對單嘅真機率，令全部配對（連同單）嘅平均真差啱啱係 effect；截頂後照實再量，去唔到就拒絕。"""
    if not (np.isfinite(s["margin"]) and .5 < s["margin"] < 1.5 and 0 <= s["same_game_rho"] < 1):
        raise k168.K168Error("返還率或者相關唔合理")
    flat = [(i, g) for i, day in enumerate(s["days"]) for g in day if g]
    if not flat:
        raise k168.K168Error("冇雙邊真報價，量唔到結構")
    for _, game in flat:
        seen = {}
        for arm in ("current", "new"):
            for key in game[arm]["keys"]:
                if isinstance(key, str) and key.count("~") == 2:
                    player, stat, line = key.split("~")
                    previous = seen.setdefault((player, stat), line)
                    if previous != line:
                        raise k168.K168Error("同一球員同項不同線未支援聯合模擬")
    get = lambda arm, name: np.array([g[arm][name] for _, g in flat])  # noqa: E731
    pa, pb, oa, ob = get("current", "p"), get("new", "p"), get("current", "price"), get("new", "price")
    if not (np.isfinite(pa).all() and np.isfinite(pb).all() and ((pa > 0) & (pa < 1)).all() and ((pb > 0) & (pb < 1)).all()):
        raise k168.K168Error("腳機率要大過零兼細過一")
    # B 嘅腳同 A 邊一隻一樣（−1 = B 自己嗰隻）
    same = np.array([[g["current"]["keys"].index(k) if k in g["current"]["keys"] else -1 for k in g["new"]["keys"]] for _, g in flat])
    own, live_a, live_b = same < 0, ~get("current", "void").any(1), ~get("new", "void").any(1)
    # A：莊家價照返還率反推全中機會，再按模型機率分落三隻腳
    qa = pa ** (np.log(np.minimum(s["margin"] / oa, .97)) / np.log(pa).sum(1))[:, None]
    if (qa > CAP).any():
        raise k168.K168Error("現行腳真機率超出截頂，唔可以用嚟計功效")
    shared = np.where(own, 1, np.take_along_axis(qa, np.maximum(same, 0), 1))
    logs = np.where(own, np.log(pb), 0).sum(1)
    rho = s["same_game_rho"]
    ev_a = np.where(live_a, oa * _all_hit(qa, rho) - 1, 0)

    def arm_b(edge):
        target = np.clip((s["margin"] + edge) / ob / shared.prod(1), 1e-6, 1)
        power = np.divide(np.log(target), logs, out=np.zeros(len(ob)), where=logs < 0)
        qb = np.where(own, np.clip(pb ** power[:, None], .01, CAP), shared)
        return qb, float((np.where(live_b, ob * _all_hit(qb, rho) - 1, 0) - ev_a).mean())
    lo, hi = -2.0, 5.0
    if not own.any():
        lo = hi = 0.0
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if arm_b(mid)[1] < effect else (lo, mid)
    qb, true = arm_b(hi)
    if abs(true - effect) > TOLERANCE:
        raise k168.K168Error(f"呢份結構做唔到真差 {effect:+.2f}u（機率截頂後最多 {true:+.4f}u），唔可以用嚟計功效")
    index = [[] for _ in s["days"]]
    for row, (i, _) in enumerate(flat):
        index[i].append(row)
    return {"qa": qa, "qb": qb, "same": same, "oa": oa, "ob": ob, "live_a": live_a, "live_b": live_b, "rho": rho, "true_diff": true,
            "capped": float(((qb >= CAP) & own).any(1).mean()), "days": [np.array(x, int) for x in index]}


# --- 模擬 ---------------------------------------------------------------------
def draw(m, rows, rng):
    """抽假賽果 → 每對 B−A 普通回報。同一隻腳兩邊用同一個結果；有腳作廢成張計 0。"""
    n, same, rho = len(rows), m["same"][rows], m["rho"]
    z = np.sqrt(rho) * rng.standard_normal((n, 1)) + np.sqrt(1 - rho) * rng.standard_normal((n, 6))
    za, zb = z[:, :3], np.where(same < 0, z[:, 3:], np.take_along_axis(z[:, :3], np.maximum(same, 0), 1))
    a = np.where(m["live_a"][rows], np.where((za < ndtri(m["qa"][rows])).all(1), m["oa"][rows], 0) - 1, 0)
    b = np.where(m["live_b"][rows], np.where((zb < ndtri(m["qb"][rows])).all(1), m["ob"][rows], 0) - 1, 0)
    return b - a


@lru_cache(maxsize=16)
def _weights(days):
    return k168.day_weights(days)


def one(job):
    m, size, seed = job
    rng, rows, day, pairs, with_pairs, calendar = np.random.default_rng([seed, size]), [], [], 0, 0, 0
    while pairs < size or with_pairs < k168.MIN_DAYS:            # 成日一齊抽，同正式一樣當日全部計埋
        today = m["days"][rng.integers(len(m["days"]))]
        rows.append(today)
        day.append(np.full(len(today), calendar))
        calendar, pairs, with_pairs = calendar + 1, pairs + len(today), with_pairs + bool(len(today))
    rows, day = np.concatenate(rows), np.concatenate(day)
    r = k168.bootstrap(day, draw(m, rows, rng), weights=_weights(with_pairs))
    return r["ci95"][0] > 0, r["ci95"][1] < 0, r["mean"], len(rows), calendar


_MODEL = None


def _start(m):
    global _MODEL
    _MODEL = m


def _job(args):
    return one((_MODEL, *args))


def run(s, seeds=SEEDS, jobs=4, effects=EFFECTS, sizes=SIZES):
    out = []
    for effect in effects:
        m = prepare(s, effect)
        with Pool(jobs, _start, (m,)) as pool:
            for size in sizes:
                r = np.array(pool.map(_job, [(size, i) for i in range(seeds)], chunksize=20), float).mean(0)
                out.append({"pairs_rule": size, "effect": effect, "true_diff": round(m["true_diff"], 4), "capped_pairs": round(m["capped"], 3),
                            "says_new": round(r[0], 3), "says_current": round(r[1], 3), "mean_diff": round(r[2], 4),
                            "pairs": round(r[3]), "calendar_days": round(r[4])})
                print(json.dumps(out[-1]), flush=True)
    return {"assumed": s["assumed"], "seeds": seeds, "days_with_pairs": sum(any(d) for d in s["days"]), "rows": out}


def choose_n(result, effect, power=.8):
    """達到 80% 嘅最小樣本；最大樣本都低過 50% = 唔好開；中間 = 未夠。假結構、種子或者日數不足一律唔出樣本數。"""
    rows = sorted((r for r in result["rows"] if r["effect"] == effect), key=lambda r: r["pairs_rule"])
    short = ("假結構" if result["assumed"] else f"少過 {SEEDS} 個種子" if result["seeds"] < SEEDS else
             f"真結構少過 {MIN_REAL_DAYS} 個有配對嘅比賽日" if result["days_with_pairs"] < MIN_REAL_DAYS else None)
    if short:
        return {"n_pairs": None, "advice": f"只供試行（{short}），唔可以用嚟登記"}
    good = [r for r in rows if r["says_new"] >= power]
    if good:
        return {"n_pairs": good[0]["pairs_rule"], "advice": "功效達標，可以交覆核登記"}
    return {"n_pairs": None, "advice": "唔好開" if rows[-1]["says_new"] < .5 else "未達 80%，要更大樣本或者改計劃"}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--structure")
    ap.add_argument("--seeds", type=int, default=SEEDS)
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    try:
        result = run(json.loads(Path(args.structure).read_text(encoding="utf-8")) if args.structure else assumed_structure(), args.seeds, args.jobs)
    except k168.K168Error as exc:
        raise SystemExit(f"停：{exc}")
    print(json.dumps({str(e): choose_n(result, e) for e in EFFECTS[1:]}, ensure_ascii=False))
