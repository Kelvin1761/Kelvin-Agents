"""EXP-20261223-21 砌四份 dev 表（本機）。用法：build.py <out_dir>。輸出 <domain>.csv.gz：day,unit,y,b1[,b2]＋特徵；冇名、冇今仗賽馬賠率。"""
import collections, glob, gzip, json, os, sqlite3, sys
from datetime import datetime
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parents[4]; H = Path.home(); S = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch"); out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
def save(name, d, hi):
    assert d.day.max() <= hi, (name, d.day.max()); d = d.copy()
    d["unit"] = d.groupby("unit", sort=False).ngroup(); d = d.rename(columns=dict(day="date"))   # 保留真日期，畀上載閘核對 dev 截止
    (out / name).mkdir(exist_ok=True)
    d = d.round(5); n = -(-len(d) // 7000)   # 拆細，過上載閘嘅文字掃描上限
    for i in range(n): d.iloc[i * 7000:(i + 1) * 7000].to_csv(out / name / f"{name}.{i}.csv.gz", index=False)
     print(name, len(d), "行", d.date.nunique(), "日", d.unit.nunique(), "場", round(d.y.mean(), 4), "特徵", d.shape[1] - 4, flush=True)
def field(d):
    d["b2"] = np.log(3 / (d.groupby("unit").y.transform("size").clip(lower=4) - 3)); d["b1"] = d.b1 - d.groupby("unit").b1.transform("mean"); return d
# HKJC
rows = []; rid = 0
for l in open(S / "hkjc-surface-credit-20261222/f50blend/x_base.jsonl"):
    x = json.loads(l)
    if "horses" in x: rid += 1   # 特徵檔 race = 四季流水號
    if "horses" not in x or not "2021-09-01" <= x["date"] <= "2024-07-31": continue
    for h in x["horses"]:
        if h["pos"]: rows.append(dict(day=x["date"], unit=rid, n=h["n"], pos=h["pos"], y=int(h["pos"] <= 3), b1=h["raw"]))
f = pd.read_csv(S / "hkjc-tabicl-20261222/v2/features.csv.gz").drop(columns="raw").rename(columns=dict(race="unit", pos="fpos", date="fdate"))
d = field(pd.DataFrame(rows)).merge(f, on=["unit", "n"], how="left", validate="1:1"); assert (d.pos == d.fpos).all() and (d.day == d.fdate).all()
d = d.drop(columns=["pos", "fpos", "fdate"])
save("hkjc", d.drop(columns="n"), "2024-07-31")
# AU
f = pd.read_csv(S / "au-tabicl-20261222/full_v3/features.csv.gz"); y = pd.read_csv(S / "au-tabicl-20261222/full_v3/labels.csv.gz")[["race_id", "horse_no", "finish_pos"]]
d = f.merge(y, on=["race_id", "horse_no"], validate="1:1"); d = d[(d.date <= "2026-11-19") & d.finish_pos.notna() & (d.finish_pos > 0)]
d = d.assign(day=d.date, unit=d.race_id, y=(d.finish_pos <= 3).astype(int), b1=d.ability); g = d.groupby("unit"); d = d[(g.y.transform("sum") >= 3) & (g.y.transform("size") >= 5)]
save("au", field(d.drop(columns=["race_id", "date", "horse_no", "horse", "finish_pos"])), "2026-11-19")
# NBA
rows = []; key = lambda r: (r["game_tag"], r["player"], r["market"], float(r["line"]), r.get("side"))
for p in sorted(glob.glob(str(H / "WongChoiData/NBA_Market_Eval/ledger/2026-11-*.jsonl"))):
    day = os.path.basename(p)[:10]
    if not "2026-11-05" <= day <= "2026-11-30": continue
    M, Y = {}, {}
    for l in open(p):
        r = json.loads(l); t = r.get("row_type")
        if t == "model_obs" and r.get("snapshot_role") == "production" and str(r.get("probability_model_id", "")).startswith("nba_engine:ms") and not r.get("late_write") and not r.get("post_tip"):
            k = key(r); M[k] = max(M.get(k, r), r, key=lambda q: q["recorded_at"])
        elif t == "settlement" and r.get("y") in (0, 1) and r.get("line") is not None: Y[key(r)] = r["y"]
    for k, r in M.items():
        if k in Y: rows.append(dict(day=day, unit=k[0] + day, y=Y[k], b1=r["p_final"], market=r["market"], line=r["line"], **{c: r.get(c) for c in ("p_c", "p_s", "p_s2", "p_market", "p_l10_base_rate")}))
    print("NBA", day, len(M), "配到", sum(k in Y for k in M))
d = pd.DataFrame(rows); d["s_minus_mkt"] = d.p_s - d.p_market; d["s2_minus_mkt"] = d.p_s2 - d.p_market; d["l10_minus_mkt"] = d.p_l10_base_rate - d.p_market
save("nba", d, "2026-11-30")
# 網球
sys.path.insert(0, str(ROOT / "tennis-wong-choi/src"))
from tennis_wc.pricing.families import family_for_market
from tennis_wc.pricing.props import tier_of
c = sqlite3.connect(f"file:{H}/Antigravity-repo/tennis-wong-choi/tennis_wc.db?mode=ro", uri=True); c.row_factory = sqlite3.Row; rows = []
ts = lambda x: datetime.fromisoformat(str(x).replace("Z", "+00:00"))
for r in c.execute("""SELECT p.*, m.tour, m.start_time_utc st, m.round rnd, (SELECT t.name FROM tournaments t WHERE t.id=m.tournament_id) tn,
  (SELECT level FROM tournament_levels tl WHERE tl.tournament_id=m.tournament_id ORDER BY id DESC LIMIT 1) lvl,
  (SELECT surface FROM tournament_levels tl WHERE tl.tournament_id=m.tournament_id AND surface IS NOT NULL ORDER BY id DESC LIMIT 1) surf
  FROM prop_tracker p JOIN matches m ON m.id=p.match_id WHERE p.is_point_in_time=1 AND p.result_status IN ('WON','LOST') AND COALESCE(m.fixture_status,'')!='DISPUTED'
  AND p.model_prob BETWEEN 0.001 AND 0.999 AND p.match_date<='2026-11-30'"""):
    e = json.loads(r["pricing_evidence_json"] or "{}"); fb = e.get("fallback") or {}
    try: lead = (ts(r["st"]) - ts(r["priced_at"] or r["recorded_at"])).total_seconds() / 3600
    except (TypeError, ValueError): lead = None
    if lead is not None and lead < 0: continue
    sr = [v or {} for v in ((e.get("profiles") or {}).get("serve_return") or {}).values()]; mt = [v.get("matches") or 0 for v in sr]
    rows.append(dict(day=r["match_date"], unit=r["match_id"], y=int(r["result_status"] == "WON"), b1=r["model_prob"], family=family_for_market(r["market_key"]), line=r["line"], odds=r["decimal_odds"], fair=r["market_prob_fair"],
        model_raw=r["model_prob_raw"], raw_minus_fair=None if r["market_prob_fair"] is None or r["model_prob_raw"] is None else r["model_prob_raw"] - r["market_prob_fair"], tour=r["tour"] or "UNKNOWN", tier=tier_of(r["tn"], r["lvl"]),
        surface=(r["surf"] or "unknown").lower(), quality=e.get("data_quality_score"), fallback=str(fb.get("reason") if fb.get("used") else "no"), lead=lead, min_hist=min(mt) if mt else None, max_hist=max(mt) if mt else None))
save("tennis", pd.DataFrame(rows), "2026-11-30")
