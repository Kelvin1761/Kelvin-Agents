#!/usr/bin/env python3
"""
racing_engine/scoring.py — Core Scoring Framework
"""

from . import dimensions
from abc import ABC, abstractmethod
import os
import re


# Bump whenever a production matrix/formula change is intentionally promoted.
# Persisted with every scored race so forward results can be attributed to the
# exact model that made the pre-race prediction.
SCORING_CONTRACT_VERSION = (
    "HKJC_9D_CONTRACT_2026_10_10_REGISTRY_TRACKWORK_DISTANCE_FIT_"
    "RACE_SHAPE_ROBUST_WINSOR10_PIT_RAIL_DRAW_V2_DISTANCE_COMPONENT_V1"
)


HAPPY_VALLEY_RACE_SHAPE_V3_SURFACE_GAIN = 0.45
RACE_SHAPE_ROBUST_DEVIATION_CAP = 10.0
def active_race_shape_robustness_profile():
    """Return the whole-field shape robustness policy with emergency rollback."""
    value = os.environ.get("WC_HKJC_RACE_SHAPE_ROBUSTNESS", "winsor10").strip().lower()
    return "legacy_unbounded" if value in {"legacy", "legacy_unbounded", "off"} else "winsor10"

def race_shape_contract_manifest():
    return {
        "sha_tin": "legacy_55_draw_25_historical_fit_20_trip",
        "happy_valley": "v3_surface",
        "happy_valley_v3_formula": "draw+0.45*(pit_surface-60)",
        "happy_valley_surface_gain": HAPPY_VALLEY_RACE_SHAPE_V3_SURFACE_GAIN,
        "happy_valley_fit_weight": 0.0,
        "happy_valley_trip_weight": 0.0,
        "field_tempo": "withheld_insufficient_reliability",
        "debut": "locked_legacy_formula",
        "draw_context": "pit_venue_rail_distance_band_draw_group_relative_cap4",
        "draw_context_venue_partition": "sha_tin_and_happy_valley_never_pool",
        "draw_context_minimums": {"runners": 100, "races": 20, "shrink_runners": 60},
        "whole_field_robustness": active_race_shape_robustness_profile(),
        "whole_field_robust_formula": "meeting_median+clip(shape-meeting_median,-10,+10)",
        "whole_field_robust_cap": RACE_SHAPE_ROBUST_DEVIATION_CAP,
        "whole_field_rollback_env": "WC_HKJC_RACE_SHAPE_ROBUSTNESS=legacy_unbounded",
        "whole_field_evidence_status": "user_accepted_experimental_live",
        "evidence_status": "user_accepted_experimental_live",
    }


FEATURE_KEYS = (
    "form_score",
    "speed_score",
    "class_score",
    "jockey_score",
    "trainer_score",
    "draw_score",
    "distance_score",
    "track_going_score",
    "weight_score",
    "consistency_score",
    "risk_score",
    "confidence_score",
)

# 2026-07-10 場地分全移除後重新歸一：段速維度只剩純速度分，維度權重由 0.1849
# 下調至 0.65×0.1849（保留原速度影響力），其餘維度按比例放大令總和＝1。
# 排名等效於「段速=速度×0.65 + 場地60×0.35」舊結構（場地嗰 0.35 只乘 constant，
# 對排名零貢獻）。pit_backtest：gold/min/champ 不變、single/t3c 微升。
MATRIX_WEIGHTS = dimensions.weights()
# Centred dimensions: composite += weight × (score − 60). See dimensions.py.
CENTRED_MATRIX_WEIGHTS = dimensions.centred_weights()
MATRIX_KEYS_ALL = dimensions.all_keys()

# 同程表現：直接加落原始總分（centred 維度，見 dimensions.distance_fit）。
# 數值係 EXP-20261007-04 由 class_score 遷出嚟嗰陣嘅等效貢獻：
#   微調 +4 / −1.55 × 班次份額 0.75 × 舊級數權重 0.1428。
DISTANCE_SUITABILITY_RAW = {
    "same_distance_placed": 4.0 * 0.75 * 0.1428,      # +0.4284
    "same_distance_unplaced": -1.55 * 0.75 * 0.1428,  # −0.166005
}

# EXP-20261007-05.  The component is a within-horse residual rather than a raw
# same-distance place rate, so general ability is not counted a second time.
# Sha Tin AWT stays shadow-only because archived AWT surface labels do not yet
# provide enough point-in-time coverage for a defensible live weight.
DISTANCE_SUITABILITY_V2_PROFILES = {
    "HV_TURF": {"weight": 0.08, "cap": 6.0, "variant": "exact_blend"},
    "ST_TURF": {"weight": 0.02, "cap": 4.0, "variant": "exact_blend"},
    "ST_AWT": {"weight": 0.0, "cap": 4.0, "variant": "exact_blend"},
}


def distance_suitability_contract_manifest():
    return {
        "source": "point_in_time_same_distance_record",
        "route": "independent_visible_adjustment_outside_class_score",
        "raw_points": dict(DISTANCE_SUITABILITY_RAW),
        "v2_shadow_profiles": {key: dict(value) for key, value in DISTANCE_SUITABILITY_V2_PROFILES.items()},
        "ranking_policy": "v1_live_v2_prospective_shadow_pending_primary_gate",
    }


# Machine-readable metadata for the generated model explanation.  The actual
# calculation remains in engine_core so this cannot become a second formula.
RANKING_ADJUSTMENTS = (
    {
        "key": "race_shape_robustness",
        "label": "全場 race-shape 極端值修正",
        "formula": "同場中位數 + clip（race-shape − 同場中位數，−10，+10）；全場同式、不鎖名次",
        "missing": "整場冇有效 race-shape = 不套用；可用 WC_HKJC_RACE_SHAPE_ROBUSTNESS=legacy_unbounded 回退",
    },
    {
        "key": "market_history",
        "label": "上仗市場熱度（EXP-20261115-07）",
        "formula": "β₁·(上仗 HKJC 最終獨贏 log 賠率 − 場均) + β₂·(冇上仗紀錄 − 場均)；只用日期嚴格早過今仗嘅賠率，今仗賠率永遠唔用（hkjc_racing_engine/market_history.py）",
        "missing": "冇上仗 = 場均＋缺失指示；外隊馬中性；冇表 = 不套用",
    },
    {
        "key": "draw_style",
        "label": "檔位×跑法修正（EXP-20261116-01）",
        "formula": "試上線・forward 監察中；β_style·(跑法格值 − 場均) + β_curve·(逐檔格值 − 場均)；跑法格 = 組別 × 慣性跑法（之前最多 6 仗早段位置）× 檔位段，逐檔格 = 組別 × 檔號 × 大場（hkjc_racing_engine/draw_style.py，格值凍結喺 resources/hkjc_draw_style.json）",
        "missing": "冇檔號 = 格值 0；之前少過 2 仗 = 跑法「未知」；冇賽日 = 不套用",
    },
    {
        "key": "incident_history",
        "label": "上仗事件報告（EXP-20261116-06）",
        "formula": "β_wide·(上仗走外疊冇遮擋 − 場均) + β_med·(上仗醫療事故 − 場均)；只睇日期嚴格早過今仗嘅最近一仗 HKJC 競賽事件報告（hkjc_racing_engine/incident_history.py）",
        "missing": "上仗冇事件報告／冇上仗 = 當冇旗；外隊馬中性；冇表 = 不套用",
    },
    {
        "key": "distance_move",
        "label": "大幅增程（EXP-20261117-03；返首本豁免 EXP-20261124-08）",
        "formula": "β·([今仗路程 − 上仗路程 ≥ 400 米] − 場均)，β = −0.926（原始分）；上仗 = HKJC 馬匹頁最近一場香港賽事、日期嚴格早過今仗（hkjc_racing_engine/distance_move.py）",
        "missing": "冇上仗（初出／外隊）= 冇旗；冇今仗路程 = 不套用；大幅減程只顯示、唔入分；以前喺今仗路程 ±100 米上過名或者上上仗／再前一仗跑過 = 返首本，唔當增程",
    },
    {
        "key": "surface_move",
        "label": "轉場（EXP-20261222-31）",
        "formula": "試上線・forward 監察中；Σ β·(旗 − 場均)：跑馬地轉沙田草地 −2.65、沙田草地轉跑馬地 +1.12（原始分）；初次沙田草地及初次泥地只顯示、未入分；往績 = HKJC 馬匹頁香港賽事、日期嚴格早過今仗（hkjc_racing_engine/surface_move.py）",
        "missing": "冇香港往績（初出／外隊）= 冇旗；其他轉場方向只顯示、唔入分",
    },
    {
        "key": "same_distance_venue",
        "label": "同程上名場地（EXP-20261119-01）",
        "formula": "β·([今仗路程有上名、但冇一次喺今仗場地（谷草／田草／泥地）] − 場均)，β = −1.27（原始分）；同程有上名嘅 +0.4284 照留；往績 = HKJC 馬匹頁香港賽事、日期嚴格早過今仗（hkjc_racing_engine/venue_distance.py）",
        "missing": "冇香港往績（初出／外隊）= 冇旗；冇今仗路程 = 不套用",
    },
    {
        "key": "horse_age",
        "label": "馬齡（EXP-20261119-01）",
        "formula": "β·(max(0, 馬齡 − 6) − 場均)，β = −0.37／歲（原始分）；馬齡 = HKJC 馬匹頁（hkjc_racing_engine/horse_age.py）",
        "missing": "冇馬齡 = 當 ≤6 歲（中性）",
    },
    {
        "key": "excuse_streak",
        "label": "連續兩仗有藉口（EXP-20261119-06 X1，實驗性上線、未證實改善）",
        "formula": "β·([上兩仗都有事件報告藉口（受阻／走外疊冇遮擋／騎法被質疑）而且兩仗都未入位] − 場均)，β = +1.69（原始分）；事件報告 = incident_history 表、日期嚴格早過今仗；名次 = HKJC 馬匹頁（hkjc_racing_engine/excuse_streak.py）",
        "missing": "外隊馬／冇事件報告表／上兩仗任何一仗冇報告或者搵唔到名次 = 不套用",
    },
    {
        "key": "thin_evidence",
        "label": "薄證據收窄（EXP-20261119-05，實驗性上線、未證實改善）",
        "formula": "本地馬、香港往績 ≤2 仗、上一仗距今 >180 日：raw' = 場均 + 0.5·(raw − 場均)，再全場置中（收窄、唔係扣分：高分跌、低分升）；往績 = HKJC 馬匹頁香港賽事、日期嚴格早過今仗（hkjc_racing_engine/thin_evidence.py）",
        "missing": "外隊馬／初出／冇香港往績 = 不套用",
    },
    {
        "key": "performance_figure",
        "label": "表現數字取代段速（EXP-20261123-10）",
        "formula": "− 0.1285·(段速維度分 − 場均) ＋ 4.99·(表現數字 − 場均) − 0.95·(冇表現數字 − 場均)（原始分）；表現數字 = 近 6 仗每公里時間扣賽事效應、按今仗負磅換算（每磅 0.0094 秒／公里）、1/k 加權；賽果 = 日期嚴格早過今仗（hkjc_racing_engine/performance_figure.py）",
        "missing": "少過 2 仗有時間（初出／外隊）= 用場均＋缺失旗；冇賽果庫 = 不套用（段速照計）",
    },
    {
        "key": "debut_trainer",
        "label": "初出馬練馬師初出紀錄（EXP-20261123-13）",
        "formula": "1.88·(z − 場均)（原始分）；z 只限初出馬 =（練馬師之前初出馬入頭三率，收縮 k=10 向 25%）− 0.190 ÷ 0.070；非初出馬 z = 0；初出馬賽果 = 日期嚴格早過今仗（hkjc_racing_engine/debut_trainer.py）",
        "missing": "冇初出馬嘅場 = 不套用；冇表 = z 0",
    },
    {
        "key": "straight_figure",
        "label": "直路表現數字（EXP-20261123-18，實驗性上線、未證實改善）",
        "formula": "只限沙田直路 1000 米：5.04·(gap − 場均) − 0.16·(有 gap − 場均)（原始分）；gap = 最近 6 仗直路表現數字（≥1 仗）− 最近 6 仗整體（≥2 仗），都換算今仗負磅（hkjc_racing_engine/straight_figure.py、performance_figure.segment_gap）",
        "missing": "冇直路往績或者整體少過 2 仗 = gap 0、有 gap 旗 0；唔係直路 = 不套用",
    },
    {
        "key": "model_blend",
        "label": "新模型混合（EXP-20261222-38）",
        "formula": "試上線・forward 監察中；10·(a·原始分/10 + b·logit(新模型入位機率))/β0 − 原始分，再減場均（場內零和；hkjc_racing_engine/model_blend.py，係數凍結喺 resources/hkjc_model_blend.json）；所有其他調整之後先加",
        "missing": "冇賽前預測、缺馬、換騎師／檔位／負磅 = 成場不套用，照現有模型，並喺全場重點寫明原因",
    },
)

DEBUT_MATRIX_WEIGHTS = dimensions.debut_weights()

RACE_SHAPE_CONTEXT_WEIGHTS = {
    "sha_tin_draw": 0.55,
    "sha_tin_draw_position_fit": 0.25,
    "sha_tin_trip_consumption": 0.20,
    "non_sha_tin_delta_floor": -10.0,
    "non_sha_tin_delta_cap": 7.0,
}

RACE_SHAPE_FIT_WEIGHTS = {
    "base": 60.0,
    "match_bonus": 12.0,
    "mismatch_pen": -14.0,
    "active_slot_pen": -6.0,
    "pi_up_bonus": 5.0,
    "pi_micro_up_bonus": 2.0,
    "pi_down_pen": -5.0,
    "pi_micro_down_pen": -2.0,
}

RACE_SHAPE_TRIP_CONSUMPTION_SCORES = {
    "低消耗": 70.0,
    "中低": 66.0,
    "中等": 60.0,
    "高": 52.0,
    "極高": 46.0,
}

RACE_SHAPE_CONTEXT_DELTA_WEIGHTS = {
    "match_bonus": 4.0,
    "mismatch_pen": -8.0,
    "active_slot_pen": -3.0,
    "pi_up_bonus": 2.0,
    "pi_down_pen": -2.0,
    "high_conf_bonus": 0.8,
    "low_conf_pen": -0.8,
    "recent_low_consumption_bonus": 1.0,
    "recent_high_consumption_pen": -1.2,
    "recent_extreme_consumption_pen": -2.0,
}

# ── 顯示尺（DISPLAY SCALE）──────────────────────────────────────────────────
# 加權總分係七個維度嘅**加權平均**，所以永遠困喺各維度自己嘅範圍之內。實測
# 3,438 個 runner（27 個場次，2026-04-12→2026-09-06）：
#     min 49.99 | p10 57.39 | 中位 63.16 | p90 68.85 | max 76.59 | SD 4.393
# 即係 `GRADE_THRESHOLDS` 由 A(80) 一路到 S+(96) 六級**數學上到唔到** —— 27 個
# 場次冇一匹馬過 80，只有四匹過 76。原因唔係「冇好馬」，係兩個最重維度自己封頂：
# `race_shape` 27.4% 權重但觀測上限 73.8，`class_advantage` 14.3% 但上限 65.0，
# 合共 41.7% 權重永久由每匹馬身上扣走約 12 分。
#
# 2026-09-06 沙田第3場：嘉應高昇（官方評分 142 vs 全場次高 109、近 6 仗
# 1-1-1-1-1-1 全部一／二級賽）攞 75.1 分＝全日 120 匹最高分，但印出嚟係
# 「B+ 中上游」。排名啱，個數字讀落唔啱。
#
# 呢個仿射變換**只係顯示尺**：slope > 0 而且全體同一條式，所以場內排序
# bit-identical（由 tests/test_display_scale.py 守住），亦唔加任何資訊。
#   anchor 64.0    = B-「中游，基本競爭力存在」，對正實測中位數
#   target_sd 10.0 = 對正 4 分一級嘅階梯（±2.5 SD ≈ 48–96 全幅）
# 原始加權總分保留喺 `ability_score_raw`，所以歷史數字、golden、SIP 門檻同
# backtest 全部仍然可以喺同一把尺上面比較。
DISPLAY_SCALE = {
    "centre": 63.16,       # 實測中位
    "observed_sd": 4.393,  # 實測 SD
    "target_sd": 10.0,     # 目標 SD（階梯設計值）
    "anchor": 64.0,        # 中位馬應該讀到嘅分
    "sample": 3438,
}
DISPLAY_SLOPE = DISPLAY_SCALE["target_sd"] / DISPLAY_SCALE["observed_sd"]


# ── 維度顯示尺（MATRIX_DISPLAY_*）────────────────────────────────────────────
# 七個維度嘅原始分**唔係同一把尺**，但報告一路將佢哋並排印成 0–100，再用同一套
# band 門檻（✅✅ 85 / ✅ 70 / ➖ 55 / ❌ 40）判定。實測 3,438 匹：
#
#   維度            權重    原始全距        SD     中位   永遠出唔到嘅 band
#   檔位與走位      27.4%  39.1–82.0  10.15    63.0   ✅✅
#   騎練訊號        23.6%  51.0–79.0   4.70    60.5   ✅✅ ❌❌
#   級數優勢        14.3%  52.8–76.6   5.46    64.8   ✅✅ ❌❌
#   段速表現        12.8%  33.6–85.5   8.98    60.0   （全部到得）
#   狀態與穩定性     9.8%  37.2–96.0  10.63    57.0   （全部到得）
#   賽績線           8.0%  58.0–96.0  12.26    80.0   ❌ ❌❌
#   馬匹健康         4.0%  55.2–73.7   3.47    66.9   ✅✅ ❌ ❌❌
#
# 即係：**七個維度有五個永遠出唔到 ✅✅**；`馬匹健康` 整個詞彙只有 {✅, ➖}
# ——連一匹真係有醫療問題嘅馬都印唔出 ❌；`賽績線` 反過來永遠出唔到 ❌。
# 而「60 = 中性／冇證據」呢個合約喺 leaf 層本身就唔成立（`馬匹健康` 中位 66.9、
# `賽績線` 中位 80.0），所以只做拉伸唔夠，要連中心一齊校返。
#
# 觸發呢次量度嘅個案（2026-09-06 R3 嘉應高昇）：
#   級數優勢 60.0 → 全體第 21 百分位（真係低，原因見 EXP-20260904-01）
#   馬匹健康 64.4 → 全體第 25 百分位（133 日長休 + 頂磅，唔係「中性」；
#                  修好距今日數之後係 61.3 = 第 8 百分位）
#   檔位與走位 69.4 → 全體第 **75** 百分位，但印住「➖ 中性」，差 0.6 分就 ✅
#
# 同 `DISPLAY_SCALE` 一樣，呢個只係**顯示尺**：`matrix_scores` 保持原始值餵綜合
# 分同所有分析工具，顯示值另存 `matrix_scores_display`，排名 bit-identical
# （由 tests/test_dimension_display_scale.py 守住）。
MATRIX_DISPLAY_CENTRES = dimensions.display_centres()  # 實測中位 → 讀者睇到嘅 60
MATRIX_DISPLAY_GAINS = dimensions.display_gains()  # 10.0 / 實測 SD → 每個維度同一個離散度
MATRIX_DISPLAY_TARGET_SD = 10.0
MATRIX_DISPLAY_SAMPLE = 3438


def to_dimension_display(dimension, raw):
    """維度原始分 → 顯示分。單調遞增，所以唔改任何排序。"""
    value = parse_float(raw)
    if value is None:
        return None
    centre = MATRIX_DISPLAY_CENTRES.get(dimension)
    gain = MATRIX_DISPLAY_GAINS.get(dimension)
    if centre is None or gain is None:
        return clip_score(value)
    return clip_score(60.0 + gain * (value - centre))


def dimension_display_manifest():
    """JSON-safe，入 run contract —— 改咗個尺即係改咗每份報告嘅維度分同 band。"""
    return {
        "target_sd": MATRIX_DISPLAY_TARGET_SD,
        "sample": MATRIX_DISPLAY_SAMPLE,
        "dimensions": {
            key: {"centre": MATRIX_DISPLAY_CENTRES[key], "gain": MATRIX_DISPLAY_GAINS[key]}
            for key in sorted(MATRIX_DISPLAY_CENTRES)
        },
    }


def to_display_scale(raw):
    """原始加權總分 → 顯示分。單調遞增，所以唔改任何排序。"""
    value = parse_float(raw)
    if value is None:
        return None
    return clip_score(DISPLAY_SCALE["anchor"] + DISPLAY_SLOPE * (value - DISPLAY_SCALE["centre"]))


def from_display_scale(display):
    """顯示分 → 原始加權總分（`to_display_scale` 嘅逆函數，未 clip 之前）。"""
    value = parse_float(display)
    if value is None:
        return None
    return DISPLAY_SCALE["centre"] + (value - DISPLAY_SCALE["anchor"]) / DISPLAY_SLOPE


GRADE_THRESHOLDS = (
    (96, "S+"),
    (92, "S"),
    (88, "S-"),
    (84, "A+"),
    (80, "A"),
    (76, "A-"),
    (72, "B+"),
    (68, "B"),
    (64, "B-"),
    (60, "C+"),
    (56, "C"),
    (52, "C-"),
    (48, "D"),
    (0, "E"),
)

CLASS_MICRO_WEIGHTS = {
    "established_bonus": 4.0,
    "starts_20_bonus": 5.12,
    "starts_8_pen": -2.0,
    "season_place_3_bonus": 4.39,
    "season_place_0_pen": -4.0,
}

DISTANCE_MICRO_WEIGHTS = {
    "similar_place_base": 62.0,
    "debut_base": 58.0,
    "unproven_base": 56.0,
    "direct_match_place_base": 72.0,
    "direct_match_small_sample_base": 66.0,
    "same_dist_unplaced_base": 54.0,
    "neutral_base": 60.0
}

TRACK_MICRO_WEIGHTS = {
    "favorable_base": 66.0,
    "unfavorable_base": 58.0,
    "neutral_base": 60.0
}

# 負磅方向：2026-09-04 調轉（EXP-20260904-09）。
#
# 舊版當「輕磅係好事」（≤120 磅 70 分、≥132 磅 54 分），量出嚟場內 AUC 0.4630 ——
# 即係比擲毫更差，方向係反嘅。原因係香港負磅唔係外生嘅負擔，而係讓磅官對馬匹
# 能力嘅**意見**：贏得多就加評分、加負磅。所以頂磅馬係全場公認最好嘅馬。
#
# 讓磅官抹得唔夠：實測斜率 0.389 分/kg vs 慣例 0.5 —— 即係加磅加得唔夠狠。
# 控制住模型自己嘅排名之後，頂磅馬喺模型排名 4+ 嗰批上名率 +8.7pp，
# 95% CI [+3.1, +14.3]（n=254 vs 2246）；排名 1-3 嗰批 −2.4pp、CI 跨零
# —— 即係呢個訊號嘅價值喺「執返模型自己睇低嘅好馬」，唔係加強首選。
#
# 2026-10-10（EXP-20261010-04）：以前呢度仲有 `trend_lighter_bonus` +4／`trend_heavier_pen` −4，
# 讀嘅係**馬匹體重**趨勢唔係負磅，而 risk_score 已經計體重（方向相反）。量過之後剷走：
# 負磅分只計讓磅，分界用實際負磅（負磅 − 見習減磅）。
WEIGHT_MICRO_WEIGHTS = {
    "base": 64.0,
    "light_weight_base": 54.0,   # 讓磅官睇低佢
    "heavy_weight_base": 70.0,   # 讓磅官睇好佢，而且抹得唔夠
}

# EXP-20261111-10（Kelvin 2026-11-11 決定上線）：負磅分改讀官方評分距全場最高評分幾多分。
# 有評分就用評分差距；冇評分（例如部分非讓磅賽／舊存檔）先退返宣佈負磅分界。
WEIGHT_RATING_GAP_LIGHT = 13   # 評分差距 ≥ 13 → 輕（light_weight_base）
WEIGHT_RATING_GAP_HEAVY = 1    # 評分差距 ≤ 1 → 重（heavy_weight_base）
WEIGHT_DECLARED_LIGHT = 120    # 後備：宣佈負磅 ≤ 120
WEIGHT_DECLARED_HEAVY = 132    # 後備：宣佈負磅 ≥ 132

CONSISTENCY_MICRO_WEIGHTS = {
    "debut_base": 58.0,
    "debut_prep_mult": 0.35,
    "base": 58.0,
    "place_mult": 7.0,
    "poor_mult": 5.0,
    "good_form_base": 66.0,
    "neutral_base": 60.0
}

# 風險篩查（唔入分）：只決定 risk_flags、說明文字，同 confidence_score 嘅
# 「篩查分 < 55 再扣」。馬匹健康 leaf 用嘅係 HORSE_HEALTH_CONTEXT_WEIGHTS。
# 以前叫 RISK_MICRO_WEIGHTS，數值一直被健康分覆蓋（2026-10-19 公式審查）。
RISK_SCREEN_WEIGHTS = {
    "base": 68.0,
    "medical_unknown_pen": -6.59,
    "debut_pen": -5.0,
    "draw_pressure_pen": -5.0,
    "distance_unproven_pen": -3.39
}

CONFIDENCE_MICRO_WEIGHTS = {
    "base": 48.0,
    "present_mult": 6.0,
    "jockey_combo_bonus": 5.0,
    "debut_pen": -2.77,
    "high_risk_pen": -5.0
}

DRAW_MICRO_WEIGHTS = {
    "straight_draw_8_plus": 77.45,
    "straight_draw_5_7": 65.0,
    "straight_draw_1_4": 50.0,
    "turn_draw_1_4": 75.0,
    "turn_draw_5_8": 65.0,
    "turn_draw_9_plus": 49.06,
    "stats_base_add": 40.35
}

JOCKEY_MICRO_WEIGHTS = {
    "overseas_g1_base": 85.0,
    "overseas_base": 70.0
}

# 段速分「L400 絕對值」按負磅換算（EXP-20261112-05 → -13；Kelvin 2026-11-12 決定上線，§7 正確性修正，**未證實改善**）。
# 上仗 L400 換算到今仗負磅：L400 + 係數 ×（今仗實際負磅 − 上仗實際負磅），先至過五級門檻。
# 係數 = 同一匹馬唔同仗比較量出嚟嘅每磅慢幾多秒（EXP-20261112-04，按上仗路程）。回放 389 場 Gold 0、Good +0.51pp，冇分層為負。
# 開關畀 forward 退回 arm 用（hkjc_arm_revert_l400_weight.py，forward `l400_weight_post_live`）。
L400_WEIGHT_ADJUST = True
# 段速 FT 組件（EXP-20261114-04；Kelvin 2026-11-14 決定上線）：前段＋全程對 as-of 標準、扣當日快慢，b = 0.5。
# 表 = 本機資料根 HKJC_Sections/pit_sections.json（每個賽日後由 hkjc_pit_sections_build.py 更新）。冇表 = 唔加分。
# 開關畀 forward 退回 arm 用（hkjc_arm_revert_sectional_ft.py，forward `sectional_ft_post_live`）。
SECTIONAL_FT = True
# 2026-11-15 改實測值（Kelvin 決定；EXP-20261114-01 逐段量度：L400 每磅 ~0.008 秒、唔隨路程升；舊值 0.007／0.016／0.021
# 似係「全程」每磅秒數全部加落 L400，中長途高估 2–3.5 倍）。排名影響近零（EXP-20261114-12），係正確性修正。
L400_WEIGHT_SECONDS_PER_LB = ((1200, 0.0077), (1799, 0.0085), (None, 0.0060))   # (上仗路程上限 m, 秒／磅)


def l400_weight_seconds_per_lb(distance) -> float:
    d = float(distance)
    for upper, coef in L400_WEIGHT_SECONDS_PER_LB:
        if upper is None or d <= upper:
            return coef
    return L400_WEIGHT_SECONDS_PER_LB[-1][1]


SPEED_MICRO_WEIGHTS = {
    "base": 60.0,
    "l400_22_4_bonus": 8.62,
    "l400_23_0_bonus": 4.55,
    "l400_23_6_bonus": 3.03,
    "l400_24_0_pen": -0.73,
    "l400_24_6_pen": -5.64,
    "finish_competitive_bonus": 6.52,
    "finish_faster_bonus": 6.0,
    "finish_slightly_faster_bonus": 4.0,
    "finish_avg_bonus": 1.42,
    "finish_slow_pen": -4.0,
    "finish_far_behind_pen": -8.0,
    "l400_trend_up_bonus": 3.0,
    "l400_trend_steady_bonus": 0.58,
    "l400_trend_fluctuate_pen": -1.0,
    "l400_trend_decline_pen": -4.0,
    "engine_progressive_bonus": 3.03,
    "engine_steady_bonus": 1.5,
    "engine_mixed_low_conf_pen": -2.0,
    "engine_fast_slow_pen": -2.5,
    "engine_low_conf_pen": 0.0,
    # 最快第一段（K=4 分段，EXP-20261016-52 預先登記；Kelvin 2026-10-16 決定上線，**未證實**）。
    # 2026-10-27 Kelvin 決定先退回：forward 30 場 Good Δ −3.33pp、頭2換馬淨上名 −1。
    # Facts → Logic 接線同顯示保留；forward 照跑，arm = hkjc_arm_with_first_section.py（4／2／−1／−2），
    # 證實咗先再上線。見 EXP-20261016-53。
    "first_section_fast_bonus": 0.0,
    "first_section_quick_bonus": 0.0,
    "first_section_slowish_pen": 0.0,
    "first_section_slow_pen": 0.0,
    "dist_match_bonus": 1.5,
    "dist_unproven_pen": -1.5,
    "overseas_g1_bonus": 6.0,
    "overseas_g2_bonus": 4.0,
    "overseas_g3_bonus": 1.63,
    "overseas_place_bonus": 1.0
}

TRAINER_MICRO_WEIGHTS = {
    "overseas_g1_base": 85.0,
    "overseas_g23_base": 75.0,
    "overseas_base": 70.0
}

FORM_MICRO_WEIGHTS = {
    "rank_1": 100.0,
    "rank_2": 85.0,
    "rank_3": 75.0,
    "rank_4_5": 60.0,
    "rank_other": 40.0
}

TRAINER_SIGNAL_CONTEXT_WEIGHTS = {
    "horse_history_strong": 4.0,
    "horse_history_supportive": 2.0,
    "horse_history_zero_place": -4.0,
    "horse_history_weak": -2.0,
    "combo_elite": 4.0,
    "combo_positive": 2.0,
    "combo_negative": -2.0,
    "jockey_distance_elite": 3.0,
    "jockey_distance_positive": 1.5,
    "jockey_distance_negative": -2.0,
    "trainer_distance_elite": 2.0,
    "trainer_distance_positive": 1.0,
    "trainer_distance_negative": -1.5,
    "jockey_change_negative": -1.5,
    "combo_jockey_share": 0.55,
    "combo_trainer_share": 0.45,
}

# EXP-20261027-13 arm B：換騎 −1.5 唔分方向，連換上頂級騎師都扣（EXP-20261027-12 P1 對模型 +5.5pp）。
# True = 換上賽日前 365 日頭 6 騎師就唔扣。現行 False；只有實驗 arm 會改。
JOCKEY_CHANGE_SKIP_TOP_UPGRADE = False

HORSE_HEALTH_CONTEXT_WEIGHTS = {
    "base": 68.0,
    "medical_clear_bonus": 2.0,
    "medical_issue_pen": -12.0,
    "medical_recovery_bonus": 6.0,
    "medical_unknown_pen": -5.0,
    "days_le_7_stable_bonus": 2.0,
    "days_le_7_unstable_pen": -1.0,
    "days_le_21_bonus": 2.0,
    "days_le_45_bonus": 1.0,
    "days_gt_75_pen": -3.0,
    # EXP-20261112-18：上游「微增／微減」其實係波幅 > 5 磅；方向錯、冇訊號，剷走（A/B 指標零差）。
    "weight_micro_bonus": 0.0,
    "weight_sharp_change_pen": -5.0,
    "weight_drop_pen": -3.0,
    "weight_gain_pen": -2.0,
    "span_le_12_bonus": 3.0,
    "span_le_18_bonus": 1.5,
    "span_le_32_pen": -2.0,
    "span_gt_32_pen": -4.0,
    # 晨操訊號已統一由 stability 嘅 trackwork_trend_score 獨家計分
    # （2026-07-08 backtest 確認：health/risk 嘅 trackwork 罰分全部移除後零倒退）。
}




class BaseScorer(ABC):
    def __init__(self, horse_data, race_context):
        self.horse_data = horse_data
        self.race_context = race_context
        self.score = 60.0  # Neutral base
        self.reason = ""

    @abstractmethod
    def compute(self):
        """Must return (score, reason)"""
        pass


def clip_score(value, default=60.0):
    try:
        score = float(value)
    except (TypeError, ValueError):
        score = default
    return max(0.0, min(100.0, score))


def compute_grade(ability_score):
    score = clip_score(ability_score, 0)
    for threshold, grade in GRADE_THRESHOLDS:
        if score >= threshold:
            return grade
    return "E"


def parse_float(value):
    if isinstance(value, (int, float)):
        return float(value)
    if not value:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None




def parse_record(value):
    """Parse an HKJC 「(a-b-c-d)」 record tuple.

    The four numbers are **(冠-亞-季-其餘)** — `inject_hkjc_fact_anchors.compute_stats`
    builds them with `pos = min(finish, 4)`, so slot 4 counts every finish worse
    than third. `starts` is therefore the SUM, never the fourth number.

    This used to read the tuple as `(wins, seconds, thirds, starts)`. A horse
    that is six-for-six at the distance reads 同程 (6-0-0-0) → the old code saw
    `starts=0`, so every "does this horse have a same-distance sample?" test
    failed for exactly the horses with a perfect same-distance record
    (2026-09-06 R3 嘉應高昇: 6 wins from 6 at 1200m → distance_score 66
    「樣本有限」 instead of 72, same_distance_signal 60 instead of 72).
    """
    if not value:
        return None
    text = str(value)
    match = re.search(r"\((\d+)-(\d+)-(\d+)-(\d+)\)", text)
    if not match:
        return None
    wins, seconds, thirds, rest = (int(part) for part in match.groups())
    return {
        "wins": wins,
        "seconds": seconds,
        "thirds": thirds,
        "starts": wins + seconds + thirds + rest,
        "places": wins + seconds + thirds,
    }




def score_band(score):
    score = clip_score(score)
    if score >= 85:
        return "✅✅"
    if score >= 70:
        return "✅"
    if score >= 55:
        return "➖"
    if score >= 40:
        return "❌"
    return "❌❌"


def matrix_score_tone(score):
    """維度分數語氣唯一真源（供 _explain 與 foreign_scored 共用）。"""
    score = float(score)
    if score >= 80:
        return "偏強"
    if score >= 68:
        return "中上"
    if score >= 55:
        return "中性"
    if score >= 40:
        return "偏弱"
    return "明顯偏弱"

# 完成時間趨勢 ±5（FINISH_TREND_MICRO_WEIGHTS）已於 2026-10-16 剷走（EXP-20261016-16，§7）：
# 引擎搵「進步」但 Facts 寫「📈改善中」，+5 由 2026-06-19 接線起從未觸發，上線嘅只係單邊 −5；
# 同一個完成時間偏差已經由 SpeedScorer 嘅「步速修正等級」計分。

# 配備訊號：全部只做顯示，唔入分。
#   除去配備 −3（2026-07-10 用 v1 回測加入）已於 2026-10-29 剷走（EXP-20261010-05）：
#   v3 dev 286 場 NDCG +0.0021 CI 清零（Holm p 0.016），預先登記 forward 59 場
#   Gold／Good Δ 0、NDCG +0.0004 → 過關。
#   初戴（任何/淨眼罩/晨操預演 gated）全部 NULL 或過擬合（TRAIN 升 TEST 唔升）
#   → 只做顯示。詳見 memory hkjc-gear-module-spec。
# 官方傷患記錄頁點入馬匹健康分（EXP-20261020-02 預先登記，未判決）。
#   "off"      = 唔入分（live 預設；只顯示）
#   "issue"    = 短評冇事故但有官方記錄 → 行醫療事故 −12（有康復證據 +6）
#   "no_clear" = 短評冇事故但有官方記錄 → 唔俾醫療清白 +2
# 淨「表現」覆檢唔計。改呢個值 = 改模型，要跟判決。
OFFICIAL_INJURY_SCORING = "off"

# 晨操入唔入排名（EXP-20261029-02，Kelvin 2026-10-29 決定退出）。
#   "off" = 晨操 leaf 同初出馬備戰分一律中性 60，只顯示（live 預設）
#   "on"  = 舊讀法（首尾快操比趨勢 + 課數活躍度）
# 證據：剷走 135 場排名郁、Gold／Good 0.00；十六個新讀法冇一個贏。改呢個值 = 改模型。
TRACKWORK_SCORING = "off"

TRACKWORK_MICRO_WEIGHTS = {
    # 1. LLM 綜合文字指標 (Text-based trend)
    "rebound_base": 66.0,    # 翻案復刻
    "improving_base": 70.0,  # 加強
    "slowing_base": 46.24,   # 放緩 (ML Optimized: Harsher penalty)
    "neutral_base": 60.0,    # 中性

    # 2. 真實操練次數指標 (Raw exercise numerical multipliers)
    "gallop_weight": 0.5,    # 每課快操加分
    "trial_weight": 1.0,     # 每課大閘加分
    "trotting_weight": 0.1,  # 每課踱步加分
    "swimming_weight": 0.05, # 每課游水加分
    "activity_cap": 8.0,     # 活躍度加分上限 (防操過籠)；計數全部 ≥ 0，所以冇下限
}
