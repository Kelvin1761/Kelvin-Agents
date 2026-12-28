#!/usr/bin/env python3
"""Forward 退回監察：WinningTime 速度分 overlay（EXP-20261124-40，Kelvin 2026-11-24 實驗性上線）。

上線版：綜合分 + 0.5 × 場內 z（`winning_time_speed`）。呢度判「上線版 vs 冇速度分」：
  baseline  = 上線版 − 儲存嘅 `winning_time_speed_feature`
  candidate = 上線版（儲存 feature + overlay，`exact_score` 重算）
只計 START_DATE 起、而且 horse 有 `winning_time_speed`（即新 code 評分）嘅場次；之前場次只做校準、唔計分。
2026-12-29 起，延長至 2,000 場嗰次要 Δlog-loss 下界 >0 兼歷史重跑同向先建議撤回。
原 1,000 場（已凍結）用 log-loss 尺 v2 判一次並凍結：上線版 Δlog-loss CI 下界 > 0、AUC 護欄唔過、
或者 Gold／Good 點估計都 < 0 → `rollback_recommended`（建議 `WC_AU_SPEED_LIVE=0`，要 Kelvin 決定）。
（上線前證據首選冇改善，所以多加 Gold／Good 點估計條件，Kelvin 2026-11-24「if it makes our model better」。）

    python3 au_speed_forward.py --output STATUS.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.append(str(SCRIPT_DIR.parents[2] / "shared_wong_choi"))  # 排最後：入面有同名 colab_job.py，唔准頂替正式嗰個
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR.parents[2] / "shared_racing"))
sys.path.insert(0, str(SCRIPT_DIR.parents[2] / "shared_racing" / "scripts"))

from au_racing_engine.io_utils import write_json_atomic
from au_shadow_state import exclusive_status_lock
import rollback_verdict as rollback

EXPERIMENT_ID = "EXP-20261124-42"
SOURCE_EXPERIMENT = "EXP-20261124-40"
CALIBRATION_SINCE = "2026-08-05"
START_DATE = "2026-11-25"   # 上線後第一個新分析賽日（11-24 22:00 嗰程分析 11-25）
TARGET_RACES = 1000


def race_rows(logic, result_rows, forward):
    from au_archive_calibrator import get_true_horse_name, normalize_horse_name
    from au_racing_engine.scoring import MATRIX_WEIGHTS
    from au_walkforward_refit import exact_score

    lookup = {normalize_horse_name(r["horse_slug"]): r for r in result_rows}
    rows = []
    for number, horse in (logic.get("horses") or {}).items():
        auto = (horse or {}).get("python_auto") or {}
        features = auto.get("feature_scores") or {}
        result = lookup.get(normalize_horse_name(get_true_horse_name(horse)))
        if not features or result is None:
            continue
        row = {"n": int(number) if str(number).isdigit() else 999, "pos": int(result["pos"]),
               "wet": auto.get("wet_form_feature") or 0.0, "proven_class": auto.get("proven_class_feature") or 0.0,
               "full_time": auto.get("full_time_speed_feature") or 0.0, "draw": float(auto.get("draw_feature") or 0.0),
               "old_horse": float(auto.get("old_horse_feature") or 0.0),
               "trainer_residual": float(auto.get("trainer_residual_feature") or 0.0),
               "people_prize": float(auto.get("people_prize_feature") or 0.0),
               "speed": float(auto.get("winning_time_speed_feature") or 0.0),   # EXP-20261124-40
               "features": dict(features)}
        row["ability"] = exact_score(row, MATRIX_WEIGHTS)
        row["ability_no_speed"] = round(row["ability"] - (float(row.get("speed") or 0.0) if forward else 0.0), 4)
        rows.append(row)
    return rows


def _new_code(logic) -> bool:
    # 新 code 評分而且開關開住（`live` 由引擎記低）；開關關咗嘅場次 Δ = 0，計入會稀釋（Sol 2026-11-24）
    # 仲要有參考表（最少一匹 status ok）—— 冇表嗰晚全部 0，同開關關咗一樣會稀釋
    details = [((h.get("python_auto") or {}).get("winning_time_speed_detail") or {})
               for h in (logic.get("horses") or {}).values() if isinstance(h, dict)]
    return any(d.get("live") for d in details) and any(d.get("status") == "ok" for d in details)


def collect(root):
    from au_archive_calibrator import (HISTORICAL_RESULTS_CSV, choose_track_rows, detect_meeting_date,
                                       detect_meeting_track, load_historical_results)
    from corpus_paths import meeting_dirs

    results = load_historical_results(HISTORICAL_RESULTS_CSV)
    races = []
    for meeting_dir in meeting_dirs(root):
        date = detect_meeting_date(meeting_dir)
        if not date or date < CALIBRATION_SINCE:
            continue
        logic_files = sorted(meeting_dir.glob("Race_*_Logic.json"))
        if not logic_files:
            continue
        track = detect_meeting_track(meeting_dir, json.loads(logic_files[0].read_text(encoding="utf-8")))
        for path in logic_files:
            logic = json.loads(path.read_text(encoding="utf-8"))
            race_no = int(str((logic.get("race_analysis") or {}).get("race_number") or path.stem.split("_")[1]))
            rows = choose_track_rows(results.get((date, race_no), []), track)
            if not rows:
                continue
            forward = date >= START_DATE
            if forward and not _new_code(logic):
                continue   # 舊 code 評分（冇 winning_time_speed）唔計，免得靜靜稀釋 forward
            got = race_rows(logic, rows, forward)
            if sum(r["pos"] <= 3 for r in got) >= 3 and any(r["pos"] == 1 for r in got):
                races.append({"meeting": meeting_dir.name, "date": date, "race": race_no, "rows": got})
    return sorted(races, key=lambda r: (r["date"], r["meeting"], r["race"]))


def baseline(races):
    return [dict(r, rows=[dict(x, ability=x["ability_no_speed"]) for x in r["rows"]]) for r in races]


def evaluate(races, target=TARGET_RACES):
    """START_DATE 之前嘅場次只做 walk-forward 校準、唔計分 —— 佢哋 baseline = candidate（Δ = 0），
    計入就會稀釋 Δ 同令 AUC／Gold／Good 護欄更易過，即係更難建議回退（Sol 覆核 2026-11-24）。"""
    import au_logloss_ruler as L
    keep = ("verdict", "reason", "checks", "dlogloss", "beats_null_share", "gold_pp", "good_pp", "capture5_pp", "top2_any_hit_pp")
    full = L.calibrations

    def forward_only(rs, version="v1"):
        return {d: v for d, v in full(rs, version).items() if d >= START_DATE}

    L.calibrations = forward_only
    try:
        v = L.evaluate(L.eligible(baseline(races)), L.eligible(races), nnull=200, version="v2")   # 登記時嘅尺
    finally:
        L.calibrations = full
    if target != TARGET_RACES:
        sample = v.get("dlogloss") or [None, None, None]
        decision = rollback.assess(f"speed_live_{target}", EXPERIMENT_ID, "dlogloss", sample[0],
                                   sample[1:], harm="above", passed=v["verdict"] == "PASS", since=START_DATE)
        return {"SPEED": {**{k: v.get(k) for k in keep}, "mode": "rollback", "rollback_decision": decision,
                          "rollback_recommended": decision["state"] == rollback.ROLLBACK}}
    worse = (v["dlogloss"][1] > 0 or not v["checks"]["auc_guardrail"]
             or (v["gold_pp"][0] < 0 and v["good_pp"][0] < 0))
    return {"SPEED": {**{k: v.get(k) for k in keep}, "mode": "rollback", "rollback_recommended": bool(worse)}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--output", required=True)
    ap.add_argument("--target-races", type=int, default=TARGET_RACES,
                    help="判決點場數；1000 = 原登記（已凍結），2000 = Kelvin 2026-12-22 延長判決點（同一把尺、同一條撤回準則）")
    args = ap.parse_args()
    target = args.target_races
    if target < TARGET_RACES:
        raise SystemExit("target-races 唔准細過原登記 1000 場")
    out_path = Path(args.output)
    with exclusive_status_lock(out_path):
        _update(args, out_path)


def _update(args, out_path):
    from au_archive_calibrator import ARCHIVE_ROOT

    target = args.target_races
    previous = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    if previous.get("evaluation"):
        print(f"{EXPERIMENT_ID} forward 已判（凍結）")
        return
    races = collect(Path(args.data_root) if args.data_root else ARCHIVE_ROOT)
    forward = [r for r in races if r["date"] >= START_DATE]
    moved = sum(1 for r in forward for x in r["rows"] if abs(x["ability"] - x["ability_no_speed"]) >= 0.005)
    status = {"experiment": EXPERIMENT_ID, "source": SOURCE_EXPERIMENT, "start_date": START_DATE,
              "target_races": target, "races_collected": len(forward),
              "race_days": len({r["date"] for r in forward}),
              "arms": {"SPEED": {"mode": "rollback", "switch": "WC_AU_SPEED_LIVE", "k": 0.5}},
              "interim": {"horses_moved": moved, "note": "盲測：未夠數只報數量"},
              "outcomes_visible": len(forward) >= target,
              "state": "evaluated" if len(forward) >= target else "collecting",
              "generated_at": datetime.now(timezone.utc).isoformat()}
    if status["outcomes_visible"]:
        cutoff = sorted(r["date"] for r in forward)[target - 1]
        status["evaluation"] = evaluate([r for r in races if r["date"] <= cutoff], target)
    write_json_atomic(out_path, status, indent=1)
    print(json.dumps({k: v for k, v in status.items() if k != "evaluation"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
