"""里程碑 SGM：同一場、同一批候選腳，現行揀法對新模型揀法。只認真 SGM 報價。"""
from __future__ import annotations

import math
from collections import defaultdict
from types import SimpleNamespace

import numpy as np
from scipy.special import ndtri

from mix_data import QUOTES, STATS, InputError, boot, read_csv, stamp
from nba_daily_auto.nba_bonus_sgm import REFUND
from nba_engine.banker import STRICT, allowed
from nba_engine.books import MIN_SGM_PRICE
from nba_engine.slips.joint import outcomes
from nba_engine.slips.payout import expected_value, profit
from nba_engine.slips.selection import return_selection

ARMS = ("current", "new")
RELATIONS = ("same_player", "teammate", "opponent")
MIN_PAIRS, MIN_DAYS, CORR_DAYS = 100, 15, 5
FORMULAS = {
    "plain": "普通：全中 = 賠率 − 1；唔中 = −1",
    "refund": f"連退款：普通 + {REFUND} × [啱啱錯一隻腳]（{REFUND} = 1 注 bonus 當值幾多現金，係假設）",
    "bonus_bet": "Bonus Bet：全中 = 賠率 − 1；唔中 = 0（本金唔係真錢、亦唔會退返；分母係 bonus 面值）",
}
_NORMAL = np.random.default_rng(20261225).standard_normal((20000, 4))


def ticket_id(legs):
    return "|".join(sorted(f"{p}~{s}~{float(line):g}" for p, s, line in legs))


# --- 腳同腳相關 ---------------------------------------------------------------
def _day_moments(d, p, rows):
    """一日嘅加總數。每個球員每項只留最近五五波嗰條線（同項多條線係重複資料）。"""
    best = {}
    for i in rows:
        k = (d["game"][i], d["player"][i], d["stat"][i])
        if d["outcome"][i] != "void" and (k not in best or abs(p[i] - .5) < abs(p[best[k]] - .5)):
            best[k] = i
    m = {"N": np.zeros((3, 4, 4)), "D": np.zeros((3, 4, 4)), "rm": np.zeros(4), "r": np.zeros(4), "phi": np.zeros(4),
         "min": np.zeros(3), "mm": np.zeros(3), "mn": np.zeros(3)}
    games = defaultdict(list)
    for i in best.values():
        games[d["game"][i]].append(i)
    for idx in games.values():
        idx = np.array(idx)
        res, phi = d["y"][idx] - p[idx], np.exp(-ndtri(p[idx]) ** 2 / 2) / math.sqrt(2 * math.pi)
        shock = np.log(d["minutes_actual"][idx] / d["minutes_pred"][idx])
        st = np.array([STATS.index(s) for s in d["stat"][idx]])
        for name, v in (("rm", res * shock), ("r", res), ("phi", phi)):
            np.add.at(m[name], st, v)
        a, b = np.triu_indices(len(idx), 1)
        same = d["player"][idx][a] == d["player"][idx][b]
        rel = np.where(same, 0, np.where(d["team"][idx][a] == d["team"][idx][b], 1, 2))
        np.add.at(m["N"], (rel, st[a], st[b]), res[a] * res[b])
        np.add.at(m["D"], (rel, st[a], st[b]), phi[a] * phi[b])
        _, one = np.unique(d["player"][idx], return_index=True)      # 每個球員上陣時間只計一次
        u, t = shock[one], d["team"][idx][one]
        m["min"] += [len(u), u.sum(), (u ** 2).sum()]
        a, b = np.triu_indices(len(u), 1)
        rel = np.where(t[a] == t[b], 1, 2)
        np.add.at(m["mm"], rel, u[a] * u[b])
        np.add.at(m["mn"], rel, 1)
    return m


def correlation(m):
    """一階 tetrachoric 近似：相關 = 上陣時間共同震盪 + 其餘（同球員／隊友／對手）。只食之前日子。"""
    n, total, square = m["min"]
    mean, var = total / n, square / n - (total / n) ** 2
    if var <= 0:
        raise InputError("上陣時間冇變化，計唔到相關")
    load = np.clip((m["rm"] - mean * m["r"]) / (math.sqrt(var) * m["phi"]), -.9, .9)
    minutes = np.ones(3)
    minutes[1:] = np.clip((m["mm"][1:] / m["mn"][1:] - mean ** 2) / var, -.9, .9)
    rest = (m["N"] - minutes[:, None, None] * np.outer(load, load) * m["D"]).sum((1, 2)) / m["D"].sum((1, 2))
    if not (np.isfinite(load).all() and np.isfinite(minutes).all() and np.isfinite(rest).all()):
        raise InputError("計相關嘅歷史唔夠（四項數據、同球員、隊友、對手都要有）")
    return {"load": load, "minutes": minutes, "rest": rest}


def joint(legs, corr):
    """(全中, 啱啱錯一隻)。固定亂數，同一輸入一定同一答案。"""
    n = len(legs)
    r = np.eye(n)
    for i in range(n):
        for j in range(i):
            a, b = legs[i], legs[j]
            k = 0 if a.player == b.player else 1 if a.team == b.team else 2
            x, y = corr["load"][STATS.index(a.stat)], corr["load"][STATS.index(b.stat)]
            r[i, j] = r[j, i] = np.clip(x * y * corr["minutes"][k] + corr["rest"][k], -.9, .95)
    w, v = np.linalg.eigh(r)
    root = v * np.sqrt(np.clip(w, 1e-6, None))
    root /= np.sqrt((root ** 2).sum(1))[:, None]
    hits = (_NORMAL[:, :n] @ root.T < ndtri(np.array([l.p_final for l in legs]))).sum(1)
    return float((hits == n).mean()), float((hits == n - 1).mean())


# --- 揀腳同報價 ---------------------------------------------------------------
def pick(d, p, rows, n):
    """沿用正式 `return_selection`（由機率最高砌起）；兩邊只係機率唔同，候選池同限制一樣。"""
    legs = [SimpleNamespace(player=str(d["player"][i]), team=str(d["team"][i]), stat=str(d["stat"][i]),
                            line=float(d["line"][i]), p_final=float(p[i]), row=i) for i in rows]
    flag = lambda rule: "in_strict" if rule is STRICT else "in_fallback"  # noqa: E731
    return return_selection(legs, n, None, None, {"enumeration": "first_compatible"},
                            lambda ls, rule, phase: [l for l in ls if d[flag(rule)][l.row]], allowed)


def load_quotes(paths, columns=None):
    book = defaultdict(list)
    for path, window in paths:
        for r in read_csv(path, QUOTES, window, columns):
            if any(r[c] == "" for c in QUOTES if c != "sgm_price"):
                raise InputError(f"{path}：報價檔有缺值")
            quoted, tip = stamp(r["quoted_at"], "quoted_at"), stamp(r["tip_at"], "tip_at")
            legs = [x.split("~") for x in r["legs"].split("|")]
            if any(len(x) != 3 for x in legs):
                raise InputError(f"{path}：legs 格式要係 球員~項目~線，用 | 分隔")
            try:
                price = float(r["sgm_price"]) if r["status"] == "ok" else math.nan
                identity = ticket_id(legs)
            except ValueError:
                raise InputError(f"{path}：報價數字壞咗") from None
            if r["status"] == "ok" and not (math.isfinite(price) and price > 1):
                raise InputError(f"{path}：status=ok 但冇有效報價")
            book[r["date"], r["game"], identity].append((quoted.timestamp(), tip.timestamp(), r["status"], price))
    return book


def find_quote(book, key, decision, tip, within_minutes):
    """決定之後、開賽之前、限時之內第一個有效真報價；冇就講原因，唔會用單腳乘出嚟。"""
    rows = sorted(book.get(key, []))
    if not rows:
        return None, "冇報價"
    if any(r[1] != tip for r in rows):
        raise InputError("報價檔同候選腳嘅開賽時間唔夾")
    good = [r for r in rows if r[2] == "ok" and decision <= r[0] < tip and r[0] <= decision + 60 * within_minutes]
    if not good:
        return None, "有報價但無效或者唔喺決定時段"
    if len({r[3] for r in good if r[0] == good[0][0]}) != 1:
        raise InputError("同一張單同一刻有兩個唔同報價")
    if good[0][3] < MIN_SGM_PRICE:        # 正式 SGM 低過 2 倍唔出單；唔可以等到有靚價，亦唔可以照入配對
        return None, "報價低過 2 倍"
    return good[0][3], None


def _money(state, price):
    if state == "void":
        return dict.fromkeys(FORMULAS, 0.0)      # 有腳冇上陣 = 成張退回，同正式結算一樣
    return {"plain": profit(state, price), "bonus_bet": price - 1 if state == "win" else 0.0,
            "refund": profit(state, price, REFUND)}


def _report(pairs):
    out = {"pairs": len(pairs), "days": len({x["date"] for x in pairs}),
           "same_ticket": sum(x["current"]["id"] == x["new"]["id"] for x in pairs), "arms": {}, "new_minus_current": {}}
    if not pairs:
        return out
    day = np.array([x["date"] for x in pairs])
    for arm in ARMS:
        t = [x[arm] for x in pairs]
        live = np.array([x["state"] != "void" for x in t])
        row = {"void": int((~live).sum()), "settled": int(live.sum())}
        if live.any():
            row.update(hit=float(np.mean([x["state"] == "win" for x in t if x["state"] != "void"])),
                       **{k: float(np.mean([x[k] for x in t if x["state"] != "void"]))
                          for k in ("p_win_correlated", "p_win_independent", "price")})
            row["roi"] = {m: boot(day[live], np.array([x["money"][m] for x in t])[live]) for m in FORMULAS}
        out["arms"][arm] = row
    for m in FORMULAS:     # 每張 1 注；作廢當 0，唔會因為賽後先知嘅作廢而掉走配對
        out["new_minus_current"][m] = boot(day, np.array([x["new"]["money"][m] - x["current"]["money"][m] for x in pairs]))
    return out


def compare(d, new_p, book, *, start=None, legs=3, within_minutes=90, min_pairs=MIN_PAIRS, min_days=MIN_DAYS):
    """new_p = 逐日向前出嘅新機率（熱身日 NaN，唔揀唔計）。start 之前嘅日子只用嚟估相關。"""
    if legs != 3:
        raise InputError("登記協議只接受三腳單")
    if not math.isfinite(within_minutes) or not 0 <= within_minutes <= 90:
        raise InputError("報價窗不可超過 90 分鐘")
    probability = {"current": d["p_ms4"], "new": new_p}
    days = sorted(set(d["date"]))
    by_day = {x: np.flatnonzero(d["date"] == x) for x in days}
    settled = {x: d["settled_at"][by_day[x]].max() for x in days}
    counts = defaultdict(int)
    moments, no_shared_cutoff = {a: {} for a in ARMS}, set()
    priced, unquoted, evaluated_days = [], [], []
    for day in days:
        rows = by_day[day]
        if day >= (start or "") and np.isfinite(new_p[rows]).all():
            decision = d["decision_at"][rows].min()
            past = [x for x in days if x < day and settled[x] < decision]      # 同擬合一樣：結果未齊嘅日子唔用
            corr = {}
            for a in ARMS:
                use = [moments[a][x] for x in past if x in moments[a]]
                if len(use) < CORR_DAYS:
                    break
                corr[a] = correlation({k: sum(m[k] for m in use) for k in use[0]})
            if len(corr) < 2:
                counts["相關熱身日，唔計"] += len(set(d["game"][rows]))
            else:
                evaluated_days.append(str(day))
                for game in sorted(set(d["game"][rows])):
                    g = rows[d["game"][rows] == game]
                    if len(set(d["decision_at"][g])) != 1 or len(set(d["tip_at"][g])) != 1:
                        raise InputError("同一場嘅候選腳要同一個決定時間同開賽時間")
                    counts["場次"] += 1
                    pair = {"date": day, "game": game}
                    for a in ARMS:
                        combo = pick(d, probability[a], g, legs)
                        if not combo:
                            counts[f"{a}：砌唔到"] += 1
                            continue
                        identity = ticket_id((l.player, l.stat, l.line) for l in combo)
                        price, why = find_quote(book, (day, game, identity), d["decision_at"][g[0]], d["tip_at"][g[0]], within_minutes)
                        if price is None:
                            counts[f"{a}：{why}"] += 1
                            unquoted.append({"date": day, "game": game, "arm": a, "legs": identity})
                            continue
                        results = [d["outcome"][l.row] for l in combo]
                        misses = results.count("miss")
                        state = "void" if "void" in results else "win" if not misses else "one_miss" if misses == 1 else "loss"
                        win, one = joint(combo, corr[a])
                        pair[a] = {"id": identity, "price": price, "state": state, "money": _money(state, price),
                                   "p_win_correlated": win, "p_win_independent": outcomes([l.p_final for l in combo])[0],
                                   "ev_refund": expected_value(win, price, one, REFUND)}
                    priced.append(pair)
            cutoff = decision + 60 * within_minutes      # 每晚一張：全晚共同截止，截止前已有開賽就唔計
            if len(set(d["decision_at"][rows])) != 1 or d["tip_at"][rows].min() <= cutoff:
                no_shared_cutoff.add(day)
        for a in ARMS:      # 今日結果只會畀之後日子用
            if np.isfinite(probability[a][rows]).all():
                moments[a][day] = _day_moments(d, probability[a], rows)
    pairs, nightly = [x for x in priced if all(a in x for a in ARMS)], []
    for day in sorted({x["date"] for x in priced}):     # 退款推廣通常一日一張：各自由自己有價嘅場揀連退款 EV 最高，唔限雙方都有價
        menu = {a: [x[a] for x in priced if x["date"] == day and a in x] for a in ARMS}
        if day in no_shared_cutoff:
            counts["每晚一張：冇共同截止"] += 1
        elif not all(menu.values()):
            counts["每晚一張：有一邊成晚冇單"] += 1
        else:
            nightly.append({"date": day, **{a: max(menu[a], key=lambda t: t["ev_refund"]) for a in ARMS}})
    out = {"eval_from": min(evaluated_days) if evaluated_days else None, "formulas": FORMULAS, "counts": dict(sorted(counts.items())), "unquoted": unquoted,
           "every_game": _report(pairs), "one_a_night": _report(nightly)}
    out["verdict"] = "探索統計：底層結果不作正式判決"
    return out
