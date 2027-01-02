"""冷啟動模擬：正式庫抓價只由 2026-05 起，實力分未熱身；歷史確認用嘅係兩年熱身。同一批改善仲喺唔喺度？

只用已經開過嘅 2023–2024（唔開新年份、唔揀參數）。睇結果之前寫死：三段互不重疊
（2023-05-01 起砌→計 2023-09 至 12；2023-11-01→2024-04 至 08；2024-05-01→2024-09 至 12），
即係四至八個月熱身，同正式庫而家差唔多；固定係數；雙方各 ≥3 場。混合 − A 按開始日 95% 上界 < 0 先准上線；
否則要先熱身（公開歷史賠率，另問 Kelvin）或者等。係數同期擬合（兩個數對 5,335 場），樂觀偏差細但唔係零。"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tennis_past_odds_confirm_20270102"))
import confirm  # noqa: E402

WINDOWS = (("2023-05-01", "2023-09", "2023-12"), ("2023-11-01", "2024-04", "2024-08"), ("2024-05-01", "2024-09", "2024-12"))

ap = argparse.ArgumentParser()
for k in ("--walk", "--mask", "--db", "--books"):
    ap.add_argument(k, required=True)
ap.add_argument("--a", type=float, required=True)
ap.add_argument("--b", type=float, required=True)
args = ap.parse_args()
args.mode = "final2024"
full = confirm.load_books
cache = {}


def load(sources, root, end):
    if "all" not in cache:
        cache["all"] = full(sources, root, end)
    return [v for v in cache["all"] if v[0].identity.day.isoformat() >= cache["from"]]


confirm.load_books = load


def collect(start, lo, hi):
    cache["from"] = start
    rows, run = confirm.build(args)
    return {(r["date"], r["a"], r["event"]): r for r in rows if lo <= r["date"][:7] <= hi}, run


warm, run = {}, None
for _, lo, hi in WINDOWS:
    warm.update(collect("2021-01-01", lo, hi)[0])
cold = {}
for w in WINDOWS:
    part, run = collect(*w)
    cold.update(part)


def report(name, rows):
    a, x, y, m = (np.array([float(r[c]) for r in rows]) for c in ("a", "x", "y", "m"))
    d = np.array([r["date"] for r in rows])
    t = np.array([r["tour"] for r in rows])
    z = args.a * a + args.b * x
    v = run.loss(z, y) - run.loss(a, y)
    f = lambda q: tuple(round(float(u), 5) for u in q)
    print(name, len(rows), "x 標準差", x.std().round(3), "混合−A", f(confirm.ci(v, d)),
          "混合−市場", f(confirm.ci(run.loss(z, y) - run.loss(m, y), d)),
          {u: f(confirm.ci(v[t == u], d[t == u])) for u in sorted(set(t))})
    return v


keys = [k for k, r in cold.items() if r["n"] >= 3 and k in warm]
report("冷啟動", [cold[k] for k in keys])
report("同一批・足熱身", [warm[k] for k in keys])
n = np.array([cold[k]["n"] for k in keys])
for lo, hi in ((3, 5), (6, 10), (11, 999)):
    sel = [k for k, c in zip(keys, n) if lo <= c <= hi]
    report(f"冷啟動 往績 {lo}–{hi}", [cold[k] for k in sel])
