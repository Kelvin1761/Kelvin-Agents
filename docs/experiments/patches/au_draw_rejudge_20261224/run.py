"""EXP-20261224-45 重判：規格見實驗記錄。  run.py TABLE_DIR OUT.json"""
import csv, glob, json, os, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.optimize import minimize

W = Path(__file__).resolve().parents[4]
S = W / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
for p in (S, S.parents[2] / "shared_racing", S.parents[2] / "shared_racing/scripts"):
    sys.path.insert(0, str(p))
from au_eval import _counts, _stage4_metric_rows  # noqa: E402
from model_evaluation_decision import evaluate_full_record  # noqa: E402
from au_racing_engine import draw as D  # noqa: E402

LIVE, WARM = "2026-11-02", 21
ROOT = (W / ".wongchoi_au_data_root").read_text().strip()
DIRS = {os.path.basename(d): d for d in glob.glob(ROOT + "/20*") + glob.glob(ROOT + "/Archive/**/20*", recursive=True) if os.path.isdir(d)}


def field(meeting, no):
    """→ ({馬號: 檔位}, 直路?, {馬號: 儲存 draw_feature})"""
    j = json.loads(Path(DIRS[meeting], f"Race_{no}_Logic.json").read_text())
    ra = j.get("race_analysis") or {}
    m = re.search(r"\d+", str(ra.get("distance") or ""))
    hs = {str(k): h for k, h in j["horses"].items() if isinstance(h, dict)}
    venue = str(ra.get("venue") or ra.get("track") or meeting)
    return ({k: h.get("barrier") for k, h in hs.items()}, D.is_straight(venue, int(m.group()) if m else None),
            {k: (h.get("python_auto") or {}).get("draw_feature") for k, h in hs.items()})


def nll(u, y):  # 頭三條件 log-loss
    m = u.max()
    return -(u[y] - (m + np.log(np.exp(u - m).sum()))).sum()


def fit(rows, k):
    f = lambda p: sum(nll(X @ p, y) for X, y in rows)  # noqa: E731
    return minimize(f, np.r_[.1, np.zeros(k - 1)], method="BFGS").x


def boot(v, days):
    v = np.array(v); g = defaultdict(list)
    for x, d in zip(v, days): g[d].append(x)
    s = np.array([sum(a) for a in g.values()]); n = np.array([len(a) for a in g.values()])
    i = np.random.default_rng(7).integers(0, len(s), (2000, len(s)))
    b = s[i].sum(1) / n[i].sum(1)
    return dict(n=len(v), delta=float(v.mean()), ci=[float(q) for q in np.quantile(b, [.025, .975])])


def main():
    R = defaultdict(list)
    for f in sorted(glob.glob(sys.argv[1] + "/au.*.csv")):
        for r in csv.DictReader(open(f)): R[r["race_id"]].append(r)
    races, skip, chk = [], defaultdict(int), []
    for rid, rows in R.items():
        _, meeting, no = rid.split("|")
        try:
            b, straight, stored = field(meeting, no)
        except (KeyError, OSError):
            skip["no_logic"] += 1; continue
        unit = [D.adjustments(list(b.values()), beta=1.0)]
        d = dict(zip(b, unit[0])) if not straight else dict.fromkeys(b, 0.0)
        if rows[0]["date"] >= LIVE:
            chk += [abs(D.BETA * d[r["horse_no"]] - stored[r["horse_no"]]) for r in rows if isinstance(stored.get(r["horse_no"]), (int, float))]
        rows = [r for r in rows if r["finish_pos"]]  # 冇名次＝退出或者冇賽果，唔入計算（檔位分照用全部馬計，同上線一樣）
        if not rows: skip["no_result"] += 1; continue
        x = np.array([d[r["horse_no"]] for r in rows])
        races.append(dict(id=rid, date=rows[0]["date"], x=x, pos=[int(float(r["finish_pos"])) for r in rows],
                          base=np.array([float(r["ability"]) for r in rows]) - D.BETA * x, no=[int(r["horse_no"]) for r in rows]))
    races.sort(key=lambda r: (r["date"], r["id"]))
    days = sorted({r["date"] for r in races})
    ok = [r for r in races if len(r["pos"]) >= 8 and sum(p <= 3 for p in r["pos"]) >= 3 and 1 in r["pos"] and r["x"].any()]
    info = dict(races=len(races), used=len(ok), skip=dict(skip), stored_check=dict(n=len(chk), max=max(chk or [0]), over_001=sum(c > .001 for c in chk)))
    print(info, flush=True)
    if "--check" in sys.argv: return
    for r in ok:
        r["y"] = np.array(r["pos"]) <= 3; r["b0"] = r["base"] - r["base"].mean()
    out, base, cand, betas = [], [], [], {}
    for day in days[WARM:]:
        tr = [r for r in ok if r["date"] < day]
        p = fit([(np.c_[r["b0"], r["x"]], r["y"]) for r in tr], 2)
        beta = D.BETA if day >= LIVE else p[1] / p[0]
        betas[day] = float(beta)
        t0 = fit([(r["b0"][:, None], r["y"]) for r in tr], 1)[0]
        t1 = fit([((r["b0"] + beta * r["x"])[:, None], r["y"]) for r in tr], 1)[0]
        for r in (r for r in ok if r["date"] == day):
            s1 = r["base"] + beta * r["x"]
            out.append((day, nll(t1 * (s1 - s1.mean()), r["y"]) - nll(t0 * r["b0"], r["y"])))
            for lst, s in ((base, r["base"]), (cand, s1)):
                lst.append(dict(date=day, rows=[dict(n=n, pos=q, ability=float(a)) for n, q, a in zip(r["no"], r["pos"], s)]))
    res = dict(info=info, betas={d: betas[d] for d in list(betas)[::10]}, seg={})
    sc = lambda r: r["ability"]  # noqa: E731
    for name, keep in (("all", lambda d: True), ("before_1102", lambda d: d < LIVE), ("from_1102", lambda d: d >= LIVE)):
        ix = [i for i, o in enumerate(out) if keep(o[0])]
        B, C = [base[i] for i in ix], [cand[i] for i in ix]
        v = evaluate_full_record(domain="au", mode="walk_forward_oos", dates=[r["date"] for r in B], leakage_audit_passed=True,
                                 baseline_rows=_stage4_metric_rows(B, sc), candidate_rows=_stage4_metric_rows(C, sc),
                                 ranking_metrics=("top3_capture_at5", "ndcg_at5", "top5_pairwise_auc"))
        res["seg"][name] = dict(top3_nll=boot([out[i][1] for i in ix], [out[i][0] for i in ix]), verdict=v["verdict"], reason=v["reason"],
            metrics={k: [round(100 * e[q], 3) for q in ("delta", "ci_low", "ci_high")] for g in ("primary", "ranking") for k, e in v["detail"][g].items()},
            counts=[_counts(B, sc), _counts(C, sc)])
    Path(sys.argv[2]).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float))
    for k, s in res["seg"].items(): print(k, s["top3_nll"], s["verdict"], s["reason"], s["metrics"])


main()
