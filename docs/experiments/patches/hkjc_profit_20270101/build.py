"""dev 回放＋原始賽果（按馬號配獨贏價，包括冇跑完嘅馬）＋派彩 → 本機快取（唔入 repo）。"""
import collections, json, os, pickle, sys
from pathlib import Path
S = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
OLD = Path(os.path.expanduser("~/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/_research_old_season_results"))
RAN = {"PU", "UR", "FE", "DNF", "DISQ", "TNP"}   # 派彩當輸；TNP 有獨贏價照計（2024-02-18 R8 已核官方裁定，其餘 8 匹未逐宗核）；WV／WX 係退出
div = json.loads((S / "hkjc-exotics-20261216/hkjc-exotic-dividends.json").read_text())["races"]
out, why, cache = [], collections.Counter(), {}
for line in open(S / "hkjc-surface-credit-20261222/trialprod/blend2/x_full.jsonl", encoding="utf-8"):
    r = json.loads(line); d = r["date"]
    if d > "2024-07-31": raise SystemExit("holdout row")
    if d not in cache: cache[d] = json.loads((OLD / f"{d}.json").read_text()) if (OLD / f"{d}.json").is_file() else {}
    res = cache[d].get(str(r["race"]))
    if not res or str(res.get("venue") or "")[:2] != str(r["venue"])[:2]: why["冇原始賽果／場地唔夾"] += 1; continue
    raw = {str(h["n"]): h["raw"] for h in r["horses"]}; rows = []; bad = None
    for h in res["results"]:
        p = str(h["pos"]).split()[0].upper() if str(h["pos"]).strip() else ""
        if not p.isdigit() and p not in RAN: why["非參賽 " + p] += 1; continue
        try: o = float(h["win_odds"])
        except (TypeError, ValueError): bad = "缺價"; break
        if h["horse_no"] not in raw or o <= 1: bad = "配唔到馬"; break
        rows.append((h["horse_no"], int(p) if p.isdigit() else 99, raw[h["horse_no"]], o))
    if bad or len(rows) < 7: why[bad or "少過 7 匹"] += 1; continue
    if sorted(x[1] for x in rows)[:4] != [1, 2, 3, 4]: why["平頭／頭四唔齊"] += 1; continue
    n, pos, rw, sp = map(list, zip(*rows)); out.append({"date": d, "race": r["race"], "n": n, "pos": pos, "raw": rw, "sp": sp, "div": div.get(f"{d}_{r['race']}")})
pickle.dump(out, open(sys.argv[1], "wb")); print(len(out), "有派彩", sum(x["div"] is not None for x in out), "冇跑完", sum(p == 99 for x in out for p in x["pos"]), dict(why))
