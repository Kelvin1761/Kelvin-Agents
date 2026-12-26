#!/usr/bin/env python3
"""EXP-20261227-04。run.py BASE.json RESULTS.csv SNAPSHOTS.jsonl CACHE.json OUT.json"""
import bisect, collections, csv, importlib.util, json, re, sys
from pathlib import Path
import numpy as np
REPO = Path(__file__).resolve().parents[4]
SC = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
sys.path[:0] = [str(SC), str(REPO / ".agents/skills/shared_racing")]
spec = importlib.util.spec_from_file_location("L", SC / "au_logloss_ruler.py")
L = importlib.util.module_from_spec(spec); spec.loader.exec_module(L)
K, CLIP, WARM = 100.0, 2.0, 20
KIND = {"B": "Barrier", "F": "Field Size", "W": "Weight"}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def band(kind, v):
    if v is None:
        return None
    if kind == "Weight":
        v = round(v)
        return "< 50kg" if v <= 50 else "51 - 52kg" if v <= 52 else "53 - 54kg" if v <= 54 else "55 - 56kg" if v <= 56 else "57 - 58kg" if v <= 58 else "59kg+"
    edges = ([(3, "0 - 3"), (6, "4 - 6"), (10, "7 - 10"), (13, "11 - 13"), (16, "14 - 16")], "17+") if kind == "Barrier" else \
            ([(5, "1 - 5"), (7, "6 - 7"), (10, "8 - 10"), (12, "11 - 12"), (15, "13 - 15")], "16+")
    return next((name for hi, name in edges[0] if v <= hi), edges[1])


def counts(table):
    return {b: (c.get("starts") or 0, sum(c.get(k) or 0 for k in ("1st", "2nd", "3rd")))
            for b, c in ((table or {}).get("Last 12 Months") or {}).items()}


def load(path, cache):
    names = {k: norm(v.get("name")) for k, v in cache.items()}
    out = collections.defaultdict(dict)
    with open(path) as fh:
        for line in fh:
            r = json.loads(line); cs = r.get("contextual_stats")
            if not isinstance(cs, dict):
                continue
            who = names.get(r["key"]) or norm(r.get("name"))
            ov = ((cs.get("Overall Stats") or {}).get("default") or {}).get("12 Months") or {}
            n = ov.get("starts") or 0
            if who and n:
                out[(r["kind"], who)][r["captured_at"][:10]] = (sum(ov.get(k) or 0 for k in ("1st", "2nd", "3rd")) / n, n,
                                                                 {k: counts(cs.get(k)) for k in KIND.values()})
    return {k: sorted(v.items()) for k, v in out.items()}


def asof(rows, day):
    i = bisect.bisect_left(rows, day, key=lambda r: r[0]) - 1
    return rows[i][1] if i >= 0 else None


def national(snaps, day):
    """賽日之前每人最新快照合計：{(騎/練, 表, 段): 段上名率 − 整體上名率}"""
    tot, seg = collections.Counter(), collections.Counter()
    for (kind, _), rows in snaps.items():
        s = asof(rows, day)
        if not s:
            continue
        for t, bands in s[2].items():
            for b, (n, p) in bands.items():
                seg[kind, t, b, 0] += n; seg[kind, t, b, 1] += p; tot[kind, t, 0] += n; tot[kind, t, 1] += p
    return {(k, t, b): seg[k, t, b, 1] / n - tot[k, t, 1] / tot[k, t, 0] for (k, t, b, w), n in seg.items() if w == 0 and n}


def fit(X, y):
    V = np.column_stack([np.ones(len(X)), X]); th = np.zeros(V.shape[1])
    for _ in range(60):
        p = 1 / (1 + np.exp(-np.clip(V @ th, -30, 30))); w = p * (1 - p)
        st = np.linalg.solve((V * w[:, None]).T @ V + 1e-6 * np.eye(V.shape[1]), V.T @ (y - p)); th += st
        if np.abs(st).max() < 1e-8:
            break
    return th


def main():
    base = L.eligible(json.loads(Path(sys.argv[1]).read_text())["races"])
    people = {}
    for r in csv.DictReader(open(sys.argv[2], encoding="utf-8-sig")):
        w = re.match(r"[\d.]+", r["Weight"] or "")
        people[r["Date"], r["Race"], norm(r["Horse"])] = (norm(r["Jockey"]), norm(r["Trainer"]), float(w[0]) if w else None)
    snaps = load(sys.argv[3], json.loads(Path(sys.argv[4]).read_text()))
    by = collections.defaultdict(list)
    for i, r in enumerate(base):
        by[r["date"]].append(i)
    feats, cover, nat = [None] * len(base), collections.Counter(), {}
    for day in sorted(by):
        nat[day] = national(snaps, day)
        for i in by[day]:
            r = base[i]; F = np.full((len(r["rows"]), 6), np.nan)
            for h, x in enumerate(r["rows"]):
                j, t, kg = people.get((day, str(r["race"]), norm(x["name"])), (None, None, None))
                cover["n"] += 1; cover["joined"] += j is not None
                val = {"Barrier": x.get("barrier"), "Field Size": x.get("field_n") or r["field"], "Weight": kg}
                for a, (kind, who) in enumerate((("jockey", j), ("trainer", t))):
                    s = asof(snaps.get((kind, who)) or [], day)
                    cover[kind] += s is not None
                    if not s:
                        continue
                    for c, table in enumerate(KIND.values()):
                        b = band(table, val[table])
                        if b is None:
                            continue
                        n, p = s[2][table].get(b, (0, 0))
                        F[h, 2 * c + a] = 100 * ((p + K * s[0]) / (n + K) - s[0] - n / (n + K) * nat[day].get((kind, table, b), 0.0))
            for c in range(6):
                col = F[:, c]; ok = np.isfinite(col); col[~ok] = col[ok].mean() if ok.any() else 0.0; F[:, c] = col - col.mean()
            feats[i] = F
    print("覆蓋", {k: round(v / cover["n"], 3) for k, v in cover.items()}, "場", len(base), "日", len(by), min(by), max(by), flush=True)
    ability = [np.array([x["ability"] for x in r["rows"]], float) for r in base]
    y = [np.array([int(x["pos"] <= 3) for x in r["rows"]], float) for r in base]
    out = {}
    for arm, cols in {"B": [0, 1], "F": [2, 3], "W": [4, 5], "A": list(range(6))}.items():
        cand, X, Y, beta = [None] * len(base), [], [], np.zeros(len(cols))
        for k, day in enumerate(sorted(by)):
            if k >= WARM:
                th = fit(np.concatenate(X), np.concatenate(Y)); beta = np.clip(th[2:] / th[1], -CLIP, CLIP) if th[1] > 0 else np.zeros(len(cols))
            for i in by[day]:
                cand[i] = ability[i] + feats[i][:, cols] @ beta
            for i in by[day]:
                X.append(np.column_stack([ability[i] - ability[i].mean(), feats[i][:, cols]])); Y.append(y[i])
        C = [dict(r, rows=[dict(x, ability=float(v)) for x, v in zip(r["rows"], cand[i])]) for i, r in enumerate(base)]
        v = L.evaluate(base, C, nnull=100); v["beta_last"] = [round(float(b), 4) for b in beta]; out[arm] = v
        print(arm, v["verdict"], v["reason"], "Δll", v["dlogloss"], "null", v["beats_null_share"], "Gold", v["gold_pp"], "Good", v["good_pp"], "β", v["beta_last"], "p", v.get("p_dlogloss_ge0_boot"), flush=True)
    Path(sys.argv[5]).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float))


if __name__ == "__main__":
    main()
