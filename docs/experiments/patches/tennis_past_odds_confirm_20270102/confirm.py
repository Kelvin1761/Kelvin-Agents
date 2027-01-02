"""EXP-20270102-17：EXP-16 過往賠率實力嘅 2024 單次確認。只讀。

  confirm.py --mode dev2023|final2024 --walk 封存A.csv --mask 封存表.csv --db 副本.db --books 書價根 [--go-2024]

dev2023 只核接線；final2024 只准總指揮跑一次。兩個模式都唔會保留窗外行。
配對、身份、方向全部經 EXP-20270101-03 sources 純函數，唔用賽果。"""
import argparse
import collections
import csv
import datetime as dt
import importlib.util
import math
import sys
from contextlib import closing
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
for p in (ROOT / "tennis-wong-choi/src", HERE.parent / "tennis_market_20270101"):
    sys.path.insert(0, str(p))
K, MIN_PRIOR, MIN_TRAIN, GAP = 0.5, 3, 600, 14
END = {"dev2023": "2023-12-31", "final2024": "2024-12-31"}


def load_run():
    """EXP-16 嘅 run.py；按路徑載入，避開 sources 用緊嘅另一個 run。"""
    spec = importlib.util.spec_from_file_location("past_odds_run", HERE.parent / "tennis_past_odds_20270102/run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def clipped(path, columns, lo, hi):
    """日期唔喺窗內嘅行即棄，唔保留、唔計數。"""
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            if lo <= r["date"] <= hi:
                yield {k: r[k] for k in columns}


def load_books(sources, root, end):
    from openpyxl import load_workbook
    rows = []
    for year in range(2022, int(end[:4]) + 1):
        for tour in ("ATP", "WTA"):
            wb = load_workbook(sources.book_path(Path(root), tour, year), read_only=True, data_only=True)
            try:
                it = wb.active.values
                head, season = next(it), []
                for v in it:
                    raw = dict(zip(head, v))
                    d = raw.get("Date")
                    if d is None and not any(raw.values()):
                        continue
                    if not isinstance(d, (dt.datetime, dt.date)):
                        raise SystemExit("書價日期唔啱")
                    d = d.date() if isinstance(d, dt.datetime) else d
                    if not "2021-12-20" <= d.isoformat() <= end:
                        raise SystemExit(f"書價窗外日期 {d}")
                    season.append(sources.book_row(raw, tour, score=True))
                sources.resolve_draws(season)
                rows += season
            finally:
                wb.close()
    return rows


def ci(v, groups, reps=4000, seed=20270102):
    _, i = np.unique(groups, return_inverse=True)
    s, n = np.bincount(i, v), np.bincount(i)
    j = np.random.default_rng(seed).integers(0, len(s), (reps, len(s)))
    return (float(v.mean()), *map(float, np.percentile(s[j].sum(1) / n[j].sum(1), [2.5, 97.5])))


def evaluate(rows, year, run):
    """rows：date,y,a,m,x(已有 ≥3 場),n,tour,event；逐月擬合，只計 year。"""
    day = np.array([r["date"] for r in rows])
    month = np.array([d[:7] for d in day])
    a, m, x, y = (np.array([float(r[c]) for r in rows]) for c in ("a", "m", "x", "y"))
    ok = np.array([r["n"] >= MIN_PRIOR for r in rows])
    za, zb = np.full(len(y), np.nan), np.full(len(y), np.nan)
    for mo in sorted({q for q in month if q[:4] == year}):
        cut = (dt.date.fromisoformat(mo + "-01") - dt.timedelta(GAP)).isoformat()
        tr, te = ok & (day < cut), ok & (month == mo)
        if tr.sum() < MIN_TRAIN or not te.any():
            continue
        za[te] = a[te] * run.fit(a[tr, None], y[tr])[0]
        zb[te] = np.c_[a, x][te] @ run.fit(np.c_[a, x][tr], y[tr])
    t = np.isfinite(zb)
    L = {"A": run.loss(a, y), "A縮放": run.loss(za, y), "混合": run.loss(zb, y), "市場": run.loss(m, y)}
    tour = np.array([r["tour"] for r in rows])
    event = np.array([f"{r['tour']}|{r['event']}|{r['date'][:4]}" for r in rows])
    out = {"n": int(t.sum()), "paired": int((np.char.startswith(day, year)).sum()),
           "loss": {k: float(v[t].mean()) for k, v in L.items()}}
    for p, q in (("混合", "A縮放"), ("混合", "A"), ("混合", "市場"), ("A", "市場")):
        d = L[p] - L[q]
        out[f"{p}−{q}|開始日"] = ci(d[t], day[t])
        out[f"{p}−{q}|賽會"] = ci(d[t], event[t])
        if q != "市場":
            for u in ("ATP", "WTA"):
                s = t & (tour == u)
                if s.any():
                    out[f"{p}−{q}|{u}"] = ci(d[s], day[s])
    return out


def verdict(o):
    need = [o[f"混合−{q}|{g}"][2] for q in ("A縮放", "A") for g in ("開始日", "賽會")]
    if not all(map(math.isfinite, need)):
        raise SystemExit("結果唔完整")
    if any(o.get(f"混合−A|{u}", (0, 0, 0))[1] > 0 for u in ("ATP", "WTA")):
        return "唔過：有一邊巡迴賽明顯變差"
    if max(need) < 0:
        return "過關"
    return "唔過：明顯變差" if o["混合−A|開始日"][1] > 0 else "唔過：分唔到"


def build(args):
    import sources
    run = load_run()
    from tennis_wc.model.market import devig
    end = END[args.mode]
    walk = {}
    for r in clipped(args.walk, ("match_id", "date", "y", "z_walk_forward"), "2023-01-01", end):
        mid = int(r["match_id"])
        if mid in walk:
            raise SystemExit(f"重複 {mid}")
        walk[mid] = r
    models = {}
    for r in clipped(args.mask, ("match_id", "date", "y", "has_v2", "subject_id", "other_id", "tour", "surface"),
                     "2023-01-01", end):
        mid = int(r["match_id"])
        if mid not in walk:
            continue
        if mid in models or r["date"] != walk[mid]["date"] or float(r["y"]) != float(walk[mid]["y"]):
            raise SystemExit(f"封存表同 A 唔一致 {mid}")
        models[mid] = dict(day=dt.date.fromisoformat(r["date"]), tour=r["tour"], surface=r["surface"],
                           sides=(int(r["subject_id"]), int(r["other_id"])), v2=r["has_v2"] == "1")
    if set(models) != set(walk):
        raise SystemExit("封存表缺場")
    books = load_books(sources, args.books, end)
    with closing(sources.open_ro(args.db)) as conn:
        idents = sources.identities(conn, models, False)
    pairs = sources.link(idents, [b.identity for b in books])
    # 實力：名已由 book_row 正規化同排序，唔涉及勝負
    games = collections.defaultdict(list)
    for b in books:
        q = sources.primary(b.prices)[1]
        if q is not None:
            p = devig(*q)
            games[b.identity.day.isoformat()].append((None, b.identity.tour, *b.identity.names, p))
    ask, rows = collections.defaultdict(list), []
    for mid, j in sorted(pairs.items()):
        b, ident = books[j], idents[mid]
        if not b.completed or not models[mid]["v2"]:
            continue
        q = sources.primary(sources.aligned_prices(b, ident))[1]
        if q is None:
            continue
        sources.check_settlement(b, ident, int(float(walk[mid]["y"])))      # 配好之後先核；唔啱即停
        r = dict(date=walk[mid]["date"], y=walk[mid]["y"], a=walk[mid]["z_walk_forward"],
                 m=run.logit(devig(*q)), tour=ident.tour, event=b.identity.events[0])
        ask[min(r["date"], b.identity.day.isoformat())].append((r, ident))
        rows.append(r)
    rate = run.Rating(K)
    for day in sorted(set(games) | set(ask)):
        for r, ident in ask[day]:
            r["x"], r["n"] = rate.diff(ident.tour, *ident.names)
        rate.day(games[day])
    return rows, run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=END, required=True)
    for k in ("--walk", "--mask", "--db", "--books"):
        ap.add_argument(k, required=True)
    ap.add_argument("--go-2024", action="store_true")
    args = ap.parse_args()
    if args.mode == "final2024" and not args.go_2024:
        raise SystemExit("2024 只准總指揮登記後開一次（--go-2024）")
    rows, run = build(args)
    out = evaluate(rows, END[args.mode][:4], run)
    for k, v in out.items():
        print(k, tuple(round(z, 5) for z in v) if isinstance(v, tuple) else v)
    if args.mode == "final2024":
        print("判決：", verdict(out))


if __name__ == "__main__":
    main()
