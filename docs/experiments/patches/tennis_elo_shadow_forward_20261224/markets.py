"""EXP-20261224-38 核對：①實際上線幅度（冇影子就照用正式勝算）②精選盤口護欄。唯讀。
盤口照正式路徑：用定價前最後一次預測、同一個風險折扣；重算到同記錄機率四位小數一致先計。"""
import collections
import json
import sqlite3
import sys

import numpy as np

sys.path.insert(0, "/Users/imac/wongchoi-scheduler/tennis-wong-choi/src")
from tennis_wc.model import sets  # noqa: E402
from tennis_wc.store.results import conflicting_result_matches  # noqa: E402

con = sqlite3.connect("file:/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db?mode=ro", uri=True)
con.row_factory = sqlite3.Row
FROM, TO = "2026-10-09", "2026-12-23"
bad = set(conflicting_result_matches(con))
LL = lambda p, y: -np.log(np.clip(p if y else 1 - p, .001, .999))  # noqa: E731


def ci(delta, days):
    u = np.unique(days, return_inverse=True)[1]
    t, n = np.bincount(u, delta), np.bincount(u)
    i = np.random.default_rng(20260826).integers(0, len(n), (10000, len(n)))
    b = t[i].sum(1) / n[i].sum(1)
    noise = b.std()
    return f"{len(delta)} 場 Δ {np.mean(delta):+.5f} [{np.quantile(b, .025):+.5f}, {np.quantile(b, .975):+.5f}]｜SE {noise:.5f}"


preds = collections.defaultdict(list)
for r in con.execute("""SELECT p.*, m.player_a_id a, m.match_date day, UPPER(COALESCE(m.tour,'')) tour FROM predictions p JOIN matches m ON m.id=p.match_id
        WHERE m.match_date BETWEEN ? AND ? AND p.created_at < m.start_time_utc ORDER BY p.id""", (FROM, TO)):
    try:
        model = json.loads(r["pricing_json"])["pricing"]["model"]
        pa = float(model["player_a_probability"])
    except (KeyError, TypeError, ValueError):
        continue
    preds[r["match_id"]].append(dict(r, pa=pa, elo=any(c["name"] == "overall_elo_edge" and c.get("active") for c in model["components"]),
                                     sh=(model.get("shadow") or {}).get("player_a_probability")))
won = {r[0]: r[1] for r in con.execute("SELECT match_id, winner_player_id FROM match_results") if r[0] not in bad}
last = {m: v[-1] for m, v in preds.items() if m in won}
for label, keep in (("有影子", lambda r: r["elo"] and r["sh"]), ("正式有 Elo，冇影子照舊", lambda r: r["elo"]), ("所有有勝算嘅場，冇影子照舊", lambda r: True)):
    rows = [r for r in last.values() if keep(r)]
    y = [won[r["match_id"]] == r["a"] for r in rows]
    new = [r["sh"] if r["elo"] and r["sh"] else r["pa"] for r in rows]
    print("獨贏", label, ci(np.array([LL(q, w) - LL(r["pa"], w) for q, w, r in zip(new, y, rows)]), np.array([r["day"] for r in rows])))


def raw(row, p):
    k, a = row["market_key"], row["subject_player_id"]
    o = sets.outcome_distribution(p)
    if k.startswith("player_win_a_set"):
        return 1 - o["b20"] if a == preds[row["match_id"]][0]["a"] else 1 - o["a20"]
    if k.startswith("first_set_winner"):
        v = o["a_set1"]
    else:
        v = max(.001, min(.999, sets.set_handicap_cover(-float(row["line"]), o)[0]))
    return v if row["side"] == "over" else 1 - v


groups, seen = collections.defaultdict(lambda: collections.defaultdict(list)), collections.Counter()
for row in con.execute("""SELECT * FROM prop_tracker WHERE match_date BETWEEN ? AND ? AND is_point_in_time=1 AND UPPER(result_status) IN ('WON','LOST')
        AND (market_key LIKE 'player_win_a_set%' OR market_key LIKE 'first_set_winner%' OR market_key LIKE 'player_set_handicap%')""", (FROM, TO)):
    used = [r for r in preds.get(row["match_id"], []) if r["created_at"] <= (row["priced_at"] or row["recorded_at"])]
    name = row["market_key"].rstrip("0123456789._")
    if not used or row["match_id"] in bad or used[-1]["model_probability"] is None or not used[-1]["sh"] or not used[-1]["elo"]:
        seen[name, "冇影子或者冇預測"] += 1
        continue
    r = used[-1]
    on_a = r["selection_player_id"] == r["a"]
    fair = r["no_vig_market_probability"] if on_a else 1 - r["no_vig_market_probability"]
    old = r["model_probability"] if on_a else 1 - r["model_probability"]
    d = 0. if abs(r["pa"] - fair) < 1e-6 else (r["pa"] - old) / (r["pa"] - fair)       # 風險折扣，照套落影子
    p, q = raw(row, old), raw(row, r["sh"] * (1 - d) + fair * d)
    base = row["model_prob_raw"] if row["model_prob_raw"] is not None else row["model_prob"]
    ok = abs(p - base) < 1e-4
    seen[name, "重算一致" if ok else "唔係用勝算計（發球模擬）或者對唔返"] += 1
    if ok:
        y = row["result_status"].upper() == "WON"
        groups[name][row["match_date"], row["match_id"]].append((LL(q, y) - LL(p, y)))
print(dict(seen))
for name, g in groups.items():
    print(name, ci(np.array([np.mean(v) for v in g.values()]), np.array([k[0] for k in g])))
