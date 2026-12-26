"""合成資料同功效模擬。冇任何真賠率。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import numpy as np
from scipy.special import ndtri

from mix_blend import logit, sigmoid
from mix_data import STATS, InputError, model


def draw(d, signal, rng, shift=0.0):
    """抽假賽果：真機率 = 正式機率 + signal ×（新模型同 p_s4 嘅分歧）。同球員、同場相關；同項多條線用同一個隨機數。"""
    if not 0 <= signal <= 1:
        raise InputError("signal 必須介乎 0 同 1")
    replacement = np.array([model.ms2_prob(s, p, n) for s, p, n in zip(d["stat"], d["price"], d["p_new"])])
    truth = sigmoid((1 - signal) * logit(d["p_ms4"]) + signal * logit(replacement) + shift)
    groups = {}
    for i, key in enumerate(zip(d["date"], d["game"], d["player"], d["stat"])):
        groups.setdefault(key, []).append(i)
    for indices in groups.values():
        idx = sorted(indices, key=lambda i: d["line"][i])
        if np.any(np.diff(truth[idx]) > 1e-12):
            raise InputError("模擬機率隨里程碑線升高而增加，唔可以模擬")

    def shared(*columns):
        _, inv = np.unique(np.array(["\x1f".join(x) for x in zip(*(d[c] for c in columns))]), return_inverse=True)
        return rng.standard_normal(inv.max() + 1)[inv]
    minutes = shared("date", "game", "player")
    z = np.sqrt(.2) * minutes + np.sqrt(.05) * shared("date", "game") + np.sqrt(.75) * shared("date", "game", "player", "stat")
    out = dict(d, y=(z < ndtri(truth)).astype(float), truth=truth)
    out["outcome"] = np.where(d.get("outcome", np.full(len(truth), "")) == "void", "void", np.where(out["y"] == 1, "hit", "miss"))
    if "minutes_pred" in d:
        out["minutes_actual"] = d["minutes_pred"] * np.exp(-.2 * minutes)
    return out


def legs(seed, days=30, games=6, players=14, lines=(1.1, 0.0, -1.1), signal=0.0, shift=0.0, spread=.35, start="2026-10-01"):
    rng, rows, day = np.random.default_rng(seed), [], date.fromisoformat(start)
    for i in range(days):
        x = day + timedelta(days=i)
        tip = datetime(x.year, x.month, x.day, 0, tzinfo=timezone.utc)      # 悉尼當日朝早
        for g in range(games):
            for p in range(players):
                for s in STATS:
                    level, own, new = rng.normal(0, .4), rng.normal(0, .35), rng.normal(0, spread)
                    for k, step in enumerate(lines):
                        true = level + step
                        price = round(1 / min(sigmoid(true) * 1.06, .97), 2)
                        s4 = float(sigmoid(true + own))
                        rows.append((str(x), f"G{g}", f"P{g}-{p}", s, float(k + 1), "A" if p < players / 2 else "B", price, s4,
                                     model.ms2_prob(s, price, s4), float(sigmoid(true + own + new)), tip.timestamp() - 7200,
                                     tip.timestamp() - 9000, tip.timestamp(), tip.timestamp() + 10800, True, True, 30.0))
    names = ("date", "game", "player", "stat", "line", "team", "price", "p_s4", "p_ms4", "p_new", "decision_at", "inputs_asof",
             "tip_at", "settled_at", "in_strict", "in_fallback", "minutes_pred")
    return draw({n: np.array(c) for n, c in zip(names, zip(*rows))}, signal, rng, shift)


def quotes(d, probabilities, legs_per_ticket=3, margin=.88):
    """幫兩種揀法嘅單造假「莊家 SGM 報價」。用單腳獨立乘積造價；同場相關下不保證兩組零假設期望相同，只供診斷。"""
    import mix_sgm
    book = {}
    for day in sorted(set(d["date"])):
        rows = np.flatnonzero(d["date"] == day)
        for game in sorted(set(d["game"][rows])):
            g = rows[d["game"][rows] == game]
            for p in probabilities:
                if not np.isfinite(p[g]).all():
                    continue
                combo = mix_sgm.pick(d, p, g, legs_per_ticket)
                if combo:
                    price = round(float(margin / np.prod([d["p_ms4"][x.row] for x in combo])), 2)
                    key = (day, game, mix_sgm.ticket_id((x.player, x.stat, x.line) for x in combo))
                    book[key] = [(d["decision_at"][g[0]] + 600, d["tip_at"][g[0]], "ok", price)]
    return book


def write_legs(path, d):
    """寫成 run.py 食嘅 CSV（測試用）。"""
    import csv

    from mix_data import LEGS, SGM_EXTRA, TIMES
    names = LEGS + SGM_EXTRA
    with open(path, "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(names)
        for i in range(len(d["y"])):
            row = []
            for c in names:
                v = "" if c == "exclude_reason" else d[c][i]
                row.append(datetime.fromtimestamp(v, timezone.utc).isoformat() if c in TIMES else
                           int(v) if c.startswith("in_") else v)
            out.writerow(row)


def write_quotes(path, book):
    import csv

    from mix_data import QUOTES
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()  # noqa: E731
    with open(path, "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(QUOTES)
        for (day, game, legs_), rows in book.items():
            out.writerows([day, game, legs_, iso(q), iso(t), status, price] for q, t, status, price in rows)
