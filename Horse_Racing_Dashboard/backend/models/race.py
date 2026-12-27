"""
Pydantic models for race analysis data.
"""
from pydantic import BaseModel
from typing import Optional, List
from enum import Enum


class Region(str, Enum):
    HKJC = "hkjc"
    AU = "au"


class AnalystName(str, Enum):
    KELVIN = "Kelvin"
    HEISON = "Heison"


class RatingDimension(BaseModel):
    name: str
    category: str  # 核心 / 半核心 / 輔助
    value: str      # ✅ / ➖ / ❌
    rationale: str


class DimensionDetail(BaseModel):
    """One row of the AU engine's per-dimension breakdown.

    The analysis markdown carries far more than the ✅/➖ symbol the dashboard
    used to surface: the score, its ranking weight, the weighted contribution,
    the engine's own verdict, and -- the part that matters for reading -- how
    many starts/trials each judgement actually rests on. Measured 2026-09-02:
    477 of 477 horses had all of it in the file and 0% reached the payload.

    `ranking_weighted` is False for the two dimensions the engine prints but
    explicitly marks 「參考·不入排名」(檔位形勢, 賽績線). They are kept rather
    than dropped so the UI can show them as non-scoring instead of silently
    hiding them.
    """
    name: str
    score: Optional[float] = None
    # 2026-09-03: the engine's summary table used to print a ranking weight as a
    # percentage; EXP-20260902-07 replaced it with a raw composition coefficient
    # (`0.3710`, no `%`) because the gains were folded into it. The two are not
    # the same quantity, so a coefficient must never be rendered as a percent --
    # exactly one of these is set per row.
    weight_pct: Optional[float] = None
    coefficient: Optional[float] = None
    contribution: Optional[float] = None
    # HKJC (2026-10-10): raw-ruler score and weight × (raw − 60). The strip used to
    # multiply the DISPLAY score, so its bars did not add up to the real score.
    score_raw: Optional[float] = None
    impact: Optional[float] = None
    symbol: Optional[str] = None       # ✅✅ / ✅ / ➖ / ❌ / ❌❌
    category: Optional[str] = None     # 偏強 / 中性 / 偏弱 / 很弱
    verdict: Optional[str] = None      # 判讀
    evidence: list[str] = []           # 數據 lines
    sample_counts: list[str] = []      # "9 場", "1 次試閘" -- evidence thickness
    ranking_weighted: bool = True


class RatingMatrix(BaseModel):
    dimensions: list[RatingDimension]
    base_rating: Optional[str] = None
    adjustment: Optional[str] = None
    override: Optional[str] = None


class HorseAnalysis(BaseModel):
    horse_number: int
    horse_name: str
    horse_name_en: Optional[str] = None
    horse_code: Optional[str] = None  # HKJC brand number, e.g. K178
    hkjc_horse_id: Optional[str] = None  # Exact HKJC id, e.g. HK_2024_K178
    horse_profile_url: Optional[str] = None  # Official HKJC horse profile
    silk_url: Optional[str] = None  # HKJC racing colour image
    jockey: Optional[str] = None
    trainer: Optional[str] = None
    weight: Optional[str] = None
    barrier: Optional[int] = None
    rating: Optional[int] = None  # Official rating number
    age: Optional[int] = None  # HKJC 馬匹頁馬齡（抓頁當日；Kelvin 2026-11-17 排名表）

    # Context
    situation_tag: Optional[str] = None  # 情境標記

    # Performance
    recent_form: Optional[str] = None  # 近六場序列
    rating_manage: Optional[dict] = None  # HKJC 研究訊號，只顯示
    recent_runs: Optional[list[dict]] = None  # HKJC 近績格逐仗表（賽績.md＋馬匹頁；純顯示）
    form_cycle: Optional[str] = None  # 狀態週期
    guest_jockey: Optional[dict] = None  # HKJC 客串騎師，未入分
    run_style_outlook: Optional[dict] = None  # HKJC 預計跑法（參考，唔入評分）
    statistics: Optional[str] = None
    key_runs: Optional[list[str]] = None  # 關鍵場次法醫
    trend_summary: Optional[str] = None  # 趨勢總評

    # HKJC-specific sections
    full_time_speed: Optional[dict] = None  # AU report-captured full-time evidence
    score_overlays: Optional[dict] = None  # AU 綜合分 = 七維 + overlay（EXP-20261101-38）
    speed_forensics: Optional[str] = None  # 🔬 段速法醫
    eem_energy: Optional[str] = None  # ⚡ 形勢與走位 (legacy field name kept for compat)
    forgiveness_file: Optional[str] = None  # 📋 寬恕檔案
    form_line: Optional[str] = None  # 🔗 賽績線

    # AU-specific sections
    horse_profile: Optional[str] = None  # 🐴 馬匹剖析
    core_analysis: Optional[str] = None  # 🧠 核心分析推演

    # Engine & Distance classification (AU + HKJC)
    engine_type: Optional[str] = None  # Type A / Type B / Type C / Type A/B
    engine_type_label: Optional[str] = None  # 前領均速型 / 末段爆發型 etc.
    engine_distance_summary: Optional[str] = None  # Full engine distance text

    # Rating
    rating_matrix: Optional[RatingMatrix] = None
    final_grade: Optional[str] = None  # A+, A, B+, etc.
    ability_score: Optional[float] = None
    # 校準機率（shadow · 未入分，EXP-20261125-07）：{top3, win, fit_until, n_days, model_id, field_n}。
    # 只由 services/model_prob_display（＝ shared_racing model_probability）計；唔入排名。
    model_probability: Optional[dict] = None
    # HKJC official ranking is pure 7D.  The percentile is display-only and is
    # derived from the same score, never a second-stage ranking layer.
    official_ranking_score: Optional[float] = None
    ability_percentile: Optional[float] = None
    distance_score: Optional[float] = None
    distance_suitability_adjustment: Optional[float] = None
    distance_suitability_signal: Optional[str] = None
    same_distance_starts: Optional[int] = None
    same_distance_places: Optional[int] = None
    # Full machine-readable score ledger.  It is intentionally grouped rather
    # than flattened so the dashboard can expose every engine score without
    # confusing raw matrix values, display-scale values and ranking layers.
    scoring_breakdown: Optional[dict] = None
    # 賽前**市場**盤（2026-08-26）。同下面 `predicted_place_odds` 唔同 ——
    # 嗰個係模型推算嘅合理賠率，呢個係 Sportsbet 抓取嗰刻嘅實際市場價。
    # **唔入任何評分。** 抽佢淨係為咗喺 dashboard 預填落注輸入格。
    # 見 EXP-20260826-08：市場價加落排名雖然過閘，但最佳混合比重 w=0.0
    # （純市場），即係模型貢獻為零，而排名等於市場排名就冇 edge。
    market_win_odds: Optional[float] = None
    market_place_odds: Optional[float] = None
    market_odds_captured_at: Optional[str] = None
    # Betfair 交易所最佳買入價：只係落注格底細灰字顯示（Kelvin 2026-11-17），唔入 ROI、唔預填。
    betfair_win_odds: Optional[float] = None
    betfair_place_odds: Optional[float] = None
    betfair_odds_captured_at: Optional[str] = None
    # 市場參考層（D1，2026-10-14）：最早賽前盤去水後嘅機率（0–1）同市場排名。
    # 勝 = power 去水；位 = odds-ratio 去水；前三／前四 = discounted Harville
    # 由市場勝率推算。**係市場推算，唔係模型**，亦唔參與任何排序。
    market_reference_source: Optional[str] = None
    market_rank: Optional[int] = None
    market_priced_runners: Optional[int] = None
    market_win_prob: Optional[float] = None
    market_place_prob: Optional[float] = None
    market_places_paid: Optional[int] = None
    market_top3_prob: Optional[float] = None
    market_top4_prob: Optional[float] = None
    confidence_score: Optional[float] = None
    risk_score: Optional[float] = None
    model_pick_status: Optional[str] = None
    rank: Optional[int] = None
    # AU 混合排名（D11 試上線，收據式 K187）：rank／ability_score／final_grade 跟混合時，
    # 原有模型（純引擎）分同名次留喺呢兩欄。冇收據 = None（generate_static 唔輸出呢兩個 key）。
    engine_ability_score: Optional[float] = None
    engine_rank: Optional[int] = None

    # Evidence thickness. The engine's own 數據信心 counts dimensions that have
    # measured data (X of Y); it is near-constant in practice -- 93.9% of 477
    # horses read 5/5 on 2026-09-02 -- so it separates almost nothing on its
    # own. The per-dimension `sample_counts` in dimension_details are the
    # signal worth reading; this pair is kept because it is cheap and does
    # discriminate at the thin tail (29 horses below 5/5 that day).
    evidence_dimensions: Optional[int] = None
    evidence_dimensions_total: Optional[int] = None
    dimension_details: Optional[list[DimensionDetail]] = None
    # HKJC: non-matrix adjustments applied after the dimensions (e.g. SIP) and the
    # final raw composite, so the strip can show 60 + Σ impact + adjustments = total.
    score_adjustments: Optional[list[dict]] = None
    score_raw_total: Optional[float] = None
    # Raw score of the typical horse (every dimension at its display centre);
    # impacts are measured from it so their sign matches the printed score.
    # None on older reports, whose impacts were measured from raw 60.
    score_impact_baseline: Optional[float] = None
    # HKJC 21-day trackwork (gallops / trials with times, 從化 stay, load, trend).
    trackwork_timeline: Optional[dict] = None
    # HKJC 白話重點（engine summary.py）：headline／plus／minus／watch／gaps。純顯示。
    analysis_summary: Optional[dict] = None

    # Conclusion
    conclusion: Optional[str] = None  # 💡 結論
    core_logic: Optional[str] = None  # 核心邏輯
    data_readout: Optional[List[dict]] = None  # 📊 數據判讀 rows: {label,value,trend,band,reason}
    advantage: Optional[str] = None  # 最大競爭優勢
    risk: Optional[str] = None  # 最大失敗原因

    # Underhorse Signal (3-tier: light/moderate/strong)
    underhorse_triggered: bool = False
    underhorse_level: Optional[str] = None  # 'light' (🟢), 'moderate' (🟡), 'strong' (🔴)
    underhorse_condition: Optional[str] = None
    underhorse_reason: Optional[str] = None

    # Raw text for full display
    raw_text: Optional[str] = None


class TopPick(BaseModel):
    rank: int  # 1-4
    rank_label: Optional[str] = None  # 🥇, 🥈, 🥉, 🏅
    horse_number: int
    horse_name: str
    grade: Optional[str] = None
    checkmarks: Optional[int] = None
    core_rationale: Optional[str] = None
    max_risk: Optional[str] = None
    scenario: Optional[str] = None  # e.g. "Good 4", "Soft 5", "Heavy 8" — from SIP-RR01


class MonteCarloPick(BaseModel):
    mc_rank: int                          # 1, 2, 3 ...
    horse_number: Optional[str] = None    # e.g. "5", "11"
    horse_name: str
    win_pct: float                        # e.g. 19.7
    predicted_odds: Optional[str] = None  # e.g. "$5.07"
    predicted_place_odds: Optional[str] = None  # e.g. "$2.40"
    top3_pct: Optional[float] = None
    top4_pct: Optional[float] = None
    forensic_rank: Optional[str] = None   # e.g. "🥇 #1", "#6"
    divergence: Optional[str] = None      # e.g. "✅ 一致", "❌ ⬆️5"


class RaceAnalysis(BaseModel):
    # AU report-captured registry; legacy reports retain unknown metadata.
    dimension_registry: Optional[dict] = None
    full_time_speed: Optional[dict] = None  # AU captured model/source status
    race_number: int
    distance: Optional[str] = None
    race_class: Optional[str] = None
    track: Optional[str] = None
    venue: Optional[str] = None
    race_name: Optional[str] = None
    race_type: Optional[str] = None
    going: Optional[str] = None

    # Pace prediction
    pace_prediction: Optional[str] = None
    speed_map: Optional[str] = None

    # Horses
    horses: list[HorseAnalysis] = []

    # Verdict
    top_picks: list[TopPick] = []
    # SIP-RR01: dual-scenario top picks. Keys are track conditions, e.g. {"Good 4": [...], "Soft 5": [...]}
    scenario_top_picks: Optional[dict[str, list[TopPick]]] = None
    confidence: Optional[str] = None
    key_variable: Optional[str] = None

    # Pace flip insurance
    pace_flip: Optional[str] = None

    # Underhorse signals summary
    underhorse_signals: Optional[list[str]] = None

    # Raw sections
    battlefield_overview: Optional[str] = None  # 第一部分
    race_summary: Optional[dict] = None  # HKJC 全場重點（engine summary.race_summary）：lines／gap_1_2／tightness
    market_divergence: Optional[dict] = None  # AU 首選早盤分歧（純顯示）：level/icon/top_pick/market_rank/priced
    confidence_notice: Optional[dict] = None  # AU 可信度提示（純顯示）：大爛地「預測可信度較低」
    # AU 混合排名 chip：{label, tooltip, experiment}；冇有效收據 = None（generate_static 唔輸出）
    model_blend: Optional[dict] = None
    score_version: Optional[dict] = None  # 逐匹原始分嘅版本身份（race_snapshot.py）
    verdict_text: Optional[str] = None  # 第三部分
    blind_spots: Optional[str] = None  # 第四部分
    analysis_type: Optional[str] = None  # classic / auto
    scoring_file: Optional[str] = None

    # Monte Carlo simulation results
    monte_carlo_simulation: Optional[list['MonteCarloPick']] = None


class Meeting(BaseModel):
    date: str  # YYYY-MM-DD
    venue: str
    region: Region
    analysts: list[AnalystName] = []
    races: list[RaceAnalysis] = []
    folder_paths: dict[str, str] = {}  # analyst_name -> folder_path
