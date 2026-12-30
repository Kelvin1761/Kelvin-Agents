#!/usr/bin/env python3
"""EXP-20261224-35：網球 Elo 去重／合併身份對現行。唯讀資料庫，全部喺記憶體計。"""
import bisect
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tennis-wong-choi/src"))
from tennis_wc.model.elo_calibration import elo_k_factor  # noqa: E402
from tennis_wc.model.features.elo import elo_probability  # noqa: E402

DB = "/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db"
TE = "tennisexplorer"
SHORT = re.compile(r" [A-Z]\.( ?-?[A-Z]\.)*$")
START, END = "2026-02-01", "2026-11-30"


def load():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute("""SELECT match_date, COALESCE(source_match_ref, provider_match_id), source_provider, player_id, opponent_id, lower(surface), tour, tournament_level, tournament_external_id
        FROM player_match_history WHERE source_provider IN ('jeff_sackmann','tennismylife_history','tennisexplorer') AND won=1
        AND history_status='ACTIVE' AND player_id<>opponent_id AND match_date<=? ORDER BY 1, 2""", (END,)).fetchall()
    names = {i: (n, t) for i, n, t in con.execute("SELECT id, name, tour FROM players")}
    con.close()
    rows = [dict(zip(("day", "ref", "src", "w", "l", "surface", "tour", "level", "ev"), r), d=date.fromisoformat(r[0]).toordinal()) for r in rows]
    for r, cut in zip(rows, cutoffs(rows)[0]):
        r["cut"] = cut
    return rows, names


def twins(rows):
    """{重複嗰行位置: 保留嗰行位置}。一對一，贏家輸家都要一樣。"""
    groups = defaultdict(list)
    for i, r in enumerate(rows):
        groups[(r["w"], r["l"])].append(i)
    out = {}
    for idx in groups.values():
        base = []
        for i in (i for i in idx if rows[i]["src"] != TE):
            twin = next((j for j in base if rows[j]["src"] != rows[i]["src"] and abs(rows[i]["d"] - rows[j]["d"]) <= 1 and j not in out.values()), None)
            if twin is None:
                base.append(i)
            else:
                out[i] = twin
        free = [i for i in idx if rows[i]["src"] == TE]
        for j in base:
            k = next((k for k in free if -1 <= rows[k]["d"] - rows[j]["d"] <= 13), None)
            if k is not None:
                free.remove(k)
                out[j] = k                                      # 留實際日期嗰行
    return out


def event_key(r):
    return r["src"], r["ev"], r["day"][:4]


def cutoffs(rows):
    """Unverified event instances cannot date a target or vote on another source's date."""
    spans = {}
    for r in rows:
        key, day = event_key(r), r["d"]
        lo, hi = spans.get(key, (day, day))
        spans[key] = min(lo, day), max(hi, day)
    verified = {key for key, (lo, hi) in spans.items() if key[1] and hi - lo <= 13}
    indices = [i for i, r in enumerate(rows) if event_key(r) in verified]
    inferred, mixed = _linked_cutoffs([rows[i] for i in indices])
    result = [None] * len(rows)
    for i, day in zip(indices, inferred):
        result[i] = day
    return result, mixed


def _linked_cutoffs(rows):
    """每行嘅截數日 = 賽事開始日。2026 年 tennismylife 部分賽事用實際日期、Sackmann 用開始日，用自己個日子截會見到今場甚至後面輪次嘅賽果。"""
    ident = [event_key(r) for r in rows]
    start, size, links = {}, Counter(ident), defaultdict(list)
    for r, e in zip(rows, ident):
        start[e] = min(start.get(e, r["d"]), r["d"])
    by, own = defaultdict(list), {}
    for i, r in enumerate(rows):
        by[(r["w"], r["l"])].append(i)
    for idx in by.values():
        for i in idx:
            near = [j for j in idx if rows[j]["src"] != rows[i]["src"] and abs(rows[j]["d"] - rows[i]["d"]) <= 13]
            for j in near:
                links[ident[i]].append((ident[j], start[ident[j]] if rows[j]["src"] != TE else rows[j]["d"]))
                own[i] = min(own.get(i, rows[i]["d"]), rows[j]["d"])
    first = dict(start)
    for e, found in links.items():
        other, n = Counter(x for x, _ in found).most_common(1)[0]
        if n >= max(2, .2 * size[e]):                              # 個別撞名唔算同一賽事
            first[e] = min([start[e], *(d for x, d in found if x == other)])
    return [min(first[e] if e[0] != TE else r["d"], own.get(i, r["d"])) for i, (r, e) in enumerate(zip(rows, ident))], {e for e in links if e[0] == TE}


def dedupe(rows):
    gone, kept = twins(rows), []
    fill = {keep: rows[i]["surface"] for i, keep in gone.items() if rows[i]["surface"]}
    for i, r in enumerate(rows):
        if i not in gone:
            kept.append({**r, "surface": r["surface"] or fill.get(i)})
    return kept, len(gone)


def key(name):
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower().replace("-", " ").split()


def identities(rows, names):
    full = defaultdict(set)
    for i, (name, tour) in names.items():
        if not SHORT.search(name) and "/" not in name:
            t = key(name)
            for k in range(1, len(t)):
                full[(" ".join(t[k:]), t[0][0], tour)].add(i)
    candidate = {}
    for i, (name, tour) in names.items():
        if SHORT.search(name) and "/" not in name:
            t = key(name)
            found = full.get((" ".join(t[:-1]), t[-1][0], tour), ()) if len(t) > 1 else ()
            if len(found) == 1:
                candidate[i] = next(iter(found))
    by = defaultdict(list)
    for r in rows:
        if r["src"] != TE:
            by[(r["w"], r["l"])].append(r["d"])
    proof = Counter()
    for r in rows:
        if r["src"] == TE and (r["w"] in candidate or r["l"] in candidate):
            if any(-1 <= r["d"] - d <= 13 for d in by.get((candidate.get(r["w"], r["w"]), candidate.get(r["l"], r["l"])), ())):
                proof.update(x for x in (r["w"], r["l"]) if x in candidate)
    return {i: candidate[i] for i in proof}


def ratings(rows):
    """現行 `build_sackmann_elo` 同一條數：逐場更新，記低每場之前嘅評分。"""
    overall, surf = defaultdict(lambda: 1500.0), {}
    n, ns, log = Counter(), Counter(), defaultdict(list)
    for r in rows:
        w, l_, s = r["w"], r["l"], r["surface"]
        p = elo_probability(overall[w], overall[l_])
        pre = overall[w], overall[l_]
        for who, sign in ((w, 1), (l_, -1)):
            log[(who, "")].append((r["d"], overall[who]))
            overall[who] += sign * elo_k_factor(n[who]) * (1 - p)
        if s:
            a, b = surf.get((w, s), pre[0]), surf.get((l_, s), pre[1])
            q = elo_probability(a, b)
            for who, now, sign in ((w, a, 1), (l_, b, -1)):
                log[(who, s)].append((r["d"], now))
                surf[(who, s)] = now + sign * elo_k_factor(ns[(who, s)]) * (1 - q)
                ns[(who, s)] += 1
        n[w] += 1
        n[l_] += 1
    return log


def before(log, who, surface, d):
    seq = log.get((who, surface), ())
    i = bisect.bisect_left(seq, (d, -1e9))
    return seq[i - 1][1] if i else None


def predict(log, targets, ids):
    out = []
    for r in targets:
        if r["cut"] is None:
            out.append((np.nan, np.nan))
            continue
        w, l_ = ids.get(r["w"], r["w"]), ids.get(r["l"], r["l"])
        a, b = before(log, w, "", r["cut"]), before(log, l_, "", r["cut"])
        sa, sb = (before(log, x, r["surface"], r["cut"]) for x in (w, l_)) if r["surface"] else (None, None)
        out.append((np.nan if a is None or b is None else elo_probability(a, b),
                    np.nan if a is None or b is None else elo_probability(sa if sa is not None else a, sb if sb is not None else b)))
    return np.clip(np.asarray(out).reshape(-1, 2), .02, .98)


def compare(p, q, week, seed=20261224):
    """q − p 嘅 log-loss（負＝候選好）；按週 bootstrap。"""
    delta = np.log(p) - np.log(q)
    g = np.unique(week, return_inverse=True)[1]
    total, size = np.bincount(g, delta), np.bincount(g)
    pick = np.random.default_rng(seed).integers(0, len(size), (4000, len(size)))
    boot = total[pick].sum(1) / size[pick].sum(1)
    return dict(n=len(delta), base=float(-np.log(p).mean()), delta=float(delta.mean()), lo=float(np.quantile(boot, .025)), hi=float(np.quantile(boot, .975)), p=float((1 + (boot >= 0).sum()) / 4001))


def slope(p):
    z, b = np.log(p / (1 - p)), 1.
    for _ in range(50):
        q = 1 / (1 + np.exp(-b * z))
        b += ((1 - q) * z).sum() / (q * (1 - q) * z * z).sum()
    return b


def target_sets(rows, names, mixed, duplicates):
    gone = set(duplicates.values())
    repeat = {i for i, j in duplicates.items() if rows[i]["src"] != TE and rows[j]["src"] != TE}
    once, seen = [], defaultdict(list)
    for i, r in enumerate(rows):
        if START <= r["day"] <= END and r["src"] != TE and r["cut"] is not None and i not in repeat:
            pair = (r["w"], r["l"])
            if all(abs(r["cut"] - c) > 6 or s == r["src"] for c, s in seen[pair]):
                once.append(r)
            seen[pair].append((r["cut"], r["src"]))
    return {"主要": once,
            "只得低級來源": [r for i, r in enumerate(rows) if r["src"] == TE and r["cut"] is not None and event_key(r) not in mixed and i not in gone and START <= r["day"] <= END and "/" not in names[r["w"]][0] + names[r["l"]][0]]}


def main():
    rows, names = load()
    clean, removed = dedupe(rows)
    ids = identities(rows, names)
    merged_rows = [{**r, "w": ids.get(r["w"], r["w"]), "l": ids.get(r["l"], r["l"])} for r in rows]
    merged, removed2 = dedupe([r for r in merged_rows if r["w"] != r["l"]])
    print("行", len(rows), "去重移走", removed, "合併身份", len(ids), "合併後移走", removed2, flush=True)
    logs = dict(B0=(ratings(rows), {}), D1=(ratings(clean), {}), D2=(ratings(merged), ids))
    mixed = cutoffs(rows)[1]
    print("2026 主體截數日提早咗", sum(r["cut"] is not None and r["cut"] < r["d"] for r in rows if START <= r["day"] <= END and r["src"] != TE), flush=True)
    sets = target_sets(rows, names, mixed, twins(rows))
    result = dict(rows=len(rows), removed=removed, identities=len(ids), removed_merged=removed2)
    for label, targets in sets.items():
        if not targets:
            result[label] = dict(targets=0, status="no verified targets")
            continue
        P = {k: predict(log, targets, m) for k, (log, m) in logs.items()}
        have = {k: float(np.isfinite(v[:, 0]).mean()) for k, v in P.items()}
        ok = np.all([np.isfinite(v[:, 0]) for v in P.values()], axis=0)
        if not ok.any():
            result[label] = dict(targets=len(targets), coverage=have, status="no paired predictions")
            continue
        week, day = np.array([r["d"] // 7 for r in targets]), np.array([r["day"] for r in targets])
        level = np.array([r["level"] or "" for r in targets])
        out = dict(targets=len(targets), coverage=have)
        for col, kind in enumerate(("整體", "場地")):
            for a, b in (("B0", "D1"), ("B0", "D2"), ("D1", "D2")):
                out[f"{kind} {b}−{a}"] = compare(P[a][ok, col], P[b][ok, col], week[ok])
        early, late = ok & (day < "2026-07-01"), ok & (day >= "2026-07-01")
        if early.any() and late.any():
            cal = {k: 1 / (1 + np.exp(-slope(v[early, 0]) * np.log(v[late, 0] / (1 - v[late, 0])))) for k, v in P.items()}
            for b in ("D1", "D2"):
                out[f"校準後 {b}−B0"] = compare(cal["B0"], cal[b], week[late])
        for b in ("D1", "D2"):
            for lv, n in Counter(level[ok]).most_common(6):
                if n >= 300:
                    q = ok & (level == lv)
                    out[f"{lv} {b}−B0"] = compare(P["B0"][q, 0], P[b][q, 0], week[q])
        out["斜率"] = {k: float(slope(v[ok, 0])) for k, v in P.items()}
        result[label] = out
        print(label, json.dumps(out, ensure_ascii=False, indent=1), flush=True)
    Path(sys.argv[1]).write_text(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
