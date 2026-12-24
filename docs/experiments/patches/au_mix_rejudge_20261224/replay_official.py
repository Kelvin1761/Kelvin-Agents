#!/usr/bin/env python3
"""EXP-20261224-49：用**正式評分函數** `score_logic_data` 重播 v3 同一批場次（唔讀任何賽果）。

同 v3 `replay_features.py` 嘅分別得一樣：v3 自己逐步砌輸入，跳過咗 `enrich_logic_from_facts`
（馬齡、評分、Facts／Formguide 新解析）；呢度行足正式流程。場次、馬匹、欄位、賽果標籤全部沿用 v3。
輸出 `features.csv.gz`（同 v3 欄位）同 `components.csv.gz`（逐項加減分，只留本機對數）。
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import gzip
import io
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "au_tabicl_20261222"))
import replay_features as v3  # noqa: E402

COMPONENTS = ("pure_7d_score", "wet_form_feature", "full_time_speed_feature", "draw_feature", "old_horse_feature",
              "trainer_residual_feature", "people_prize_feature", "people_prize_leaf_delta",
              "winning_time_speed_feature", "lpos_adj", "ability_score")


def race_keys(features: Path) -> dict[str, dict[str, set[int]]]:
    out: dict[str, dict[str, set[int]]] = {}
    with gzip.open(features, "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["date"] >= v3.HOLDOUT_START:
                raise RuntimeError("holdout date")
            out.setdefault(r["race_id"].split("|")[1], {}).setdefault(r["race_id"], set()).add(int(r["horse_no"]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True)
    ap.add_argument("--v3", required=True, help="v3 features.csv.gz（只攞場次／馬號名單）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--meetings", nargs="*", help="只跑呢啲場次（對分用）")
    a = ap.parse_args()
    out = Path(a.out)
    shards = out / "_shards"
    shards.mkdir(parents=True, exist_ok=True)
    corpus = Path(a.pack).resolve() / "corpus"
    au = corpus / "au_dev_racing"
    if not (au / "AU_SB_FullTime_Events.json.gz").is_file():
        raise FileNotFoundError("S2 dev table missing; refusing live fallback")
    v3.configure_isolated_env(corpus, au, out / "_wc_control")
    deps = v3._import_engine_deps()
    import au_auto_orchestrator as orch
    enrich = orch.enrich_logic_from_facts

    def clean_enrich(logic, facts_path, **kw):
        logic = enrich(logic, facts_path, **kw)
        for h in logic["horses"].values():
            d = h.get("_data") or {}
            if isinstance(d.get("facts_section"), str):
                d["facts_section"] = v3.FACTS_MARKET_LINE_RE.sub("", d["facts_section"])
        return logic

    orch.enrich_logic_from_facts = clean_enrich
    cols = v3.feature_columns(deps["matrix_keys"], deps["feature_keys"])
    wanted = race_keys(Path(a.v3))
    names = a.meetings or sorted(wanted)
    t0, errors = time.time(), []
    for i, name in enumerate(names, 1):
        done = shards / f"{name}.json"
        if not done.is_file():
            rows, comps = [], []
            for rid, roster in sorted(wanted[name].items(), key=lambda kv: int(kv[0].rsplit("|", 1)[1])):
                no = int(rid.rsplit("|", 1)[1])
                path = au / name / f"Race_{no}_Logic.json"
                logic, _ = v3.strip_current_market_and_results(json.loads(path.read_text(encoding="utf-8")))
                refresh = (logic.get("race_analysis") or {}).get("going_refresh") or {}
                buf = io.StringIO()
                try:
                    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                        logic = orch.score_logic_data(path, refresh.get("applied") or None, logic_data=logic)
                except Exception as exc:  # 逐場記低，唔靜靜吞
                    errors.append({"race_id": rid, "error": f"{type(exc).__name__}: {exc}"[:300]})
                    continue
                got = {v3_no: h for k, h in logic["horses"].items() if (v3_no := deps["parse_int"](k)) is not None}
                if set(got) != roster:
                    errors.append({"race_id": rid, "error": "roster differs from v3"})
                    continue
                dist = v3.parse_distance_m(logic["race_analysis"].get("distance"))
                for hno in sorted(got):
                    h, res = got[hno], got[hno]["python_auto"]
                    row = {"race_id": rid, "date": name[:10], "horse_no": hno, "horse": deps["get_true_horse_name"](h),
                           "ability": v3._num_or_blank(res.get("ability_score")),
                           "barrier": v3._num_or_blank(deps["parse_float"](h.get("barrier")), 2),
                           "weight_kg": v3._num_or_blank(deps["parse_float"](h.get("weight")), 2),
                           "distance_m": "" if dist is None else dist, "field_size": len(got)}
                    row.update({f"m_{k}": v3._num_or_blank(res["matrix_scores"].get(k)) for k in deps["matrix_keys"]})
                    row.update({f"f_{k}": v3._num_or_blank(res["feature_scores"].get(k)) for k in deps["feature_keys"]})
                    rows.append(row)
                    comps.append({"race_id": rid, "horse_no": hno, "age": h.get("age", ""),
                                  "s2_ok": int(bool(res.get("s2_full_time_detail"))),
                                  "wts_status": (h.get("winning_time_speed") or {}).get("status", ""),
                                  **{c: res.get(c, "") for c in COMPONENTS}})
            v3._atomic_write_text(done, json.dumps({"rows": rows, "comps": comps}, ensure_ascii=False))
        if i % 10 == 0 or i == len(names):
            print(f"[{i}/{len(names)}] {name} {time.time() - t0:.0f}s errors={len(errors)}", flush=True)
    rows, comps = [], []
    for name in names:
        d = json.loads((shards / f"{name}.json").read_text(encoding="utf-8"))
        rows += d["rows"]
        comps += d["comps"]
    v3._atomic_write_gzip_csv(out / "features.csv.gz", cols, rows)
    v3._atomic_write_gzip_csv(out / "components.csv.gz", list(comps[0]), comps)
    kept = {r["race_id"] for r in rows}
    want = {r for n in names for r in wanted[n]}
    summary = {"races": len(kept), "runners": len(rows), "races_missing": sorted(want - kept), "errors_this_run": errors,
               "age_present": sum(c["age"] != "" for c in comps), "wts_status": Counter(c["wts_status"] for c in comps),
               "nonzero": {k: sum(abs(float(c[k] or 0)) > 1e-9 for c in comps) for k in COMPONENTS},
               "s2_daily_asof": deps["s2_daily"]}
    v3._atomic_write_text(out / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "s2_daily_asof"}, ensure_ascii=False)[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
