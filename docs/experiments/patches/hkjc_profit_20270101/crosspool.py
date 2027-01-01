"""QIN／QPL 價對同刻獨贏池推算機率嘅期望值分佈；開跑前價有幾多保持到收市。唔讀賽果。"""
import glob, itertools, json, os
from datetime import datetime
import numpy as np
ROOT = os.path.expanduser("~/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing")
TH, E2, E3 = 1.085, .81, .65
ts = lambda s: datetime.fromisoformat(str(s).replace("Z", "+00:00"))
ok = lambda v: type(v) in (int, float) and v > 1
def probs(win):
    p = np.array(list(win.values())) ** -TH; p /= p.sum(); ks = [int(k) for k in win]; n = len(ks)
    a, b = p ** E2, p ** E3; A, B = a.sum(), b.sum(); q, qp = {}, {}
    for i, j in itertools.permutations(range(n), 2):
        x = p[i] * a[j] / (A - a[i]); k = tuple(sorted((ks[i], ks[j]))); q[k] = q.get(k, 0) + x
        for l in range(n):
            if l in (i, j): continue
            y = x * b[l] / (B - b[i] - b[j])
            for c in itertools.combinations(sorted((ks[i], ks[j], ks[l])), 2): qp[c] = qp.get(c, 0) + y
    return {"QIN": q, "QPL": qp}
pre, fin, move, over = {"QIN": [], "QPL": []}, {"QIN": [], "QPL": []}, {"QIN": [], "QPL": []}, []; n = 0
for f in sorted(glob.glob(ROOT + "/202*/HKJC_Exotic_Odds_History.json")):
    ex, w = json.load(open(f))["snapshots"], json.load(open(f.replace("Exotic_", "")))["snapshots"]
    W = sorted((ts(s["captured_at"]), s["races"]) for s in w if s.get("captured_at")) if w else []
    races = sorted({r for s in ex for r in s["races"]}, key=int)
    for r in races:
        got = {}
        for s in sorted(ex, key=lambda s: ts(s["captured_at"])):
            x = s["races"].get(r)
            if not x or any(k not in x for k in ("QIN", "QPL")): continue
            t = ts(s["captured_at"]); near = [q for q in W if abs((q[0] - t).total_seconds()) < 45 and r in q[1]]
            if not near: continue
            y = min(near, key=lambda q: abs((q[0] - t).total_seconds()))[1][r]; st = x["QIN"]["status"]
            if st != x["QPL"]["status"] or st != y.get("win_status"): continue
            try: gap = abs((ts(x["QIN"]["oddsLastUpdateTime"]) - ts(y["win_updated"])).total_seconds()), abs((ts(x["QPL"]["oddsLastUpdateTime"]) - ts(y["win_updated"])).total_seconds())
            except (KeyError, TypeError, ValueError): continue
            if max(gap) > 45: continue
            win = {k: v["win"] for k, v in y["runners"].items() if ok(v.get("win"))}
            if len(win) < 7 or len(win) + len(y.get("scratched") or []) < len(y["runners"]): continue
            got["pre" if st == "START_SELL" and y.get("pre_race") else "fin" if st == "STOP_SELL" else "x"] = (win, x)
        if "pre" not in got or "fin" not in got: continue
        if set(got["pre"][0]) != set(got["fin"][0]): continue
        n += 1; E = {}
        for k in ("pre", "fin"):
            win, x = got[k]; P = probs(win)
            for pool in P:
                for c, o in x[pool]["odds"].items():
                    c = tuple(int(z) for z in c.split(","))
                    if c in P[pool] and ok(o): E[k, pool, c] = (P[pool][c] * o - 1, P[pool][c], o)
        for (k, pool, c), v in E.items(): (pre if k == "pre" else fin)[pool].append(v[:2])
        for (k, pool, c), v in E.items():
            if k == "pre" and ("fin", pool, c) in E: move[pool].append((v[0], E["fin", pool, c][0], v[1], v[1] * E["fin", pool, c][2] - 1))
print("場", n)
for pool in ("QIN", "QPL"):
    for nm, d in (("開跑前最後一張", pre), ("收市", fin)):
        a = np.array(d[pool]); big = a[:, 1] >= (.02 if pool == "QIN" else .05)
        print(pool, nm, "組合", len(a), "較可能中嗰批", big.sum(), "期望值中位 %.1f%%" % (100 * np.median(a[big, 0])), "正數比例 %.1f%%" % (100 * (a[big, 0] > 0).mean()), ">10%% 比例 %.1f%%" % (100 * (a[big, 0] > .1).mean()))
    m = np.array(move[pool]); m = m[(m[:, 2] >= (.02 if pool == "QIN" else .05))]
    for cut in (0, .1, .2):
        s = m[m[:, 0] > cut]; print("  開跑前期望值 >%d%%：%d 注，每場 %.1f；收市後平均剩 %+.1f%%，仍為正 %.0f%%；只換收市組合價 %+.1f%%" % (100 * cut, len(s), len(s) / n, 100 * s[:, 1].mean() if len(s) else 0, 100 * (s[:, 1] > 0).mean() if len(s) else 0, 100 * s[:, 3].mean() if len(s) else 0))
