"""EXP-20270102-17：EXP-16 過往賠率實力嘅 2024 單次確認。只讀。

  confirm.py --mode dev2023|final2024 --walk 封存A.csv --mask 封存表.csv --db 副本.db --books 書價根 [--go-2024]

dev2023 只核接線；final2024 只准總指揮跑一次。兩個模式都唔會保留窗外行。
配對、身份、方向全部經 EXP-20270101-03 sources 純函數，唔用賽果。"""
import argparse
import collections
import csv
import datetime as dt
import hashlib
import importlib.util
import json
import math
import subprocess
import sys
import traceback
from contextlib import closing
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
for p in (ROOT / "tennis-wong-choi/src", HERE.parent / "tennis_market_20270101"):
    sys.path.insert(0, str(p))
K, MIN_PRIOR, MIN_TRAIN, GAP = 0.5, 3, 600, 14
MARKER = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-past-odds-2024-20270102/OPENED.json")
MAX_CONFLICT = 0.005                       # 書價同封存賽果矛盾嘅場一律剔走；任何一年多過呢個比例＝資料無效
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


def full_names(sources, raw, keys):
    """實力索引用書價完整縮寫（唔用得首字母嘅配對 key，免得兩位 Wang X 撞埋），次序跟 identity.names。"""
    sides = sorted((sources.name_key(str(raw[c] or ""), True), c[0], str(raw[c] or "")) for c in ("Winner", "Loser"))
    full = tuple(" ".join(n.casefold().split()).rstrip(".") for _, _, n in sides)       # 次序同 book_row 完全一樣
    if tuple(k for k, _, _ in sides) != tuple(keys):
        raise SystemExit("書價名次序同 identity 唔一致")
    return full if all(full) and full[0] != full[1] else None


def load_books(sources, root, end):
    """回傳 [(BookRow, 完整縮寫)]。"""
    from openpyxl import load_workbook
    rows = []
    for year in range(2022, int(end[:4]) + 1):
        for tour in ("ATP", "WTA"):
            wb = load_workbook(sources.book_path(Path(root), tour, year), read_only=True, data_only=True)
            try:
                it = wb.active.values
                head, season, names = next(it), [], []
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
                    names.append(full_names(sources, raw, season[-1].identity.names))
                sources.resolve_draws(season)
                rows += zip(season, names)
            finally:
                wb.close()
    return rows


def ci(v, groups, reps=4000, seed=20270102):
    _, i = np.unique(groups, return_inverse=True)
    s, n = np.bincount(i, v), np.bincount(i)
    j = np.random.default_rng(seed).integers(0, len(s), (reps, len(s)))
    return (float(v.mean()), *map(float, np.percentile(s[j].sum(1) / n[j].sum(1), [2.5, 97.5])))


def evaluate(rows, year, run, complete=True):
    """逐月擬合，只計 year。應計分集合先定好；有任何非有限值即停，唔會靜靜剔走。
    complete=False 只准開發期用：訓練未夠嘅頭幾個月唔計。"""
    day = np.array([r["date"] for r in rows])
    played = np.array([max(r["date"], r["book_day"]) for r in rows])
    month = np.array([d[:7] for d in day])
    a, m, x, y = (np.array([float(r[c]) for r in rows]) for c in ("a", "m", "x", "y"))
    ok = np.array([r["n"] >= MIN_PRIOR for r in rows])
    if not (np.isfinite(np.c_[a, m, x]).all() and np.isin(y, (0, 1)).all()):
        raise SystemExit("輸入有非有限值或者賽果唔係 0/1")
    za, zb, t = np.full(len(y), np.nan), np.full(len(y), np.nan), ok & (np.char.startswith(month, year))
    for mo in sorted(set(month[t])):
        first = dt.date.fromisoformat(mo + "-01")
        # 開始日早 14 日；兼且實際比賽日要早過測試月最早可能比賽日（書價可以早過開始日一日）
        tr = ok & (day < (first - dt.timedelta(GAP)).isoformat()) & (played < (first - dt.timedelta(1)).isoformat())
        te = t & (month == mo)
        if tr.sum() < MIN_TRAIN:
            if complete:
                raise SystemExit(f"{mo} 訓練場數不足")
            t &= month != mo
            continue
        za[te] = a[te] * run.fit(a[tr, None], y[tr])[0]
        zb[te] = np.c_[a, x][te] @ run.fit(np.c_[a, x][tr], y[tr])
    if not t.any() or not np.isfinite(np.c_[za, zb][t]).all():
        raise SystemExit("應計分場次有缺預測")
    L = {"A": run.loss(a[t], y[t]), "A縮放": run.loss(za[t], y[t]), "混合": run.loss(zb[t], y[t]),
         "市場": run.loss(m[t], y[t])}
    tour, day = np.array([r["tour"] for r in rows])[t], day[t]
    event = np.array([f"{r['tour']}|{r['event']}|{r['date'][:4]}" for r in rows])[t]
    out = {"計分": int(t.sum()), "合資格但唔夠過往價": int((~ok & np.char.startswith(month, year)).sum()),
           "loss": {k: float(v.mean()) for k, v in L.items()}}
    for p, q in (("混合", "A縮放"), ("混合", "A"), ("混合", "市場"), ("A", "市場")):
        d = L[p] - L[q]
        out[f"{p}−{q}|開始日"] = ci(d, day)
        out[f"{p}−{q}|賽會"] = ci(d, event)
        if q != "市場":
            for u in ("ATP", "WTA"):
                if (tour == u).any():
                    out[f"{p}−{q}|{u}"] = ci(d[tour == u], day[tour == u])
    return out


def verdict(o):
    keys = [f"混合−{q}|{g}" for q in ("A縮放", "A") for g in ("開始日", "賽會")] + ["混合−A|ATP", "混合−A|WTA"]
    if any(k not in o or not all(map(math.isfinite, o[k])) for k in keys):
        raise SystemExit("判決資料唔齊，無效（唔係過關亦唔係唔過）")
    if any(o[k][1] > 0 for k in keys[4:]):
        return "唔過：有一邊巡迴賽明顯變差"
    if max(o[k][2] for k in keys[:4]) < 0:
        return "過關"
    return "唔過：明顯變差" if o["混合−A|開始日"][1] > 0 else "唔過：分唔到"


def clear_of_training(start, played):
    """封存 A 只隔開始日 14 日重訓。訓練賽事最遲喺開始日 ≤ start−14，14 日內（連順延一日）打完即 ≤ start；
    所以只用實際遲過 start 先打嘅場次，唔使靠逐場配對核對。"""
    return played > start


def no_late_finish(played):
    """書價證實有賽事開始超過 14 日先打完 → 上面假設唔成立，出任何指標之前就停。"""
    late = [(mid, start, day) for mid, start, day in played
            if dt.date.fromisoformat(day) > dt.date.fromisoformat(start) + dt.timedelta(GAP)]
    if late:
        raise SystemExit(f"賽事超過 {GAP} 日先打完，資料無效：{late}")


def too_many_conflicts(checked, years):
    for year, n in collections.Counter(years).items():
        if n > MAX_CONFLICT * checked[year]:
            raise SystemExit(f"{year} 賽果矛盾 {n}/{checked[year]}，資料無效")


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
    pairs = sources.link(idents, [b.identity for b, _ in books])
    no_late_finish([(mid, walk[mid]["date"], books[j][0].identity.day.isoformat()) for mid, j in sorted(pairs.items())])
    ask, rows, clash, bad, checked, early = collections.defaultdict(list), [], [], set(), collections.Counter(), 0
    for mid, j in sorted(pairs.items()):
        (b, names), ident = books[j], idents[mid]
        if not b.completed:
            continue
        q = sources.primary(sources.aligned_prices(b, ident))[1]
        if q is None:
            continue
        checked[walk[mid]["date"][:4]] += 1          # 完賽兼有價嘅配對全部核結算，唔理有冇 v2
        try:
            sources.check_settlement(b, ident, int(float(walk[mid]["y"])))      # 配好之後先核
        except ValueError:
            clash.append(mid)
            bad.add(j)                     # 擬合、計分、實力同往績場數全部剔走
            continue
        day = b.identity.day.isoformat()
        if not names or not models[mid]["v2"]:
            continue
        if not clear_of_training(walk[mid]["date"], day):
            early += 1
            continue
        r = dict(date=walk[mid]["date"], y=walk[mid]["y"], a=walk[mid]["z_walk_forward"],
                 m=run.logit(devig(*q)), tour=ident.tour, event="|".join(map(str, b.identity.events)),
                 book_day=day)
        ask[r["date"]].append((r, names if ident.names[0] == b.identity.names[0] else names[::-1]))
        rows.append(r)
    # 實力：名次序跟正規化 key 排，唔涉及勝負；非完賽但有價嘅場次照更新（同 EXP-16）
    games = collections.defaultdict(list)
    for j, (b, names) in enumerate(books):
        if j in bad:
            continue
        q = sources.primary(b.prices)[1]
        if q is not None and names:
            p = devig(*q)
            games[b.identity.day.isoformat()].append((None, b.identity.tour, *names, p))
    rate = run.Rating(K)
    for day in sorted(set(games) | set(ask)):
        for r, names in ask[day]:
            r["x"], r["n"] = rate.diff(r["tour"], *names)
        rate.day(games[day])
    too_many_conflicts(checked, [walk[q]["date"][:4] for q in clash])
    print("配對可用", len(rows), "；核結算", dict(checked), "；賽果矛盾剔走", clash, "；開始日或之前打、剔走", early)
    return rows, run


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fingerprints(args):
    """輸入同程式指紋；開封前寫死喺 seal.json，唔啱即停。"""
    import sources
    files = {"walk": args.walk, "mask": args.mask, "db": args.db, "confirm.py": __file__, "run.py": load_run().__file__,
             "sources.py": sources.__file__}
    for y in (2022, 2023, 2024):
        for t in ("ATP", "WTA"):
            files[f"book {t} {y}"] = sources.book_path(Path(args.books), t, y)
    return {k: sha(v) for k, v in files.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=END, required=True)
    for k in ("--walk", "--mask", "--db", "--books"):
        ap.add_argument(k, required=True)
    ap.add_argument("--go-2024", action="store_true")
    ap.add_argument("--commit", help="覆核通過嘅完整 commit")
    ap.add_argument("--seal", type=Path, help="只計指紋（唔計任何指標）")
    args = ap.parse_args()
    if args.seal:
        args.seal.write_text(json.dumps(fingerprints(args), indent=1, ensure_ascii=False))
        return
    final = args.mode == "final2024"
    if final:
        if not args.go_2024:
            raise SystemExit("2024 只准總指揮登記後開一次（--go-2024）")
        git = ["git", "-C", str(ROOT)]
        if subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True, check=True).stdout.strip():
            raise SystemExit("工作區有未提交改動")
        head = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        if head != args.commit:
            raise SystemExit("唔係覆核通過嗰個 commit")
        if fingerprints(args) != json.loads((HERE / "seal.json").read_text()):
            raise SystemExit("輸入或者程式同封印唔同")
        MARKER.parent.mkdir(exist_ok=True)
        with MARKER.open("x") as f:                   # 固定位置；已開過即停
            json.dump({"commit": head, "opened": dt.datetime.now().isoformat()}, f)
    try:
        rows, run = build(args)
        out = evaluate(rows, END[args.mode][:4], run, complete=final)
        if final:
            out["判決"] = verdict(out)
    except BaseException:
        if final:
            MARKER.with_suffix(".error.txt").write_text(traceback.format_exc())
        raise
    if final:
        MARKER.with_suffix(".result.json").write_text(json.dumps(dict(out, commit=head), indent=1, ensure_ascii=False))
    for k, v in out.items():
        print(k, tuple(round(z, 5) for z in v) if isinstance(v, tuple) else v)


if __name__ == "__main__":
    main()
