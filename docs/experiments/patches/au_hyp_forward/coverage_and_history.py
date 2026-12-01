#!/usr/bin/env python3
"""EXP-20261201-05…08：欄位覆蓋率＋同 tags 一致性＋發現窗之前嘅歷史殘差檢查（只做診斷，唔用嚟揀參）。

  1. coverage：2026-08-05 起每個賽前快照馬匹，每個 indicator 需要嘅原始欄位有幾多 % 有值；
     有 `python_auto.tags`／`preparation_cycle.label` 嘅快照，同引擎標籤逐匹對一次（一致性）。
  2. history：用 born−30 日之前（≥2026-08-05）嘅賽前快照語料，每個組別「入前三實際 − 校準模型機率」殘差
     同市場殘差（SP power 去水＋Harville），按賽日 cluster bootstrap 95% CI（同 post_review 一份 `_boot_ci`）。

    PYTHONDONTWRITEBYTECODE=1 python3 coverage_and_history.py OUT.json
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
SK = REPO / ".agents/skills"
for p in (SK / "au_racing/au_wong_choi_auto/scripts", SK / "shared_racing/scripts", SK / "shared_racing", REPO):
    sys.path.insert(0, str(p))
import au_hypothesis_forward as F  # noqa: E402
import model_probability as M  # noqa: E402
import post_review as PR  # noqa: E402
from cohort_defs import days_bin  # noqa: E402
from corpus_paths import meeting_dirs  # noqa: E402
from wongchoi_paths import AU_RACING  # noqa: E402

SINCE = "2026-08-05"
COHORTS = {  # id: (假設, born, 欄位, 判斷)
    "EXP-20261201-05": ("H-au-2026-11-26-1 同場未上過名 model_over", "2026-11-26", "venue_poor", lambda v: v == 1.0),
    "EXP-20261201-06": ("H-au-2026-11-26-2 休後第三仗 model_under", "2026-11-26", "prep_runs", lambda v: v == 2.0),
    "EXP-20261201-07": ("H-au-2026-11-26-3 隔 36–89 日 model_over", "2026-11-26", "days_since_last", lambda v: days_bin(v) == "隔 36–89 日"),
    "EXP-20261201-08": ("H-au-2026-11-27-1 大幅縮程 model_over", "2026-11-27", "trip_cut", lambda v: v == 1.0),
}
FIELDS = ("venue_poor", "prep_runs", "days_since_last", "trip_cut")


def _tags(pa):
    return {t["key"]: t for tone in ("good", "bad", "note") for t in (pa.get("tags") or {}).get(tone) or [] if isinstance(t, dict)}


def coverage(core):
    n = 0
    present = defaultdict(int)
    prep_hist = 0
    agree = defaultdict(lambda: [0, 0])      # 對引擎標籤：[一致, 比較]
    cohort_n = defaultdict(int)
    snaps = {}
    mdirs = {}
    for m in meeting_dirs(Path(AU_RACING)):
        if m.name[:10] < SINCE:
            continue
        try:
            snap, created, cutoff = core.select_prerace_snapshot(m, "au")
        except Exception:  # noqa: BLE001
            continue
        if snap is None or created is None or cutoff is None or created >= cutoff:
            continue
        snaps[m.name] = snap
        mdirs[m.name] = m
        for lp in sorted(Path(snap).glob("Race_*_Logic.json")):
            d = json.loads(lp.read_text(encoding="utf-8"))
            rn = int(lp.stem.split("_")[1])
            lf = F.load_logic_fields(Path(snap), rn, FIELDS, m)      # 同 forward／fit 一份（含舊快照補 form_quality_runs）
            for h in (d.get("horses") or {}).values():
                n += 1
                pa = h.get("python_auto") or {}
                try:
                    hn = int(float(h.get("horse_number")))
                except (TypeError, ValueError):
                    hn = None
                vals = lf.get(hn) or {f: None for f in FIELDS}
                for f, v in vals.items():
                    present[f] += v is not None
                prep = pa.get("preparation_cycle") or {}
                prep_hist += bool(prep.get("evidence_dates")) or prep.get("stage") == "debut"
                for cid, (_t, _b, f, fn) in COHORTS.items():
                    cohort_n[cid] += vals[f] is not None and fn(vals[f])
                tg = _tags(pa)
                if pa.get("tags") and "_error" not in pa["tags"]:
                    # 冇值（None）= 唔喺組別 = 比 False；標籤係「有事實先出」所以冇資料時亦冇標籤
                    a = agree["venue_poor"]; a[1] += 1; a[0] += (("venue_poor" in tg) == (vals["venue_poor"] == 1.0))
                    dm = tg.get("distance_move")
                    a = agree["trip_cut"]; a[1] += 1; a[0] += ((bool(dm) and "縮程" in dm["label"]) == (vals["trip_cut"] == 1.0))
                if prep.get("label") is not None:
                    a = agree["prep_third_up"]; a[1] += 1; a[0] += ((prep.get("label") == "休後第三仗") == (vals["prep_runs"] == 2.0))
                    a = agree["days_bin"]; a[1] += 1; a[0] += (PR._days_bin(prep.get("days_since_last_run")) == days_bin(vals["days_since_last"]))
    return {"snapshot_meetings": len(snaps), "horses": n,
            "field_present_pct": {f: round(100 * present[f] / max(n, 1), 1) for f in FIELDS},
            "prep_cycle_has_history_pct": round(100 * prep_hist / max(n, 1), 1),
            "agreement_with_engine_tags": {k: {"agree": a, "compared": c, "pct": round(100 * a / max(c, 1), 2)} for k, (a, c) in agree.items()},
            "cohort_horses": dict(cohort_n)}, snaps, mdirs


def history(core, snaps, mdirs):
    root = Path(AU_RACING)
    out = {}
    races, _src = M.collect("au", root, until="2026-11-30")
    races = [r for r in races if r.get("published_at") and r["meeting"] in snaps]
    wf = M.walk_forward(races, "au")
    # 每場抽 indicator（同一個賽前快照）
    logic_cache = {}

    def logic(meeting, race):
        k = (meeting, race)
        if k not in logic_cache:
            logic_cache[k] = F.load_logic_fields(Path(snaps[meeting]), race, FIELDS, mdirs[meeting])
        return logic_cache[k]

    rows = []
    for r in races:
        if r["date"] not in wf:
            continue
        lg = logic(r["meeting"], r["race"])
        for x in PR.race_probs(r, wf[r["date"]], "au"):
            rows.append(dict(x, date=r["date"], f=lg.get(x["n"], {})))
    rng = np.random.default_rng(7)
    for cid, (title, born, field, fn) in COHORTS.items():
        from datetime import date, timedelta
        until = (date.fromisoformat(born) - timedelta(days=30)).isoformat()
        sel = [x for x in rows if x["date"] <= until]
        co = [x for x in sel if x["f"].get(field) is not None and fn(x["f"][field])]
        mod, mkt = defaultdict(list), defaultdict(list)
        for x in co:
            mod[x["date"]].append(x["hit3"] - x["p_top3"])
            if x.get("m_top3") is not None:
                mkt[x["date"]].append(x["hit3"] - x["m_top3"])
        def summ(by):
            allv = [v for d in by.values() for v in d]
            if not allv:
                return None
            ci = PR._boot_ci(by, rng)
            return {"n": len(allv), "days": len(by), "resid_pp": round(100 * float(np.mean(allv)), 2),
                    "ci95_pp": [round(100 * v, 2) for v in ci] if ci else None}
        out[cid] = {"hypothesis": title, "born": born, "window": [SINCE, until],
                    "all_horses_in_window": len(sel), "cohort_horses": len(co),
                    "model": summ(mod), "market": summ(mkt)}
    return out


def main():
    out = Path(sys.argv[1])
    core = F.H1._core()
    cov, snaps, mdirs = coverage(core)
    res = {"coverage": cov}
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(cov, ensure_ascii=False, indent=1), flush=True)
    res["history"] = history(core, snaps, mdirs)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res["history"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
