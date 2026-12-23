"""澳洲馬賽前新因素資料表（EXP-20261224-21 起）。用法：build.py <full_v3/features.csv.gz> <pack/corpus/au_dev_racing> <輸出.csv.gz>
只用卡日或之前嘅卡、日期嚴格早過今場嘅往績；唔讀今場賽果、賠率、Flucs、SP。缺資料留空。上名＝頭三。"""
import collections, json, math, re, sys
from pathlib import Path
import numpy as np, pandas as pd
R = Path(__file__).resolve().parents[4] if len(Path(__file__).resolve().parents) > 4 else Path.cwd()
sys.path[:0] = [str(R / ".agents/skills/au_racing/au_wong_choi_auto/scripts")]
from au_venue_state import venue_state  # noqa: E402
from au_racing_engine.draw import is_straight  # noqa: E402
SYN = re.compile(r"synth|poly", re.I); K = 20; END = "2026-11-23"
RUN = re.compile(r"^(?P<v>.+?) R(?P<r>\d+) (?P<d>\d{4}-\d\d-\d\d) (?P<m>\d+)m cond:(?P<c>\w*).*?(?:\$(?P<p>\d+) )?(?P<j>[A-Z][^$()]*?) \((?P<b>\w+)\) (?P<w>[\d.]+|None)kg .*?margin:(?P<g>[\d.]*)L? starters:(?P<s>\d+)(?: finish:(?P<f>\d+)/\d+)?", re.M)
STAT = lambda name, t: (lambda q: (int(q[1]), sum(map(int, q[2].split("-")))) if q else (np.nan, np.nan))(re.search(re.escape(name) + r":\s+(\d+): (\d+-\d+-\d+)", t))
norm = lambda s: re.sub(r"[^a-z]", "", str(s).lower().replace("(nz)", ""))
rate = lambda n, k: (k + K * .3) / (n + K) - .3 if n == n else np.nan        # 向整體約三成收縮；場數另有一欄


def horses(path):
    """Formguide → {馬號: (正文, [往績])}。"""
    out, t = {}, path.read_text(encoding="utf-8", errors="replace")
    parts = re.split(r"(?m)^\[(\d+)\] ", t)
    for n, body in zip(parts[1::2], parts[2::2]):
        runs = [q.groupdict() for q in RUN.finditer(body)]
        out[int(n)] = (body, sorted({(q["d"], q["v"], q["r"]): q for q in runs}.values(), key=lambda q: q["d"], reverse=True))
    return out


def fill(runs, facts):
    """8 月 Formguide 冇寫名次：用同一張卡嘅賽績表（日期＋路程）補。表寫「-」但有輸距 = 頭三以外（當時只記頭三），記 99。"""
    known = {}
    for l in facts.splitlines():
        c = [q.strip() for q in l.split("|")[1:-1]]
        if l.startswith("|") and len(c) > 8 and re.fullmatch(r"\d{4}-\d\d-\d\d", c[2]):
            m = re.match(r"(\d+)|-\s*\(-", c[7]); known[c[2], c[4].rstrip("m")] = int(m[1] or 99) if m else 0
    for q in runs: q["f"] = int(q["f"] or known.get((q["d"], q["m"]), 0)) or None
    return runs


def main(base, corpus, out):
    b = pd.read_csv(base, usecols=["race_id", "date", "horse_no", "horse", "distance_m", "weight_kg"]); assert b.date.max() <= END
    seen, tr_runs, rows, miss = set(), collections.defaultdict(list), [], collections.Counter(); days = lambda x, y: (pd.Timestamp(x) - pd.Timestamp(y)).days
    for day, D in b.groupby("date", sort=True):
        cards = {}
        for rid in D.race_id.unique():                      # 先收齊當日卡，再計跨馬統計
            _, folder, rn = rid.split("|"); m = Path(corpus) / folder; f = sorted(m.glob(f"*Race {rn} Formguide.md"))
            L = json.loads((m / f"Race_{rn}_Logic.json").read_text()); H = horses(f[0]) if f else {}; cards[rid] = (folder, L, H)
            for no, h in L["horses"].items():
                fx = h.get("_data", {}).get("facts_section", "") or ""; allr = fill([q for q in H.get(int(no), ("", []))[1] if q["d"] < day], fx); runs = [q for q in allr if "TRIAL" not in q["v"]]; tn = norm(h.get("trainer"))
                for a, p in zip(runs, runs[1:] + [None]):
                    key = (norm(h["horse_name"]), a["d"], norm(a["v"]))
                    if key in seen: continue
                    seen.add(key); up = math.log(int(a["p"]) / int(p["p"])) if p and a["p"] and p["p"] and int(p["p"]) and int(a["p"]) else None
                    if a["f"] is None: miss["往績冇名次"] += 1; continue
                    tr_runs[tn].append((a["d"], a["f"] <= 3, up, days(a["d"], p["d"]) if p else None))
        for rid, g in D.groupby("race_id"):
            folder, L, H = cards[rid]; ra = L["race_analysis"]; venue = re.sub(r"^\S+ | Race .*$", "", folder); going = str(ra.get("going") or "")
            gr = re.search(r"(?:Firm|Good|Soft|Heavy)\s*(10|[1-9])\b", going); syn = bool(SYN.search(venue)); rat = {n: h.get("rating") for n, h in L["horses"].items()}
            rv = [float(x) for x in rat.values() if x not in (None, "") and float(x) > 0]; prize = float(ra.get("prize") or 0)
            for x in g.itertuples():
                no = int(x.horse_no); h = L["horses"].get(str(no), {}); body, allr = H.get(no, ("", [])); runs = [q for q in allr if q["d"] < day and "TRIAL" not in q["v"]]; z = {}
                if h and norm(h["horse_name"]) != norm(x.horse): miss["馬名唔對"] += 1; h, body, runs = {}, "", []
                last = runs[0] if runs else None; dist = int(x.distance_m) if x.distance_m == x.distance_m else None; best = None
                if runs:
                    A = collections.defaultdict(lambda: [0, ""])
                    for q in runs: A[int(q["m"])][0] += (q["f"] or 99) <= 3; A[int(q["m"])][1] = max(A[int(q["m"])][1], q["d"])
                    k, v = max(A.items(), key=lambda kv: (kv[1][0], kv[1][1])); best = k if v[0] else None
                if last and dist:
                    ch = dist - int(last["m"]); z["home_change_m"] = ch
                    if best: z["home_off_best_m"] = abs(dist - best); z["home_return_big"] = float(abs(ch) >= 400 and abs(dist - best) <= 100 < abs(int(last["m"]) - best))
                T = [(q["d"], q["f"], int(q["s"]), float(q["g"] or "nan")) for q in allr if q["d"] < day and "TRIAL" in q["v"]] if h else []; cut = last["d"] if last else "0"; cur = [q for q in T if q[0] > cut]
                z["trial_n_prep"] = len(cur) if h else np.nan
                for i, q in enumerate(cur[:2], 1): z[f"trial_{i}_frac"] = q[1] / q[2] if q[1] and q[1] <= q[2] else np.nan; z[f"trial_{i}_margin"] = q[3]; z[f"trial_{i}_days"] = days(day, q[0])
                if last:
                    s0, s1 = venue_state(last["v"]), venue_state(venue)
                    if "?" not in (s0, s1): z["away_interstate"] = float(s0 != s1)
                    lj, cj = norm(last["j"]), norm(h.get("jockey")); z["claim_jockey_changed"] = float(lj != cj)
                    z["wt_change_kg"] = x.weight_kg - float(last["w"]); z["synth_switch"] = float(bool(SYN.search(last["v"] + last["c"])) != syn)
                    n, lp = days(day, last["d"]), float(last["p"] or 0); z["spell_days"] = n
                    order = 1
                    if n < 60:
                        for a, p in zip(runs, runs[1:] + [None]):
                            order += 1
                            if p is None or days(a["d"], p["d"]) >= 60: break
                    z["spell_run_no"] = order
                    if prize and lp: z["cmove_prize_log"] = math.log(prize / lp)
                z["claim_kg"] = float(h["jockey_allowance_kg"]) if h.get("jockey_allowance_kg") not in (None, "") else np.nan
                z["synth_today"] = float(syn); z["wet_going_no"] = float(gr[1]) if gr and not syn else np.nan
                if body:
                    for name, lab in (("synth_syn", "Synth"), ("synth_turf", "Turf"), ("spell_first", "1st Up"), ("spell_second", "2nd Up"), ("spell_third", "3rd Up")):
                        n, k = STAT(lab, body); z[name + "_n"], z[name + "_rate"] = n, rate(n, k)
                    (n1, k1), (n2, k2) = STAT("Soft", body), STAT("Heavy", body); z["wet_n"], z["wet_rate"] = n1 + n2, rate(n1 + n2, k1 + k2)
                    q = re.search(r"(?m)^(\d+)yo([A-Z])", body)
                    c0 = STAT("Career", body)[0]; z["debut_first"] = float(c0 == 0) if c0 == c0 else np.nan   # 8 月 Logic 嘅 career_race_starts 係過期值，唔用
                    if q: z["debut_age"], z["debut_male"] = int(q[1]), float(q[2] in "CGHR"); z["debut_gelding"] = float(q[2] == "G")
                
                if dist:
                    z["straight_today"] = float(bool(is_straight(venue, dist))); S = [q for q in runs if q["f"] and is_straight(q["v"], int(q["m"]))]
                    z["straight_n"] = len(S); z["straight_rate"] = rate(len(S), sum(q["f"] <= 3 for q in S))
                Q = [q for q in tr_runs.get(norm(h.get("trainer")), []) if h]; W = [q for q in Q if days(day, q[0]) <= 90]
                z["intent_trainer_90d_n"], z["intent_trainer_90d_rate"] = len(W), rate(len(W), sum(q[1] for q in W))
                F = [q for q in Q if q[3] is not None and q[3] >= 60]; z["intent_trainer_fresh_n"], z["intent_trainer_fresh_rate"] = len(F), rate(len(F), sum(q[1] for q in F))
                for nm, c in (("up", lambda u: u > math.log(1.2)), ("down", lambda u: u < -math.log(1.2))):
                    U = [q for q in Q if q[2] is not None and c(q[2])]; z[f"cmove_trainer_{nm}_n"], z[f"cmove_trainer_{nm}_rate"] = len(U), rate(len(U), sum(q[1] for q in U))
                r0 = rat.get(str(no)); z["wt_rating_edge"] = float(r0) - np.mean(rv) if r0 not in (None, "") and float(r0) > 0 and rv else np.nan
                rows.append({"race_id": rid, "date": day, "horse_no": no, **{"z_" + k: v for k, v in z.items()}})
        print(day, len(rows), dict(miss), flush=True)
    d = pd.DataFrame(rows); d["z_wt_field_edge"] = b.weight_kg.to_numpy() - b.groupby("race_id").weight_kg.transform("mean").to_numpy() if list(zip(d.race_id, d.horse_no)) == list(zip(b.race_id, b.horse_no)) else d.merge(b.assign(e=b.weight_kg - b.groupby("race_id").weight_kg.transform("mean")), on=["race_id", "horse_no"], how="left").e.to_numpy()
    assert len(d) == len(b) and not d.duplicated(["race_id", "horse_no"]).any(); d.round(5).to_csv(out, index=False)
    for c in sorted(d.columns[3:]): v = d[c]; print(c, f"{v.notna().mean():.3f}", *(round(float(q), 3) for q in (v.min(), v.mean(), v.max())))


if __name__ == "__main__":
    main(*sys.argv[1:])
