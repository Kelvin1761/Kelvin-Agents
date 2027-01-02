"""EXP-20270102-16：過往賽事市場勝算砌球員實力，加入新模型 A。只讀；只用 2022–2023。
用法：run.py ROWS.csv BOOKS_DIR"""
import collections
import csv
import datetime as dt
import glob
import math
import sys

import numpy as np
import openpyxl

KS = (0.1, 0.2, 0.3, 0.5, 0.7, 0.9)      # 只用 2022 揀
MIN_TRAIN = 600
MIN_PRIOR = 3                             # 雙方最少過往有價場數


def logit(p):
    return math.log(p / (1 - p))


def sig(z):
    return 1 / (1 + np.exp(-z))


def books(root):
    out = []
    for tour in ("atp", "wta"):
        for year in (2022, 2023):
            (path,) = glob.glob(f"{root}/**/tennisdata_{tour}_{year}.xlsx", recursive=True)
            ws = openpyxl.load_workbook(path, read_only=True, data_only=True).active
            it = ws.iter_rows(values_only=True)
            head = [str(h).strip() for h in next(it)]
            for raw in it:
                r = dict(zip(head, raw))
                if not isinstance(r.get("Date"), dt.datetime):
                    continue
                day = r["Date"].date().isoformat()
                if not "2021-12-20" <= day <= "2023-12-31":
                    raise SystemExit("窗外日期 " + day)
                for a, b in (("PSW", "PSL"), ("AvgW", "AvgL")):
                    try:
                        w, l = float(r[a]), float(r[b])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if w > 1 and l > 1:
                        p = (1 / w) / (1 / w + 1 / l)
                        out.append((day, tour, str(r["Winner"]).strip(), str(r["Loser"]).strip(), p))
                        break
    return sorted(out)


class Rating:
    def __init__(self, k):
        self.k, self.t, self.n = k, collections.defaultdict(float), collections.Counter()

    def day(self, games):                 # 同日全部用開日前實力，先計後改
        ch = collections.defaultdict(float)
        for _, tour, w, l, p in games:
            a, b = (tour, w), (tour, l)
            e = self.k * (logit(p) - (self.t[a] - self.t[b])) / 2
            ch[a] += e
            ch[b] -= e
            self.n[a] += 1
            self.n[b] += 1
        for q, v in ch.items():
            self.t[q] += v

    def diff(self, tour, w, l):
        a, b = (tour, w), (tour, l)
        return self.t[a] - self.t[b], min(self.n[a], self.n[b])


def fit(X, y):
    b = np.zeros(X.shape[1])
    for _ in range(100):
        p = sig(X @ b)
        step = np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X, X.T @ (y - p))
        b += step
        if abs(step).max() < 1e-10:
            return b
    raise SystemExit("未收斂")


def loss(z, y):
    return np.logaddexp(0, z) - y * z


def ratings_at(games, k, want):
    """want: {index: (截止日, tour, w, l)} → 只用嚴格早過截止日嘅賽事。"""
    by = collections.defaultdict(list)
    for g in games:
        by[g[0]].append(g)
    ask = collections.defaultdict(list)
    for i, v in want.items():
        ask[v[0]].append((i, v))
    r, out = Rating(k), {}
    for day in sorted(set(by) | set(ask)):
        for i, (_, tour, w, l) in ask[day]:
            out[i] = r.diff(tour, w, l)
        r.day(by[day])
    return out


def ci(v, days, seed=20270102, reps=4000):
    _, i = np.unique(days, return_inverse=True)
    s, n = np.bincount(i, v), np.bincount(i)
    j = np.random.default_rng(seed).integers(0, len(s), (reps, len(s)))
    return float(v.mean()), *np.percentile(s[j].sum(1) / n[j].sum(1), [2.5, 97.5])


def main(rows_path, root):
    G = books(root)
    # k 只用 2022 年 7–12 月賽果揀
    sel = {i: (g[0], g[1], g[2], g[3]) for i, g in enumerate(G) if "2022-07-01" <= g[0] <= "2022-12-31"}
    score = {}
    for k in KS:
        d = ratings_at(G, k, sel)
        x = np.array([v[0] for v in d.values() if v[1] >= MIN_PRIOR])
        x = np.r_[x, -x]                  # 勝方固定喺前，正反兩邊都放，免得偷睇
        y = np.r_[np.ones(len(x) // 2), np.zeros(len(x) // 2)]
        score[k] = float(loss(fit(x[:, None], y)[0] * x, y).mean())
    k = min(score, key=score.get)
    print("2022 揀 k", {a: round(b, 5) for a, b in score.items()}, "→", k)
    key = collections.defaultdict(list)
    for g in G:
        key[g[0]].append(g)
    R = [r for r in csv.DictReader(open(rows_path, newline="")) if r["p_mkt"] not in ("", "nan")]
    if max(r["date"] for r in R) > "2023-12-31":
        raise SystemExit("窗外")
    use, want, late, bad = [], {}, {}, 0
    for r in R:
        pm = float(r["p_mkt"])
        hit = [(g, s) for g in key[r["book_day"]] for s, q in ((1, g[4]), (-1, 1 - g[4])) if abs(q - pm) < 1e-9]
        hit = [(g, s) for g, s in hit if (s == 1) == (r["y"] in ("1", "1.0"))]   # 只用嚟認返同一行
        if len(hit) != 1:
            bad += 1
            continue
        g, s = hit[0]
        i = len(use)
        use.append((r, s))
        want[i] = (min(r["date"], r["book_day"]), g[1], g[2], g[3])
        late[i] = (r["book_day"], g[1], g[2], g[3])
    print("對到", len(use), "對唔到／重複", bad)
    a = np.array([float(r["a"]) for r, _ in use])
    m = np.array([logit(float(r["p_mkt"])) for r, _ in use])
    y = np.array([float(r["y"]) for r, _ in use])
    day = np.array([r["date"] for r, _ in use])
    sg = np.array([s for _, s in use])
    for name, w in (("主判：只用賽事開始日前嘅賠率", want), ("敏感度：用到比賽日前一日", late)):
        d = ratings_at(G, k, w)
        x = np.array([d[i][0] for i in range(len(use))]) * sg
        x = np.where(np.array([d[i][1] for i in range(len(use))]) >= MIN_PRIOR, x, np.nan)
        ok = np.isfinite(x)
        za, zb, zc, tested = np.full(len(y), np.nan), np.full(len(y), np.nan), np.full(len(y), np.nan), []
        for mo in sorted({q[:7] for q in day}):
            cut = (dt.date.fromisoformat(mo + "-01") - dt.timedelta(14)).isoformat()
            tr, te = ok & (day < cut), ok & (np.array([q[:7] for q in day]) == mo)
            if tr.sum() < MIN_TRAIN or not te.any():
                continue
            za[te] = a[te] * fit(a[tr, None], y[tr])[0]
            zb[te] = np.c_[a, x][te] @ fit(np.c_[a, x][tr], y[tr])
            zc[te] = x[te] * fit(x[tr, None], y[tr])[0]
            tested.append(mo)
        t = np.isfinite(zb)
        print("==", name, "有實力分", int(ok.sum()), "計分", int(t.sum()), tested)
        L = {"A": loss(a, y), "A縮放": loss(za, y), "混合": loss(zb, y), "純實力": loss(zc, y), "市場": loss(m, y)}
        print("log-loss", {q: round(float(v[t].mean()), 5) for q, v in L.items()})
        for p, q in (("混合", "A縮放"), ("混合", "A"), ("純實力", "A"), ("混合", "市場"), ("A", "市場")):
            print(f"{p} − {q} %+.5f [%+.5f, %+.5f]" % ci((L[p] - L[q])[t], day[t]))
        b = fit(np.c_[m, np.where(ok, zb, 0) - m][t], y[t])
        print("市場以外增量係數（混合−市場）", round(float(b[1]), 3))


if __name__ == "__main__":
    main(*sys.argv[1:])
