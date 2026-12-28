"""EXP-20261228-03：同一候選池、同一揀腳規則，只換機率。門檻喺實驗文件，睇結果前寫死。

collect：逐場重砌，寫 JSON lines（可以按日分開並行）；judge：合併判決。
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / "docs/experiments/patches/nba_new_base_live_20261228"), str(REPO), str(REPO / ".agents/skills/nba")]
ARMS = ("current", "mix", "pure")
FIRST, LAST, HAIRCUT, REFUND = "2026-11-11", "2026-11-30", .9, .7


def collect(dev, analysis, out, days):
    os.environ["WC_NBA_NEW_BASE"] = "1"      # 只限呢個離線 process
    import live_quality as Q
    from nba_engine import model
    from nba_engine.banker import FALLBACK, STRICT, allowed, pool
    from nba_engine.slips.policies import policy
    from nba_engine.slips.selection import c_selection, return_selection
    _, _, teams, _ = Q.features.load_prior()
    games = defaultdict(list)
    for r in csv.DictReader(open(dev, newline="")):
        if FIRST <= r["date"] <= LAST and (not days or r["date"] in days):
            games[r["date"], r["decision_at"], r["game"]].append(r)
    with open(out, "w") as handle:
        for (day, at, tag), rows in sorted(games.items()):
            path, manifest = Q.snapshot(analysis, day, at)
            built = Q.score_game(path, manifest, tag, teams)
            phase = json.loads((path / f"nba_game_data_{tag}.json").read_bytes())["meta"].get("season_phase")
            legs, probability, outcome = [], {}, {}
            for r in rows:
                if not r["p_ms4"]:
                    continue
                leg = built[r["team"], r["player"], r["stat"], float(r["line"])]
                if abs(leg.price - float(r["price"])) > 1e-9:
                    raise ValueError(f"{day} {tag}: price mismatch")
                old, new = float(r["p_ms4"]), leg.p_new_base
                key = id(leg)
                legs.append(leg)
                probability[key] = {"current": old, "mix": old if new is None else model.ms2_prob(leg.stat, leg.price, new),
                                    "pure": old if new is None else float(new)}
                outcome[key] = r["outcome"]

            class View:                      # 正式揀腳只讀 p_final；其餘欄位照原腳
                def __init__(self, leg, arm):
                    self._leg, self.p_final = leg, probability[id(leg)][arm]

                def __getattr__(self, name):
                    return getattr(self._leg, name)

            eligible = {id(l) for rule in (STRICT, FALLBACK) for l in pool(legs, rule, phase)}
            tickets = {}
            for arm in ARMS:
                views = [View(l, arm) for l in legs]
                chosen = {"banker": c_selection(views, phase, policy("banker_c_sb"))[0],
                          "refund3": return_selection(views, 3, phase, None, policy("return_sb3"), pool, allowed)}
                for name, combo in chosen.items():
                    tickets.setdefault(name, {})[arm] = [
                        [v.player, v.stat, v.line, v.price, v.p_final, outcome[id(v._leg)]] for v in combo]
            handle.write(json.dumps({"date": day, "game": tag, "new_base": any(l.p_new_base is not None for l in legs),
                                     "legs": [[probability[id(l)][a] for a in ARMS] + [outcome[id(l)]] for l in legs if id(l) in eligible],
                                     "tickets": tickets}) + "\n")


def boot(days, values, level):
    days, values = np.asarray(days), np.asarray(values, float)
    names = sorted(set(days))
    total = np.array([values[days == d].sum() for d in names])
    count = np.array([(days == d).sum() for d in names])
    draw = np.random.default_rng(20261228).integers(0, len(names), (10000, len(names)))
    ratio = total[draw].sum(1) / count[draw].sum(1)
    tail = (1 - level) / 2
    return {"n": len(values), "days": len(names), "mean": float(values.mean()),
            "ci": [float(x) for x in np.quantile(ratio, [tail, 1 - tail])],
            "days_positive": int((total > 0).sum()), "days_negative": int((total < 0).sum())}


def settle(ticket):
    states = [x[5] for x in ticket]
    if any(s not in ("hit", "miss", "void") for s in states):
        return None
    price = float(np.prod([x[3] for x in ticket])) * HAIRCUT
    if "void" in states:
        return {"void": 1, "hit": 0, "plain": 0., "refund": 0., "bonus_bet": 0., "price": price}
    missed = states.count("miss")
    plain = price - 1 if missed == 0 else -1.
    return {"void": 0, "hit": int(missed == 0), "plain": plain, "refund": plain + REFUND * (missed == 1),
            "bonus_bet": price - 1 if missed == 0 else 0., "price": price}


def judge(paths):
    games = [json.loads(line) for p in paths for line in open(p)]
    if len({(g["date"], g["game"]) for g in games}) != len(games):
        raise ValueError("重複場次")
    out = {"games": len(games), "days": len({g["date"] for g in games}), "fallback_games": sum(not g["new_base"] for g in games)}
    leg_day, p, y = [], [], []
    for g in games:
        for *probs, state in g["legs"]:
            if state in ("hit", "miss"):
                leg_day.append(g["date"]); p.append(probs); y.append(state == "hit")
    p, y = np.clip(np.array(p), 1e-6, 1 - 1e-6), np.array(y)
    loss = -np.where(y[:, None], np.log(p), np.log(1 - p))
    out["pool"] = {"legs": len(y), "hit_rate": float(y.mean()), "mean_p": dict(zip(ARMS, p.mean(0).tolist())),
                   "logloss": dict(zip(ARMS, loss.mean(0).tolist()))}
    for k, arm in enumerate(ARMS[1:], 1):
        r = {"pool_dlogloss": boot(leg_day, loss[:, k] - loss[:, 0], .975)}
        for name in ("banker", "refund3", "all"):
            rows, why = [], Counter()
            for g in games:
                for n in (("banker", "refund3") if name == "all" else (name,)):
                    a, b = g["tickets"][n]["current"], g["tickets"][n][arm]
                    if not a or not b:
                        why["冇單" if not a and not b else "單邊有單"] += 1
                        continue
                    sa, sb = settle(a), settle(b)
                    if sa is None or sb is None:
                        why["賽果未核實"] += 1
                        continue
                    rows.append((g["date"], sa, sb, {tuple(x[:3]) for x in a} == {tuple(x[:3]) for x in b}))
            d = [x[0] for x in rows]
            r[name] = {"pairs": len(rows), "same": sum(x[3] for x in rows), "skipped": dict(why), **{
                m: {"current": float(np.mean([x[1][m] for x in rows])), "candidate": float(np.mean([x[2][m] for x in rows])),
                    "diff": boot(d, [x[2][m] - x[1][m] for x in rows], .975)} for m in ("hit", "void", "price", "plain", "refund", "bonus_bet")}}
        r["pass"] = bool(r["pool_dlogloss"]["ci"][1] < 0 and r["all"]["hit"]["diff"]["mean"] >= 0 and r["all"]["plain"]["diff"]["mean"] >= 0)
        out[arm] = r
    passed = [a for a in ARMS[1:] if out[a]["pass"]]
    out["decision"] = min(passed, key=lambda a: out["pool"]["logloss"][a]) if passed else "keep_current"
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("dev", type=Path); c.add_argument("analysis", type=Path); c.add_argument("out", type=Path); c.add_argument("days", nargs="*")
    j = sub.add_parser("judge")
    j.add_argument("paths", nargs="+", type=Path)
    a = ap.parse_args()
    if a.cmd == "collect":
        collect(a.dev, a.analysis, a.out, set(a.days))
    else:
        print(json.dumps(judge(a.paths), ensure_ascii=False, indent=1))
