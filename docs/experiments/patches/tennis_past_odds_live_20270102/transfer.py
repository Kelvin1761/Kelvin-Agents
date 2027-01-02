"""過往賠率實力：自己 Sportsbet 抓價搬移檢查（上線前安全核對；唔揀參數）。

睇結果之前寫死：固定係數（fit_live.py：2023-04 至 2024-12 擬合）；凍結 A（訓練到 2025-12-17）；
計 2026-08-01 起、雙方各 ≥3 場過往乾淨賽前價、有賽果嘅場；每場 log-loss，按日聚類 95% CI。
混合 − A 下界 > 0 → 唔上線；上界 < 0 → 支持；跨零 → 未分到，照歷史判決交撤回監察。
實力用正式 past_odds.py 砌（比賽日嚴格早過今場）；正式庫只讀。"""
import argparse
import collections
import csv
import datetime as dt
import sqlite3
import sys
import time

import numpy as np

ap = argparse.ArgumentParser()
for k in ("--src", "--db", "--table", "--a", "--b"):
    ap.add_argument(k, required=True)
ap.add_argument("--day", choices=("start", "actual"), default="start")   # 主判 start（同歷史確認一樣）；actual＝正式做法，只作參考
q = ap.parse_args()
sys.path.insert(0, q.src)
from tennis_wc.model import ml_alone, past_odds as po  # noqa: E402

model, why = ml_alone.load()
assert model, why
conn = sqlite3.connect(f"file:{q.db}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
t0 = time.time()
times, games = po._games(conn)
print("乾淨賽前價場次", len(games), "砌一次用秒", round(time.time() - t0, 1))
from tennis_wc.sources.identity import terminal_canonical_id as canon  # noqa: E402


pairs = collections.defaultdict(list)
for g in games:
    pairs[frozenset(g[3:5])].append(g)
rows, rates = [], {}
for r in csv.DictReader(open(q.table)):
    if r["date"] < "2026-08-01":
        continue
    # 表內 match_id 係往績行編號，date 係賽事開始日；同一對、開始日後 14 日內唯一一場先當係今場價。
    tour, start = r["tour"], r["date"]
    a, b = canon(conn, int(r["subject_id"])), canon(conn, int(r["other_id"]))
    end = (dt.date.fromisoformat(start) + dt.timedelta(14)).isoformat()
    hit = [g for g in pairs[frozenset((a, b))] if start <= g[1] <= end]
    day = hit[0][1] if q.day == "actual" and len(hit) == 1 else start
    if day not in rates:
        rates[day] = po.replay([g[1:] for g in games if g[0].date().isoformat() < day], day)
    R = rates[day]
    n = min(R.n[a], R.n[b])
    mk = po.logit(hit[0][5]) * (1 if hit[0][3] == a else -1) if len(hit) == 1 else None
    za = ml_alone.score(ml_alone.features(r, model), model)
    rows.append((start, tour, r["tier"], n, R.t[a] - R.t[b], za, float(r["y"]), mk))
ok = [r for r in rows if r[3] >= po.MIN_PRIOR]
print("表內場次", len(rows), "夠過往價", len(ok))
d, tour, tier = (np.array([r[i] for r in ok]) for i in range(3))
x, za, y = (np.array([r[i] for r in ok], float) for i in (4, 5, 6))
mk = np.array([np.nan if r[7] is None else r[7] for r in ok])
z = float(q.a) * za + float(q.b) * x
L = lambda v: np.logaddexp(0, v) - y * v


def ci(v, g):
    _, i = np.unique(g, return_inverse=True)
    s, k = np.bincount(i, v), np.bincount(i)
    j = np.random.default_rng(20270102).integers(0, len(s), (4000, len(s)))
    return [round(float(u), 5) for u in (v.mean(), *np.percentile(s[j].sum(1) / k[j].sum(1), [2.5, 97.5]))]


print("x 標準差", x.std().round(3), "z_A 標準差", za.std().round(3), "混合標準差", z.std().round(3))
print("loss A", L(za).mean().round(5), "混合", L(z).mean().round(5))
print("混合−A", ci(L(z) - L(za), d))
for name, arr in (("tour", tour), ("tier", tier)):
    for u in sorted(set(arr)):
        k = arr == u
        if k.sum() >= 80:
            print(" ", name, u, k.sum(), ci((L(z) - L(za))[k], d[k]))
k = np.isfinite(mk)
if k.sum() > 80:
    print("有今場價", k.sum(), "A−市場", ci((L(za) - L(mk))[k], d[k]), "混合−市場", ci((L(z) - L(mk))[k], d[k]))
