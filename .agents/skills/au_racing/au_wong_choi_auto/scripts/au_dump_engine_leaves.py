#!/usr/bin/env python3
"""用**現行引擎**重新評分全 archive，dump 逐匹馬嘅 leaf 分落本地 cache。

點解要重 dump：`au_leaf_cache.json` 係由 Logic.json 嘅**存檔**分數起，
即係原始引擎嘅輸出。之後兩條工作線都改咗嘢：

  另一邊 —— pace_map base 55.7→60（原本 60 係天花板）、sectional base 35.8→60
            （bonus ×0.753864）、weight_score 移出 matrix、`_handicap_weight_proxy`、
            **矩陣權重重新配過**（stability .299→.437、race_shape .149→.051…）
  呢邊   —— 馬群大細百分位 base、PI 競爭力封頂、L600 改用平均、獎金班次調整、
            統一上名率取代 jockey/trainer 分

所有舊 A/B 數字都係喺舊 leaf 標尺 + 舊權重下量嘅，已經唔作準。

`WC_PF_BACKFILL=1` 會開 PF backfill（覆蓋 32.8% → 94.3%）。兩邊都要 dump：
權重重新配權必須喺**全覆蓋**下做 —— 現行 0.18831 當初係喺呢個 leaf 對
三分二馬匹失明時 fit 出嚟。

唯讀（唔會寫任何 Logic.json）。輸出 scratch/au_live_leaves{,_pf}.json。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

MIN_LOADED_RUNNERS = 4

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR))


def _corpus_meeting_dirs(root):
    """Meeting folders under `root` AND under `root/Archive`."""
    import sys as _s
    from pathlib import Path as _P
    shared = _P(__file__).resolve().parents[3] / "shared_racing" / "scripts"
    if str(shared) not in _s.path:
        _s.path.insert(0, str(shared))
    from corpus_paths import meeting_dirs
    return sorted(meeting_dirs(root))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    # 一定要喺 import engine 之前設好，backfill 開關喺 module 層讀
    from au_archive_calibrator import (  # noqa: E402
        ARCHIVE_ROOT, HISTORICAL_RESULTS_CSV, choose_track_rows, detect_meeting_date,
        detect_meeting_track, get_true_horse_name, load_historical_results,
        normalize_horse_name, parse_int)
    from au_auto_orchestrator import _build_field_summary  # noqa: E402
    from au_racing_engine.engine_core import RacingEngine  # noqa: E402
    from au_racing_engine.engine_core import backfill_prize_column  # noqa: E402
    from au_racing_engine.scoring import FEATURE_KEYS  # noqa: E402

    from au_racing_engine.engine_core import backfill_pf_metrics
    from au_racing_engine.engine_core import refresh_pf_own_l600
    from au_racing_engine.engine_core import refresh_form_quality
    from au_racing_engine.engine_core import refresh_trial_runs
    from au_racing_engine.data_prep import refresh_career_starts

    results = load_historical_results(HISTORICAL_RESULTS_CSV)
    races_out = []
    pf_ok = runners = 0
    prize_filled = 0
    refreshed_own_l600 = 0

    # `ARCHIVE_ROOT.iterdir()` only saw the top level, so every meeting the daily
    # schedule had already filed into `<root>/Archive/` was invisible here —
    # measured 2026-08-21: 751 of 1,530 scored races (49.1%), and 16 of the 17
    # dates that are clean point-in-time. This dumper is the ONLY data source for
    # au_eval / au_feature_ab / au_matrix_refit, so the whole judging layer was
    # deciding on the older, post-race-rescored half of the corpus.
    for meeting_dir in _corpus_meeting_dirs(ARCHIVE_ROOT):
        logic_files = sorted(meeting_dir.glob("Race_*_Logic.json"),
                             key=lambda p: parse_int(p.stem.split("_")[1], 999))
        if not logic_files:
            continue
        sample = json.loads(logic_files[0].read_text(encoding="utf-8"))
        date = detect_meeting_date(meeting_dir)
        track = detect_meeting_track(meeting_dir, sample)
        if not date or not track:
            continue
        for logic_path in logic_files:
            logic = json.loads(logic_path.read_text(encoding="utf-8"))
            race_analysis = logic.get("race_analysis", {})
            race_no = (parse_int(race_analysis.get("race_number"))
                       or parse_int(logic_path.stem.split("_")[1]))
            rows = choose_track_rows(results.get((date, race_no), []), track)
            if not rows:
                continue
            lookup = {normalize_horse_name(r["horse_slug"]): r for r in rows}

            horses = logic.get("horses", {})
            # ⚠️ facts_path 唔可以係 None —— `backfill_pf_metrics` 第一句就係
            # `if not facts_path ... return 0`，傳 None 會靜靜咁完全唔生效
            # （我第一次就係咁，量到「全覆蓋」其實仍然係 33%）。
            # 佢用 path 嘅 parent 搵 meeting key、用檔名補 race number。
            facts_path = meeting_dir / f"{date[5:]} Race {race_no} Facts.md"
            if backfill_pf_metrics is not None:
                try:
                    backfill_pf_metrics(logic, facts_path)
                except Exception as exc:  # noqa: BLE001
                    print(f"   backfill 失敗 {meeting_dir.name} R{race_no}: {exc}")
            # 舊 Logic 嘅 pf_metrics 只存咗 race-level `l600_delta`，冇 `margin`。
            # 唔喺呢度重新 parse，個體化 L600 就永遠接唔通，A/B 會同 baseline
            # 一模一樣 —— 而「一模一樣」係冇接通嘅徵狀。**一定要喺
            # `_build_field_summary` 之前跑**：個分係場內 z-score，分子同
            # 場均要嚟自同一個量。
            if refresh_pf_own_l600 is not None:
                try:
                    refreshed_own_l600 += refresh_pf_own_l600(logic, facts_path)
                except Exception as exc:  # noqa: BLE001
                    print(f"   own-L600 refresh 失敗 {meeting_dir.name} R{race_no}: {exc}")
            # 班次水平調整（`horse_prize_level`）讀 Facts 第 19 欄，而個欄 2026-07-31
            # 先開始寫。Live meeting 有（2026-09 實測 90-95%），但語料 14 個月入面
            # 有 12 個月冇 —— 即係話 dev 窗一直**冇施加**呢個調整，而 production 有。
            # 呢個唔係數據冇咗：Formguide 逐仗獎金 100% 仲喺度。
            # ⚠️ 一定要喺 `_build_field_summary` 之前 —— 個調整係「本駒水平 −
            # 場內中位」，兩邊要嚟自同一個量度，唔然就同 own-L600 一樣靜靜錯。
            prize_filled += backfill_prize_column(logic, meeting_dir, race_no, date)
            # 生涯場數：live 由 enrich 重抽，重播要自己重抽（EXP-20261105-08：08-05～09 存咗過期 0）。
            refresh_career_starts(logic)
            # 近績質素分（EXP-20261016-06）係場內相對，一定要喺 field summary 之前。
            refresh_form_quality(logic, facts_path)
            refresh_trial_runs(logic, facts_path)
            from au_racing_engine import prep_candidates as _prep_cand
            _prep_cand.prepare_field(logic, facts_path, meeting_date=date)
            from au_racing_engine.full_time_speed import prepare_field
            prepare_field(logic, facts_path)
            ctx = dict(race_analysis)
            ctx["field_summary"] = _build_field_summary(horses)
            ctx["field_horse_names"] = [h.get("horse_name") for h in horses.values()
                                        if isinstance(h, dict) and h.get("horse_name")]
            # 同 au_auto_orchestrator 一致：練馬師剩餘表現／騎練獎金 overlay 要全場名單（EXP-20261123-06 發現漏咗 →
            # dump 入面 trainer_residual 永遠 0，baseline 唔係 live）。
            ctx["field_trainers"] = [h.get("trainer") for h in horses.values() if isinstance(h, dict) and h.get("trainer")]
            ctx["field_jockeys"] = [h.get("jockey") for h in horses.values() if isinstance(h, dict) and h.get("jockey")]
            from au_racing_engine import winning_time_speed as _wts
            ctx["field_speeds"] = _wts.prepare_field(logic, meeting_dir, int(race_no), date)   # 同 orchestrator 一致（EXP-20261124-40）
            from au_racing_engine import sb_full_time as _s2
            _s2.prepare_field(logic, meeting_dir, int(race_no), date, ctx.get("distance"), ctx.get("going"))   # S2（EXP-20261127-02）

            out_rows = []
            for hnum, horse in horses.items():
                row = lookup.get(normalize_horse_name(get_true_horse_name(horse)))
                if not row:
                    continue
                hd = dict(horse)
                hd.setdefault("horse_number", hnum)
                facts = (hd.get("_data") or {}).get("facts_section", "")
                eng = RacingEngine(hd, ctx, facts_section=facts,
                                   facts_path=str(meeting_dir / f"{date}_dummy.md"))
                res = eng.analyze_horse()
                fs = res.get("feature_scores") or {}
                runners += 1
                if (res.get("pace_perf_detail") or {}).get("pace", {}).get("state") == "ok":
                    pf_ok += 1
                out_rows.append({
                    "n": parse_int(hnum) or 999,
                    "name": get_true_horse_name(horse),
                    "pos": int(row["pos"]),
                    "sp": row.get("sp"),
                    # ⚠️ 唔可以寫 `fs.get(k, 60) or 60` —— 分數 **0.0** 係合法值
                    # （pace_figure 撞落地板），`or` 會靜靜雞當佢係中性 60。
                    # 實測 7,547 匹有 3 匹中招，replica 對唔到真引擎差 12.20 分。
                    "features": {k: round(float(60 if fs.get(k) is None else fs[k]), 6)
                                 for k in FEATURE_KEYS},
                    "wet": float(res.get("wet_form_feature") or 0.0),
                    "proven_class": float(res.get("proven_class_feature") or 0.0),
                    "full_time": float(res.get("full_time_speed_feature") or 0.0),
                    "draw": float(res.get("draw_feature") or 0.0),
                    "old_horse": float(res.get("old_horse_feature") or 0.0),
                    "trainer_residual": float(res.get("trainer_residual_feature") or 0.0),
                    "people_prize": float(res.get("people_prize_feature") or 0.0),
                    "speed": float(res.get("winning_time_speed_feature") or 0.0),
                    "pf_original": ((res.get("s2_full_time_detail") or {}).get("original")),   # S2 前嘅 pace_figure（退回監察用）
                    "ability": float(res.get("ability_score") or 0.0),
                    # 分層用（唔入分）：初出／休後實驗要喺同一份 dump 切 cohort。
                    "career_starts": hd.get("career_race_starts"),
                    "prep_stage": (res.get("preparation_cycle") or {}).get("stage"),
                    "days_since_last": (res.get("preparation_cycle") or {}).get("days_since_last_run"),
                    "pf_runs": ((res.get("pace_perf_detail") or {}).get("pace") or {}).get("runs"),  # walk-forward 研究欄（EXP-20261012-32）
                    "barrier": hd.get("barrier"), "field_n": len(horses),  # walk-forward 研究欄（EXP-20261012-32）
                    "distance": race_analysis.get("distance"), "going": (res.get("race_context") or {}).get("going"),  # walk-forward 研究欄（EXP-20261012-32）
                    "style": (hd.get("_data") or {}).get("running_style_line"),  # walk-forward 研究欄（EXP-20261012-32）
                })
            if len(out_rows) >= MIN_LOADED_RUNNERS:
                races_out.append({"meeting": meeting_dir.name, "date": date,
                                  "race": race_no, "field": len(out_rows),
                                  "rows": out_rows})

    races_out.sort(key=lambda r: (r["date"], r["meeting"], r["race"]))
    dest = Path(args.out)
    dest.write_text(json.dumps({"races": races_out}), encoding="utf-8")
    print(f"races {len(races_out)}  runners {runners}")
    print(f"pace_figure state=ok: {pf_ok}/{runners} = {100*pf_ok/max(1,runners):.1f}%")
    print(f"own-L600 refreshed runners: {refreshed_own_l600}")
    print(f"prize column rows backfilled: {prize_filled}")
    print(f"WC_PF_BACKFILL={os.environ.get('WC_PF_BACKFILL', '(unset)')}")
    print(f"→ {dest}")


if __name__ == "__main__":
    main()
