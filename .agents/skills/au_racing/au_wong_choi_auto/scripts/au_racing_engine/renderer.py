from __future__ import annotations

import math
import html
import base64
import json

from .dimensions import FEATURE_LABELS, MATRIX_LABELS, THIN_EVIDENCE_SCORED_LEAVES, registry_snapshot, SAFETY_DEFAULTS

import csv
import io
import os
import re
from pathlib import Path

from .scoring import clip_score, score_band
from .full_time_speed import render_detail as render_full_time_detail
from .matrix_mapper import MATRIX_FORMULAS
from . import track_going as _track
from . import class_rating as _class_rating


def _reference_tag(key):
    """參考維度 tag。檔位形勢冇六維係數，但佢個檔位分經「大場次檔位」直接加落綜合分，
    唔可以照寫「不入排名」（AU 標籤審計 2026-11-13 #5）。dashboard `parser_au` 認「（參考…）」。"""
    from . import draw as _draw_mod
    if key in {"race_shape", "pace_map_score"} and _draw_mod.DRAW_LIVE:
        from .dimensions import ranking_dimension_numeral
        return f"（參考·不入{ranking_dimension_numeral()}維，檔位分經大場次檔位入綜合分）"
    return "（參考·不入排名）"
# 市場參考層：純顯示（D1）。只有 renderer 可以 import，引擎／評分唔准。
from .market_reference import build_market_reference, horse_line as _market_ref_line, method_note as _market_ref_note
from .market_reference import divergence_lines as _market_divergence_lines


ABILITY_LABEL = "綜合戰力分"



# 2026-07-11：track_score 已去重，只喺「場地與地況適性」維度出現。「檔位形勢」而家係
# 純檔位/走位，冇再借用 track_score，所以呢個跨維度別名表清空。
MATRIX_COMPONENT_LABELS = {}


def _ranking_dimension_label():
    """Keep report wording aligned with the effective ranking coefficients."""
    from .dimensions import ranking_dimension_numeral
    from .scoring import MATRIX_WEIGHTS
    return f"{ranking_dimension_numeral(MATRIX_WEIGHTS)}維排名"


def _component_label(key, name):
    return MATRIX_COMPONENT_LABELS.get((key, name)) or FEATURE_LABELS.get(name, name)

REPORT_BANS = ("[FILL]", "PLACEHOLDER", "待補", "分析中")

# 證據厚度安全欄嘅門檻。3 個或以上喺 654 場只觸發 5 次（太罕），2 個觸發 44 次
# （6.7%）而效應最大，所以定 2。
THIN_EVIDENCE_MIN_DEFAULTS = 2
# EXP-20261101-38（用戶 2026-11-01 同意剷走）：安全欄而家有害 —— 3,246 場乾淨窗加上佢首選上名率
# −1.17pp [−2.34, −0.03]，6 段時間 5 段蝕；觸發率由 6.7% 升到 14.3%，主要係 track_score／
# jockey_horse_fit_score 停喺 60（冇喺呢個場地跑過、未同呢個騎師合作過），唔等於能力冇證據。
# 只停對調；`_default_leaf_count` 同觸發清單保留畀 miss_autopsy 標記證據薄嘅馬。
THIN_EVIDENCE_RAIL = False
# 只數**計分**嘅 leaf。0% 權重嘅 leaf（sectional/consistency/distance/...）
# 停留喺預設唔代表個排名分建基於空氣，所以唔應該數入去。


# 綜合分 = 七維矩陣 + 下面三個 overlay（EXP-20261101-38 消融後保留）。逐匹畀 dashboard 顯示，
# 令總分可以喺畫面加返出嚟；每個 overlay 標明佢屬於邊個維度嘅題目。距離轉變罰分已經喺
# 近績質素分入面（狀態與穩定性），唔再加多次，只係標明有冇觸發。
OVERLAYS = (
    ("wet_form", "wet_form_feature", "濕地往績調整", "track"),
    *((("proven_class", "proven_class_feature", "班次證明", "class_weight"),)
      if _class_rating.PROVEN_CLASS_LIVE else ()),   # EXP-20261113-22 已剷
    ("full_time_speed", "full_time_speed_feature", "逐駒全程速度", "pace_perf"),
    ("draw", "draw_feature", "大場次檔位", "race_shape"),
    # 實驗性上線（Kelvin 2026-11-22，forward 退回監察；`people_overlays`）
    ("old_horse", "old_horse_feature", "老馬調整", "stability"),
    ("trainer_residual", "trainer_residual_feature", "練馬師剩餘表現", "jockey_trainer"),
    ("people_prize", "people_prize_feature", "騎練總獎金", "jockey_trainer"),
    # 實驗性上線（Kelvin 2026-11-24，EXP-20261124-40）：同「逐駒全程速度」同一題（速度），來源唔同（頭馬時間＋輸距，覆蓋 ~74%）
    ("winning_time_speed", "winning_time_speed_feature", "頭馬時間速度分", "pace_perf"),
)


def overlay_metadata(horses: dict) -> dict:
    out = {}
    for number, horse in horses.items():
        auto = (horse or {}).get("python_auto") or {}
        if not auto:
            continue
        trip = ((auto.get("stability_detail") or {}).get("form_quality") or {}).get("trip_change")
        out[str(number)] = {
            "name": horse.get("horse_name"),
            "pure_7d_score": auto.get("pure_7d_score"),
            "ability_score": auto.get("ability_score"),
            "overlays": [{"key": key, "label": label, "dimension": MATRIX_LABELS.get(dim, dim),
                          "value": round(float(auto.get(field) or 0.0), 4)}
                         for key, field, label, dim in OVERLAYS],
            "trip_change": ({"dimension": MATRIX_LABELS.get("stability"), **trip} if isinstance(trip, dict) else None),
        }
        if auto.get("lpos_status") == "ok":
            out[str(number)]["overlays"].append({"key": "lpos", "label": "末段扣位 Lpos",
                                               "dimension": "總分", "value": auto.get("lpos_adj", 0)})
    return {"schema": "au/overlays-v1", "horses": out}


def _default_leaf_count(auto: dict) -> int:
    """Count the registered legacy numeric defaults, with tolerance 0.005.

    This preserves the existing numeric safety policy; it does not infer
    missing provenance or replace every engine fallback with a shared value.
    """
    fs = auto.get("feature_scores")
    if not isinstance(fs, dict) or not fs:
        # 完全冇 feature_scores = 呢個唔係一匹評過分嘅馬（合成 fixture／舊 Logic），
        # 唔係「冇證據」。當 0，唔准觸發安全欄。第一版當咗 9 個預設，令
        # test_clean_7d_decision_trace_is_explicit 紅 —— 個 test 係啱嘅。
        return 0
    n = 0
    for key in THIN_EVIDENCE_SCORED_LEAVES:
        val = fs.get(key)
        if val is None:
            continue          # 個別 leaf 缺 key 亦當「唔知」，唔算預設
        try:
            if abs(float(val) - SAFETY_DEFAULTS[key]) < 0.005:
                n += 1
        except (TypeError, ValueError):
            continue
    return n


def ensure_verdict(logic_data: dict) -> dict:
    horses = logic_data.get("horses", {})
    ranked = sorted(
        [
            {
                "horse_number": str(num),
                "horse_name": horse.get("horse_name", ""),
                "ability_score": float(horse.get("python_auto", {}).get("ability_score", 0)),
                "grade": horse.get("python_auto", {}).get("grade", ""),
            }
            for num, horse in horses.items()
            if isinstance(horse.get("python_auto"), dict)
        ],
        key=lambda item: (
            -item["ability_score"],
            _horse_number_sort_key(item["horse_number"]),
        ),
    )
    pre_rank_order = [item["horse_number"] for item in ranked]
    # Confidence tier from the top1-top3 ability spread (710-race archive
    # calibration, 2026-07-17): in tight races the top-2 catch >=2 placegetters
    # only 13% of the time while the top-5 catch 72%, so the betting radar must
    # widen; in clear races the top-2 are genuinely strong (winner inside 51%).
    top3_gap = (ranked[0]["ability_score"] - ranked[2]["ability_score"]) if len(ranked) >= 3 else 99.0
    # Separate top1-vs-top2 calibration (710-race review, 2026-07-25): when the
    # pair is within 0.5 points, #1 wins only 17.8% and #2 is not a superior
    # replacement.  Treat them as a tie instead of inventing false precision.
    top2_gap = (ranked[0]["ability_score"] - ranked[1]["ability_score"]) if len(ranked) >= 2 else 99.0
    top_pick_tied = top2_gap < 0.5
    if top3_gap < 2.0:
        confidence_tier, radar_size = "tight", 5
    elif top3_gap < 5.0:
        confidence_tier, radar_size = "medium", 4
    else:
        confidence_tier, radar_size = "clear", 4
    # ── 證據厚度安全欄（2026-08-23）──────────────────────────────────────────
    # 首選有 ≥2 個**計分** leaf 停留喺預設 60（＝「唔知」而唔係「量到中性」）時，
    # 同第 2 位對調。呢個係唯一一個要多因子**計數**才搵得到嘅缺陷 —— 任何單一
    # leaf 嘅預設狀態都細到量唔到。
    #
    # 654 場乾淨語料實測，效應單調而且喺三個獨立分組都一致：
    #   全部 runner   0 個預設 +3.26pp / 1 個 −1.91 / 2 個 −6.14 / 3 個 −6.71
    #   top-3 推介     0 個 +1.70 / 1 個 −0.66 / 2 個 **−10.10**
    #   首選           0 個 +0.44 / 1 個 +2.23 / 2 個 **−17.69**
    # 首選 ≥2 個預設：19/44 上名 = 43.18% vs 基準 58.72%，二項單尾 **p = 0.027**。
    # 對照組貼死基準（0 個 59.15%、1 個 60.94%），所以效應係 specific 而唔係漂移。
    # 配對 bootstrap（654 場，6,000 次）：首選上名 **+1.70pp [+0.15, +3.36]**、
    # 首選頭馬 **+1.39pp [+0.15, +2.75]** —— 兩個都排除零。
    # walk-forward 三個未見過嘅窗口：+1.84 / +2.45 / +0.00，**從未負**。
    #
    # 為咩只對調 1↔2 而唔係降到第 4：對調唔改 top-3 同 top-4 成員，所以
    # `t3prec` / `gold@4` / `pass2` 喺每個窗口都**剛好 +0.0000** —— 結構上
    # 唔可能整壞已經捉對嘅嘢。降到第 4 實測 t3prec −0.111，冇好處。
    #
    # ⚠️ 呢個係**刻意**嘅後置調整，所以 `decision_trace` 會記名，唔會出無名警告。
    thin_swap = None
    if len(ranked) >= 2:
        top_auto = horses[ranked[0]["horse_number"]].get("python_auto") or {}
        n_default = _default_leaf_count(top_auto)
        if THIN_EVIDENCE_RAIL and n_default >= THIN_EVIDENCE_MIN_DEFAULTS:
            ranked[0], ranked[1] = ranked[1], ranked[0]
            thin_swap = {
                "demoted": pre_rank_order[0],
                "promoted": pre_rank_order[1],
                "default_leaf_count": n_default,
            }
    # ⚠️ 安全欄一定要喺 gap / confidence_tier / radar_size 全部計完之後才做。
    # 放喺前面嘅話，`top1_top2_gap` 會用對調後嘅次序計，變成**負數**
    # （2026-08-22 Randwick R1 實測 −0.84），而 `top_pick_tied = gap < 0.5`
    # 就會無條件變 True。呢啲指標描述嘅係**能力分散度**，唔係展示次序。
    trial = logic_data.get("benter_ranking")
    original_ranking = list(ranked)
    if isinstance(trial, dict) and trial.get("status") == "locked":
        order = trial.get("ranking") or []
        by_number = {item["horse_number"]: item for item in ranked}
        if len(order) == len(by_number) and set(order) == set(by_number):
            ranked = [by_number[number] for number in order]
    watch_limit = max(4, radar_size)
    for idx, item in enumerate(ranked, start=1):
        auto = horses[item["horse_number"]]["python_auto"]
        auto["rank"] = idx
        auto["model_pick_status"] = "MODEL_TOP_PICK" if idx <= 2 else ("WATCH" if idx <= watch_limit else "NO_PICK")
        item["rank"] = idx
        item["model_pick_status"] = auto["model_pick_status"]
    watchlist = _build_rank_4_6_watchlist(ranked, horses)
    pace_figure_coverage = _pace_figure_coverage(horses)
    post_rank_order = [item["horse_number"] for item in ranked]
    verdict = {
        "ranking": ranked,
        "top2": ranked[:2],
        "top4": ranked[:4],
        "rank_4_6_watchlist": watchlist,
        "confidence_tier": confidence_tier,
        "top1_top2_gap": round(top2_gap, 2),
        "top_pick_tied": top_pick_tied,
        "top1_top3_gap": round(top3_gap, 2),
        "radar_size": radar_size,
        "radar": ranked[:radar_size],
        "pace_figure_coverage": pace_figure_coverage,
        "decision_trace": {
            "contract": "clean_7d_static",
            "pre_rank_order": pre_rank_order,
            "post_rank_order": post_rank_order,
            "changed": pre_rank_order != post_rank_order,
            "thin_evidence_swap": thin_swap,
            "reason": (
                f"Top pick had {thin_swap['default_leaf_count']} scored leaves at the "
                f"60.0 default (no evidence, not measured-neutral); swapped with #2 "
                f"per the evidence-thickness rail. Top-3/top-4 membership unchanged."
                if thin_swap else
                "Official ranking equals matrix score plus the declared wet-form and "
                "proven-class overlays; report-only evidence does not rerank horses."
            ),
        },
    }
    if isinstance(trial, dict):
        verdict["benter_ranking"] = trial
        verdict["original_ranking"] = [{"horse_number": x["horse_number"], "horse_name": x["horse_name"]}
                                       for x in original_ranking]
    logic_data["python_auto_verdict"] = verdict
    return verdict


def _pace_figure_coverage(horses: dict) -> dict:
    """Summarise race-level PF provenance without mistaking unknown legacy data for missing.

    初出馬（`career_race_starts == 0`）唔計入分母：佢哋冇正式往績，PF 本來就冇得計，
    唔係數據缺失。2026-10 中試閘速度搬去試閘備戰之後初出馬 100% 冇 PF，
    10-19 → 11-09 有 76% 嘅警報純粹因為初出馬（EXP-20261110-05）。
    `career_race_starts` 缺失 = 唔知 → 照計（唔會靜靜收埋真缺失）。
    """
    missing_labels = {"missing_neutral", "no_spread"}
    known = covered = debut_excluded = 0
    for horse in horses.values():
        if isinstance(horse, dict) and horse.get("career_race_starts") == 0:
            debut_excluded += 1
            continue
        auto = horse.get("python_auto") if isinstance(horse, dict) else None
        provenance = auto.get("score_provenance") if isinstance(auto, dict) else None
        if not isinstance(provenance, dict) or "pace_figure_score" not in provenance:
            continue
        known += 1
        if str(provenance.get("pace_figure_score") or "") not in missing_labels:
            covered += 1
    eligible = len(horses) - debut_excluded
    pct = (100.0 * covered / known) if known else None
    enough_evidence = known >= max(1, (eligible + 1) // 2)
    alert = bool(enough_evidence and pct is not None and pct < 90.0)
    if alert:
        status = "low"
    elif pct is not None:
        status = "ok"
    elif horses and eligible == 0:
        status = "all_debut"
    else:
        status = "unavailable"
    return {
        "covered": covered,
        "known": known,
        "field_size": len(horses),
        "debut_excluded": debut_excluded,
        "pct": round(pct, 1) if pct is not None else None,
        "alert": alert,
        "status": status,
    }


def _display_tags(auto: dict) -> dict:
    """Merge the live Lpos signal into the existing AU tag metadata."""
    original = auto.get("tags")
    if auto.get("lpos_avg4") is None or not auto.get("lpos_adj"):
        return original if isinstance(original, dict) else {}
    tags = {k: list(v) for k, v in original.items() if isinstance(v, list)} if isinstance(original, dict) else {}
    try:
        adj = float(auto.get("lpos_adj") or 0)
        avg = float(auto["lpos_avg4"])
        if adj and math.isfinite(adj) and math.isfinite(avg):
            tags.setdefault("good" if adj > 0 else "bad", []).insert(0, {
                "label": f"末段扣位 Lpos {avg:.2f}（{adj:+.4f} 分）",
                "why": "試上線・forward 監察中（EXP-20261216-08，2,500 場判，約 2027-01 尾）",
                "scored": True, "impact": adj,
            })
    except (KeyError, TypeError, ValueError):
        pass
    return tags


def render_race_markdown(logic_data: dict, meeting_dir: Path | None = None) -> str:
    verdict = ensure_verdict(logic_data)
    race = logic_data.get("race_analysis", {})
    horses = logic_data.get("horses", {})
    # 市場參考（D1）：喺排名**已經定咗之後**先計，只讀唔寫 —— 唔會郁到
    # python_auto、_data 或者 CSV。`meeting_dir` 用嚟搵 odds_history.json 最早快照。
    market_ref = build_market_reference(horses, meeting_dir, race.get("race_number"))
    top_pick = (verdict.get("top4") or [{}])[0]
    divergence = _market_divergence_lines(market_ref, top_pick.get("horse_number"),
                                          top_pick.get("horse_name", "")) if top_pick else []
    encoded_registry = base64.b64encode(json.dumps(registry_snapshot(), sort_keys=True,
        separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()).decode("ascii")
    time_metadata = {"schema": "au/full-time-v1", "race": race.get("full_time_speed"), "horses": {
        str(n): {"name": h.get("horse_name"), "detail": (h.get("python_auto") or {}).get("full_time_speed_detail")}
        for n, h in horses.items()}}
    encoded_time = base64.b64encode(json.dumps(time_metadata, sort_keys=True,
        separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()).decode("ascii")
    encoded_overlays = base64.b64encode(json.dumps(overlay_metadata(horses), sort_keys=True,
        separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()).decode("ascii")
    tag_metadata = {"schema": "au/tags-v1", "horses": {
        str(n): {"name": h.get("horse_name"), "tags": _display_tags(h.get("python_auto") or {})}
        for n, h in horses.items()
        if isinstance((h.get("python_auto") or {}).get("tags"), dict)
        and "_error" not in (h.get("python_auto") or {}).get("tags")
        or ((h.get("python_auto") or {}).get("lpos_avg4") is not None
            and (h.get("python_auto") or {}).get("lpos_adj"))}}
    encoded_tags = base64.b64encode(json.dumps(tag_metadata, sort_keys=True,
        separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()).decode("ascii")
    lines = [
        f"<!-- wc-au-full-time:v1:{encoded_time} -->",
        f"<!-- wc-au-overlays:v1:{encoded_overlays} -->",
        f"<!-- wc-au-tags:v1:{encoded_tags} -->",
        f"<!-- wc-au-dimensions:v1:{encoded_registry} -->",
        _panorama(race, verdict, horses, divergence),
        "",
        "## [第二部分] 🛡️ 戰馬矩陣剖析",
        "",
    ]
    if "original_ranking" in verdict:
        original_json = json.dumps(verdict["original_ranking"], ensure_ascii=True, separators=(",", ":"))
        lines.insert(0, f"<!-- wc-au-original-ranking:v1:{original_json} -->")
    if market_ref.get("runners") or market_ref.get("note"):
        lines.extend([_market_ref_note(market_ref), ""])
    for horse_num, horse in _horses_by_rank(horses):
        lines.extend(_render_horse_section(horse_num, horse, horse["python_auto"],
                                           market_line=_market_ref_line(market_ref, horse_num)))
    lines.extend(_render_verdict(verdict, horses, race, divergence))
    return "\n".join(lines).strip() + "\n"


def render_race_csv(logic_data: dict) -> str:
    ensure_verdict(logic_data)
    output = io.StringIO()
    from .scoring import FEATURE_KEYS
    fields = [
        "race_number",
        "horse_number",
        "horse_name",
        "jockey",
        "trainer",
        "rank",
        "pure_7d_score",
        "base_7d_score",
        "final_rank_score",
        "ability_score",
        "wet_form_feature",
        "proven_class_feature",
        "full_time_speed_feature",
        "draw_feature",
        "old_horse_feature",
        "trainer_residual_feature",
        "people_prize_feature",
        "winning_time_speed_feature",
        "grade",
        "model_pick_status",
        "watchlist_level",
        "watchlist_reasons",
        *FEATURE_KEYS,
    ]
    lpos_fields = ("score_pre_lpos", "lpos_avg4", "lpos_adj")
    if any((h.get("python_auto") or {}).get("lpos_status") in ("ok", "no_history")
           for h in logic_data.get("horses", {}).values()):
        fields.extend(lpos_fields)
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    race_number = logic_data.get("race_analysis", {}).get("race_number", "")
    for horse_num, horse in _sorted_horses(logic_data.get("horses", {})):
        auto = horse.get("python_auto", {})
        row = {
            "race_number": race_number,
            "horse_number": horse_num,
            "horse_name": horse.get("horse_name", ""),
            "jockey": horse.get("jockey", ""),
            "trainer": horse.get("trainer", ""),
            "rank": auto.get("rank", ""),
            "pure_7d_score": auto.get("pure_7d_score", ""),
            "base_7d_score": auto.get("base_7d_score", ""),
            "final_rank_score": auto.get("final_rank_score", ""),
            "ability_score": auto.get("ability_score", ""),
            "wet_form_feature": auto.get("wet_form_feature", ""),
            "proven_class_feature": auto.get("proven_class_feature", ""),
            "full_time_speed_feature": auto.get("full_time_speed_feature", 0),
            "draw_feature": auto.get("draw_feature", 0),
            "old_horse_feature": auto.get("old_horse_feature", 0),
            "trainer_residual_feature": auto.get("trainer_residual_feature", 0),
            "people_prize_feature": auto.get("people_prize_feature", 0),
            "winning_time_speed_feature": auto.get("winning_time_speed_feature", 0),
            "grade": auto.get("grade", ""),
            "model_pick_status": auto.get("model_pick_status", ""),
            "watchlist_level": auto.get("watchlist_level", ""),
            "watchlist_reasons": ";".join(auto.get("watchlist_reasons", []) or []),
        }
        row.update(auto.get("feature_scores", {}))
        if "score_pre_lpos" in fields:
            row.update({key: auto.get(key, "") for key in lpos_fields})
        writer.writerow(row)
    return output.getvalue()


def render_meeting_csv(results: list[dict]) -> str:
    rows = []
    for logic_data in results:
        reader = csv.DictReader(render_race_csv(logic_data).splitlines())
        rows.extend(dict(row) for row in reader)
    if not rows:
        return ""
    output = io.StringIO()
    fields = list(rows[0].keys())
    for row in rows[1:]:
        fields.extend(key for key in row if key not in fields)
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def write_race_outputs(logic_path: Path, logic_data: dict) -> tuple[Path, Path]:
    stem = logic_path.stem.replace("_Logic", "")
    md_path = logic_path.with_name(f"{stem}_Auto_Analysis.md")
    csv_path = logic_path.with_name(f"{stem}_Auto_Scoring.csv")
    _atomic_write_text(md_path, render_race_markdown(logic_data, meeting_dir=logic_path.parent))
    _atomic_write_text(csv_path, render_race_csv(logic_data))
    return md_path, csv_path


def validate_report_text(text: str) -> list[str]:
    return [f"REPORT-001 contains banned term: {term}" for term in REPORT_BANS if term in text]


def _going_box_advisory(race):
    """Report-only track-condition confidence flag for box-trifecta staking.
    Does NOT affect ranking / 綜合戰力分. Grounded in the archive box-trifecta
    (all 3 placers within top-4) hit-rate by going over 616 races:
    Good/Firm 16.2%, Soft 13.8%, Heavy 8.9%. Wet (esp. Heavy) finds the winner
    fine but 2nd/3rd go chaotic, so widen the box / size down rather than trust top-4."""
    going = str(race.get("going") or "").strip()
    m = re.search(r"(Soft|Heavy)\s*([0-9]+)?", going, re.I)
    if not m:
        return []
    kind = m.group(1).lower()
    level = int(m.group(2)) if m.group(2) else 0
    if kind == "heavy":
        conf = "🔴 低"
        advice = ("Heavy 場位次高度混亂：歷史 box-trifecta 命中率 ≈ 8.9%，約為好/快地 (16.2%) 一半。"
                  "冠軍仍具參考性，惟 2/3 名隨機性大。建議：box 由 4 匹擴至 5–6 匹，或減注。")
    elif kind == "soft" and level >= 7:
        conf = "🟠 中低"
        advice = "Soft 7+ 偏濕：位次穩定性下降 (box ≈ 13–14%)。建議：box 適度擴至 5 匹或減注。"
    elif kind == "soft":
        conf = "🟡 中"
        advice = "Soft 5–6：輕微濕地影響 (box ≈ 13.8%)，可正常注碼，惟留意位次波動。"
    else:
        return []
    return [
        f"> **⚠️ 場地位置信心：{conf}**（{going}）",
        f"> {advice}",
        "> _綜合戰力分已計入濕地往績（going suitability feature）；上述為落注 box 闊度建議。_",
        "",
    ]


def _confidence_tier_text(verdict) -> str:
    tier = verdict.get("confidence_tier") or "medium"
    gap = verdict.get("top1_top3_gap")
    radar = verdict.get("radar_size", 4)
    if verdict.get("top_pick_tied"):
        top2_gap = verdict.get("top1_top2_gap")
        return (
            f"頭兩匹實質並列（差 {top2_gap}）— #1/#2 同級睇待；"
            f"模型 Top {radar} 作雷達"
        )
    labels = {
        "tight": f"分數擠迫（頭三差 {gap}）— 建議圍捕：模型 Top {radar} 同級睇待",
        "medium": f"中等分野（頭三差 {gap}）— 常規：Top 2 主選、Top {radar} 雷達",
        "clear": f"分數清晰（頭三差 {gap}）— Top 2 主選訊號較強",
    }
    return labels.get(tier, labels["medium"])


def _pace_figure_coverage_text(verdict) -> str:
    coverage = verdict.get("pace_figure_coverage")
    if isinstance(coverage, dict) and coverage.get("status") == "all_debut":
        return "全場初出，冇正式往績可計 PF"
    if not isinstance(coverage, dict) or coverage.get("pct") is None:
        return "舊檔未有 provenance，未能量度"
    debut = coverage.get("debut_excluded") or 0
    debut_note = f"，初出 {debut} 匹唔計" if debut else ""
    label = f"{coverage['pct']:.1f}%（{coverage['covered']}/{coverage['known']}{debut_note}）"
    if coverage.get("alert"):
        return f"⚠️ {label}，低過 90% live gate"
    return f"✅ {label}"


def _safety_default_label():
    defaults = {SAFETY_DEFAULTS[key] for key in THIN_EVIDENCE_SCORED_LEAVES}
    return "預設 60" if defaults == {60.0} else "各項預設值"


def _decision_trace_text(verdict) -> str:
    trace = verdict.get("decision_trace")
    if not isinstance(trace, dict):
        return "未有 trace"
    swap = trace.get("thin_evidence_swap")
    if isinstance(swap, dict):
        # 有名嘅刻意調整 —— 唔可以同「不明原因次序有變」混為一談。
        return (f"證據厚度安全欄：首選 #{swap.get('demoted')} 有 "
                f"{swap.get('default_leaf_count')} 個計分維度冇實測數據（停留{_safety_default_label()}），"
                f"已同 #{swap.get('promoted')} 對調（top-3／top-4 成員不變）")
    if trace.get("changed"):
        return "⚠️ 排名前後次序有變，請查 decision trace"
    return "矩陣＋已聲明 overlay 排名次序一致（冇隱藏後置 rerank）"


def _panorama(race, verdict, horses, divergence=()):
    race_number = race.get("race_number", "")
    distance = race.get("distance", "")
    race_class = race.get("race_class", "")
    speed_map = race.get("speed_map", {}) if isinstance(race.get("speed_map"), dict) else {}
    track_bias = _meeting_track_bias_text(race, speed_map)
    trial = verdict.get("benter_ranking")
    original = {x["horse_number"]: i for i, x in enumerate(verdict.get("original_ranking", []), 1)}
    locked = isinstance(trial, dict) and trial.get("status") == "locked"
    trial_columns = " | 合併勝率 | 原排名 | 截價時間" if isinstance(trial, dict) else ""
    trial_separator = "---:|---:|---|" if isinstance(trial, dict) else ""
    def trial_cells(item):
        if not isinstance(trial, dict):
            return ""
        number = item["horse_number"]
        probability = trial.get("p", {}).get(number) if locked else None
        prob = f"{probability:.2%}" if probability is not None else "—"
        return f" | {prob} | {original.get(number, '—')} | {trial.get('captured_at', '—')}"
    return "\n".join([
        "## [第一部分] 🗺️ 戰場全景",
        "",
        "| 項目 | 內容 |",
        "|:---|:---|",
        f"| 賽事格局 | Race {race_number} / {distance} / {race_class} |",
        f"| **賽事類型** | **`[AU Wong Choi Auto Python {_ranking_dimension_label()}]`** |",
        f"| 場地狀況 | {_inline_text(race.get('going')) or '—'} |",
        f"| 出馬數 | {len(horses)} |",
        f"| 跑道偏差 | {track_bias} |",
        f"| 信心分層 | {_confidence_tier_text(verdict)} |",
        f"| PF 覆蓋 | {_pace_figure_coverage_text(verdict)} |",
        f"| 排名審計 | {_decision_trace_text(verdict)} |",
        "",
        *_going_box_advisory(race),
        *divergence,
        "**🏃 形勢推演**",
        "",
        *_shape_overview_lines(speed_map, horses),
        "",
        "**📊 全場綜合戰力排名**",
        "",
        *(["試上線・forward 監察中" if locked else "未有早更價・模型排名", ""] if isinstance(trial, dict) else []),
        f"| 排名 | 馬號 | 馬名 | {ABILITY_LABEL} | Grade | 資料 | 定位{trial_columns} |",
        "|---:|---:|---|---:|---|:---:|---|" + trial_separator,
        *[
            f"| {item['rank']} | {item['horse_number']} | {item['horse_name']} | {item['ability_score']:.1f} | {item['grade']} | {_coverage_cell(horses[str(item['horse_number'])].get('python_auto', {}))} | {_horse_positioning(horses[str(item['horse_number'])], horses[str(item['horse_number'])].get('python_auto', {}))}{trial_cells(item)} |"
            for item in verdict.get("ranking", [])
        ],
        "",
        "> 「資料」= 評分建基於幾多真數據（非缺失預設）。**薄** = 分數靠少數真訊號，"
        "宜留意；例如缺失段速/騎練評分嘅馬，分數可信度較低。",
    ])


def _coverage_cell(auto: dict) -> str:
    cov = auto.get("data_coverage") if isinstance(auto, dict) else None
    if not isinstance(cov, dict):
        return "—"
    return f"{cov.get('confidence', '—')} {cov.get('coverage_pct', 0):.0f}%"


_BAND_WORD = {"✅✅": "很強", "✅": "偏強", "➖": "中性", "❌": "偏弱", "❌❌": "很弱"}


def _band_label(score):
    b = score_band(score)
    return f"{b} {_BAND_WORD.get(b, '')}".strip()


def _matrix_composition_line(key, auto):
    """Show the component calculation directly; there is no trailing gain.

    Retired leaves can leave weights summing below one: show the neutral
    anchor explicitly, rather than the false equality `68 ×70% =65.6`.
    """
    comps = MATRIX_FORMULAS.get(key)
    if not comps:
        return ""
    fs = auto.get("feature_scores", {})
    parts = [f"{_component_label(key, n)} {clip_score(fs.get(n, 60)):.2f} ×{w*100:g}%" for n, w in comps]
    if abs(sum(w for _, w in comps) - 1.0) > 0.00001:
        parts = [f"（{_component_label(key, n)} {clip_score(fs.get(n, 60)):.2f} −60）×{w*100:g}%"
                 for n, w in comps]
        parts.insert(0, "60")
    raw = 60.0 + sum(
        (clip_score(fs.get(n, 60)) - 60.0) * w for n, w in comps
    )
    raw = clip_score(raw)
    total = float(auto.get("matrix_scores", {}).get(key, 60))
    line = " ＋ ".join(parts) + f" ＝ {raw:.1f}"
    return line


def _clean_subscore_note(note):
    """去掉 sub分 note 尾巴重覆嘅自述分數（個分我哋已經喺前面顯示）。
    只剝走最尾一段（要有分隔符 boundary，唔可以跨過逗號食埋真正內容）。
    兩種格式：『…跑法穩定性 93.0 分。』同『…近績分 54.2』。
    事後修正尾巴（「；[環境] …」「；[級數] …」）要保留——但佢哋令自述分數唔再喺
    結尾（而且嗰個係調整前嘅舊分，同顯示分對唔上），所以先斬開尾巴、清洗頭段、再駁返。"""
    note = str(note or "").strip().rstrip("。 ")
    # 事後修正尾巴嘅 boundary：舊「；[…]」＋新精簡版「；級數偏弱…」「；場地未明…」
    m = re.search(r"；\s*(?:\[|級數偏弱|場地未明)", note)
    head, tail = (note[:m.start()], note[m.start():]) if m else (note, "")
    head = head.rstrip("。 ")
    head = re.sub(r"[，,、；;。]\s*[^，,、；;。]*?\d+(?:\.\d+)?\s*分。?\s*$", "", head)   # 「…, X 93.0 分」
    head = re.sub(r"[，,、；;。]\s*[^，,、；;。]*?分\s*\d+(?:\.\d+)?。?\s*$", "", head)    # 「…, 近績分 54.2」
    return (head.strip(" ，,、；;。") + tail).strip(" ，,、；;。")


def _matrix_subscore_lines(key, auto):
    """每個 sub分點計出嚟：用 leaf scorer 自己嘅 note 解釋（答到『點解近績分 54』）。"""
    comps = MATRIX_FORMULAS.get(key) or []
    fs = auto.get("feature_scores", {})
    notes = auto.get("feature_notes", {})
    out = []
    for name, _w in comps:
        v = clip_score(fs.get(name, 60))
        label = _component_label(key, name)
        note = _clean_subscore_note(notes.get(name, ""))
        out.append(f"{label} {v:.0f} ← {note}" if note else f"{label} {v:.0f}")
    return out


def _form_quality_detail_lines(d):
    """近績質素分（EXP-20261016-06）逐仗拆解：名次 z、獎金級別 z、近期權重，再場內標準化。
    只係將引擎已計好嘅數攤開，唔再計一次分。"""
    if not d:
        return []
    if d.get("fallback"):
        return [f"未有最少兩場完整往績或同場有值嘅馬少過 3 匹 → 沿用舊組合分 {float(d.get('final') or 60):.1f}"]
    lines = ["每仗值 ＝（名次 z ＋ 獎金級別 z）÷ 2；名次 z 按出馬數換算百分位，獎金級別 z 用 log10 獎金，"
             "正數獎金分按名次折算（頭馬全數、最尾 0：大賽輸遠唔會因獎金高而高分）"]
    runs = d.get("runs") or []
    for idx, r in enumerate(runs, start=1):
        recency = "（最近）" if idx == 1 else ""
        prize = f"${float(r['prize']):,.0f}" if r.get("prize") else "獎金未有資料"
        dist = f" {int(float(r['distance']))}m" if r.get("distance") else ""
        head = f"第{idx}仗{recency} {r.get('date', '')}{dist}：第{r.get('finish_pos')}名／{r.get('starters')}匹，{prize}"
        if r.get("z_place") is not None and r.get("z_prize") is not None:
            head += f" → 名次 z {float(r['z_place']):+.2f}、獎金級別 z {float(r['z_prize']):+.2f}"
            raw = r.get("z_prize_raw")
            if raw is not None and abs(float(raw) - float(r["z_prize"])) > 0.005:
                head += f"（原 {float(raw):+.2f}，按名次折算）"
        head += f" → 本仗值 {float(r.get('value') or 0):+.2f}"
        if r.get("weight") is not None:
            head += f" × 近期權重 {float(r['weight']):.1f}"
        lines.append(head)
    if d.get("raw") is not None:
        lines.append(f"加權平均 ＝ {float(d['raw']):+.3f}")
    if d.get("z") is not None and d.get("field_mean") is not None:
        sd_val = float(d.get("field_stdev") or 0)
        floor = float(d.get("sd_floor") or 0)
        floored = f"（成場差距細，用下限 {floor:.4f} 計，免得細差距放大成大分）" if floor and sd_val < floor else ""
        lines.append(f"同場 {int(d.get('field_count') or 0)} 匹有值：平均 {float(d['field_mean']):+.3f}、"
                     f"標準差 {sd_val:.3f}{floored} → 場內 z {float(d['z']):+.2f}"
                     f" → 60 ＋ 20z ＝ {float(d.get('final') or 0):.1f}（0-100 封頂）")
    trip = d.get("trip_change")
    if isinstance(trip, dict):
        lines.append(f"大幅轉程：今場 {float(trip['today']):.0f}m 對上仗 {float(trip['last']):.0f}m"
                     f"（相差 ≥400m）{float(trip['delta']):+.0f}")
        lines.append(f"最終近績質素分 ＝ {clip_score(float(d.get('final') or 60) + float(trip['delta'])):.1f}")
    return lines


def _stability_detail_lines(auto, name):
    """近績分／穩定性分嘅完整評分構成（HK 式透明度）：
    基礎分、每項加減嘅分值同依據、逐仗底分×班次×近期權重，全部攤開。"""
    sd = auto.get("stability_detail")
    if not isinstance(sd, dict):
        return []
    if name == "form_quality_score":
        return _form_quality_detail_lines(sd.get("form_quality") or {})
    if name == "form_score":
        d = sd.get("form") or {}
        lines = []
        if d.get("note"):
            lines.append(str(d["note"]))
        if d.get("surface_transfer_note"):
            lines.append(str(d["surface_transfer_note"]))
        for source in d.get("source_context", []):
            if source.get("source_race_class"):
                prize = f"${source['prize']:,.0f}" if source.get("prize") else "獎金未有資料"
                lines.append(f"來源：{source.get('date', '')} {source.get('venue', '')}，"
                             f"{source['source_race_class']}／{source.get('going', '')}／{prize}")
        rows = d.get("rows") or []
        num_total = 0.0
        wt_total = 0.0
        for r in rows:
            recency = "（最近）" if r.get("idx") == 1 else ""
            cls = f"（{r['cls']}）" if r.get("cls") else ""
            field = f"／{r['field_size']}匹" if r.get("field_size") else ""
            contrib = r["base"] * r["mult"] * r["decay"]
            num_total += contrib
            wt_total += r["decay"]
            lines.append(
                f"第{r['idx']}仗{recency}：第{r['place']}名{field}{cls} → {r['base']:.1f}"
                f" ×班次係數 {r['mult']:.2f} ×近期權重 {r['decay']:.1f} ＝ {contrib:.1f}"
            )
        if rows and d.get("avg") is not None:
            lines.append(f"名次加權平均 ＝ {num_total:.1f} ÷ 權重和 {wt_total:.1f} ＝ {d['avg']:.1f}")
        for b in d.get("bonus") or []:
            ev = f" ← {b['evidence']}" if b.get("evidence") else ""
            lines.append(f"{b['factor']} {float(b['delta']):+.1f}{ev}")
        if (d.get("bonus")) and d.get("final") is not None:
            lines.append(f"最終近績分 ＝ {d['final']:.1f}")
        return lines
    if name == "consistency_score":
        d = sd.get("consistency") or {}
        lines = []
        if d.get("base") is not None:
            lines.append(f"{d.get('base_label', '基礎分')} {float(d['base']):.1f}")
        for a in d.get("adjustments") or []:
            ev = f" ← {a['evidence']}" if a.get("evidence") else ""
            lines.append(f"{a['factor']} {float(a['delta']):+.2f}{ev}")
        for note in d.get("display_notes") or []:
            lines.append(f"（{note}）")
        if d.get("final") is not None and (d.get("adjustments") or d.get("display_notes")):
            lines.append(f"合計（0-100 封頂）＝ {float(d['final']):.1f}")
        return lines
    return []


def _pace_perf_detail_lines(auto, name):
    """速度考驗背景三個 sub 分嘅完整組件（人話版，唔用統計行話）。
    段速分四個組件永遠列晒（冇觸發都寫明點解 0 分）。"""
    sd = auto.get("pace_perf_detail")
    if not isinstance(sd, dict):
        return []
    if name == "pace_figure_score":
        d = sd.get("pace") or {}
        state = d.get("state")
        if state == "no_pf":
            return ["無往績賽事 L600 環境數據 → 中性 60 分，此組件唔影響排名"]
        if state == "no_spread":
            return ["同場有實測數據嘅馬太少 → 中性 60 分"]
        if state == "ok":
            def vs_bench(x):
                if x is None:
                    return "無數據"
                return (f"快過基準 {abs(x):.2f} 秒" if x < 0
                        else f"慢過基準 {abs(x):.2f} 秒" if x > 0 else "貼住基準")
            z = float(d.get("z") or 0)
            if z <= -1.5:
                rank_word = "屬全場最快嗰批"
            elif z <= -0.5:
                rank_word = "快過場內大多數對手"
            elif z < 0.5:
                rank_word = "同場內平均差唔多"
            elif z < 1.5:
                rank_word = "慢過場內大多數對手"
            else:
                rank_word = "屬全場最慢嗰批"
            if d.get("basis") == "own":
                first = (f"本駒近仗末段估算{vs_bench(d.get('value'))}（賽事 L600 對基準＋輸距×0.17 秒）；"
                         f"今場其他馬平均{vs_bench(d.get('mean'))}")
            else:
                first = f"本駒近績所處賽事平均{vs_bench(d.get('value'))}；今場其他馬近績環境平均{vs_bench(d.get('mean'))}"
            lines = [first, f"環境對比：{rank_word} → {_as_float(d.get('final'), 60):.1f} 分（60 為中性）"]
            if d.get("trial_runs"):
                dates = ", ".join(d.get("run_dates") or []) or "日期未明"
                lines.append(f"PF 來源：{d['trial_runs']} 課試閘、{d.get('formal_runs', 0)} 場正式賽；日期：{dates}")
            runs = int(d.get("runs") or 0)
            if 0 < runs < 3:
                lines.append(f"只有 {runs} 次速度環境證據，未經多次重複證實，唔等於穩定速度。")
            return lines

        return []
    if name == "sectional_score":
        d = sd.get("sectional") or {}
        # 冇 PI 嘅馬壓縮做一行（唔好逐行印 ＋0，讀落似壞咗）：「有冇數據」本身
        # 係四度驗證過嘅排名訊號（移除/中性化都蝕），呢度直接講明機制。
        if not d.get("has_pi"):
            base_value = d.get("base")
            base = float(60.0 if base_value is None else base_value)
            return [f"缺 L400 PI 紀錄 → 維持中性 {base:.1f} 分。"
                    "有 PI 紀錄兼末段升位嘅馬先攞到加分；查唔到唔等於跑得差，所以中性而唔係扣分"]
        lines = []
        if d.get("base") is not None:
            lines.append(f"中性基礎分 {float(d['base']):.1f}（冇證據＝中性，唔係扣分）")
        for a in d.get("items") or []:
            delta = float(a["delta"])
            ev = f" ← {a['evidence']}" if a.get("evidence") else ""
            val = f"{delta:+.2f}" if delta else "＋0"
            lines.append(f"{a['factor']} {val}{ev}")
        if d.get("score") is not None and (d.get("items") or ()):
            lines.append(f"合計 ＝ {float(d['score']):.1f}")
        return lines
    if name == "trial_score":
        d = sd.get("trial") or {}
        lines = []
        if d.get("note"):
            lines.append(str(d["note"]))
        if d.get("base") is not None and d.get("adjustments"):
            lines.append(f"基礎分 {float(d['base']):.1f}")
        for a in d.get("adjustments") or []:
            ev = f" ← {a['evidence']}" if a.get("evidence") else ""
            lines.append(f"{a['factor']} {float(a['delta']):+.1f}{ev}")
        if d.get("adjustments") and d.get("final") is not None:
            lines.append(f"合計（0-100 封頂）＝ {float(d['final']):.1f}")
        return lines
    return []


def _race_shape_detail_lines(auto, name):
    """檔位形勢 sub 分嘅完整組件（人話）。"""
    sd = auto.get("race_shape_detail")
    if not isinstance(sd, dict):
        return []
    if name == "pace_map_score":
        d = sd.get("pace_map") or {}
        lines = [f"基礎分 {float(d['base']):.1f}"] if d.get("base") is not None else []
        lines += [str(x) for x in (d.get("lines") or [])]
        if d.get("final") is not None and (d.get("lines")):
            lines.append(f"檔位分 ＝ {float(d['final']):.1f}")
        return lines
    if name == "track_score":
        d = sd.get("track") or {}
        lines = []
        if d.get("base") is not None:
            lines.append(f"基礎分 {float(d['base']):.1f}（同「場地與地況適性」維度共用同一場地往績分）")
        for n in d.get("notes") or []:
            lines.append(str(n))
        if d.get("final") is not None and d.get("notes"):
            lines.append(f"場地往績分 ＝ {float(d['final']):.1f}")
        return lines
    return []


def _track_dim_detail_lines(auto, name):
    """場地與地況適性維度 sub 分（track_score）嘅完整組件（人話）。"""
    if name != "track_score":
        return []
    d = (auto.get("race_shape_detail") or {}).get("track") or {}
    lines = []
    if d.get("base") is not None:
        lines.append(f"基礎分 {float(d['base']):.1f}")
    for n in d.get("notes") or []:
        lines.append(str(n))
    if d.get("final") is not None and d.get("notes"):
        lines.append(f"同場／地況往績分 ＝ {float(d['final']):.1f}")
    return lines


def _class_weight_detail_lines(auto, name):
    """官方評分對位 sub 分嘅完整組件（人話）。"""
    sd = auto.get("class_weight_detail")
    if not isinstance(sd, dict):
        return []
    if name == "class_score":
        d = sd.get("class") or {}
        lines = [f"基礎分 {float(d['base']):.1f}"] if d.get("base") is not None else []
        adjustments = d.get("adjustments")
        if adjustments is None:   # 舊 Logic 冇逐項加減，只有文字
            lines.extend(str(n) for n in d.get("notes") or [])
        else:
            lines.extend(f"{a['factor']} {float(a['delta']):+.2f}" for a in adjustments)
            if not adjustments:
                lines.append("冇規則觸發（出賽 6 場或以上、冇降班）")
        if d.get("final") is not None and (d.get("notes") or adjustments):
            lines.append(f"級數分 ＝ {float(d['final']):.1f}（0-100 封頂）")
        return lines
    if name == "rating_score":
        d = sd.get("rating") or {}
        return [str(x) for x in (d.get("lines") or [])]
    if name == "weight_score":
        d = sd.get("weight") or {}
        lines = []
        if d.get("weight") is not None:
            lines.append(f"今場負磅 {float(d['weight']):.1f}kg（基礎分 {float(d.get('base', 62)):.0f}）")
        for n in d.get("notes") or []:
            lines.append(str(n))
        if d.get("final") is not None and d.get("notes"):
            lines.append(f"負磅分 ＝ {float(d['final']):.1f}")
        return lines
    return []


# 喺騎練訊號計分、但屬於試閘證據嘅項目；報告喺試閘備戰嗰段一併列出（EXP-20261016-79）。
TRIAL_ITEMS_SCORED_IN_JT = ("現役騎師已透過試閘熟習此駒", "試閘手接手，備戰線完整")


def _jt_detail_lines(auto, name):
    """騎練訊號三個 sub 分嘅完整組件（同 stability/pace_perf 一樣嘅透明度）。"""
    if name == "jockey_score":
        d = (auto.get("jt_signal_detail") or {}).get("jockey") or {}
        return [str(x) for x in (d.get("lines") or [])]
    if name == "trainer_score":
        d = (auto.get("jt_signal_detail") or {}).get("trainer") or {}
        lines = []
        if d.get("base") is not None:
            label = f"（{d['base_label']}）" if d.get("base_label") else ""
            lines.append(f"基礎分 {float(d['base']):.1f}{label}")
        if d.get("ly_line"):
            lines.append(str(d["ly_line"]))
        for a in d.get("adjustments") or []:
            ev = f" ← {a['evidence']}" if a.get("evidence") else ""
            lines.append(f"{a['factor']} {float(a['delta']):+.1f}{ev}")
        if d.get("adjustments") and d.get("final") is not None:
            lines.append(f"合計 ＝ {float(d['final']):.1f}")
        return lines
    if name == "trial_speed_score":
        d = auto.get("trial_speed_detail") or {}
        if not d.get("applies"):
            return ["正式賽已有 6 場或以上，試閘速度唔計（中性 60）"]
        if d.get("raw") is None:
            return ["冇試閘 L600 數據 → 中性 60"]
        if (d.get("field_count") or 0) < 3 or d.get("z") is None:
            return [f"試閘個體 L600 {float(d['raw']):+.2f} 秒；同場有試閘數據嘅馬少過 3 匹 → 中性 60"]
        rel = "快過" if float(d["raw"]) < float(d["mean"]) else "慢過"
        return [f"試閘個體 L600 平均 {float(d['raw']):+.2f} 秒（場級 L600 差 + 輸距 × 0.17；負數 = 快過基準）",
                f"同場有試閘數據 {int(d['field_count'])} 匹，平均 {float(d['mean']):+.2f} 秒 → 本駒{rel}場均",
                f"場內標準分 z {float(d['z']):+.2f} → 60 − 20z ＝ {float(d['final']):.1f}"]
    if name in {"jockey_horse_fit_score", "preparation_score"}:
        d = auto.get("preparation_detail" if name == "preparation_score" else "jt_fit_detail") or {}
        lines = []
        if d.get("base") is not None:
            lines.append(f"基礎分 {float(d['base']):.1f}")
        adjustments = d.get("adjustments") or []
        for a in adjustments:
            ev = f" ← {a['evidence']}" if a.get("evidence") else ""
            lines.append(f"{a['factor']} {float(a['delta']):+.1f}{ev}")
        if not adjustments and d.get("no_evidence_default"):
            lines.append("實證調整：無觸發（試閘／人馬往績／換騎訊號均未達門檻）")
            lines.append(f"呢批馬實測前三率低過平均 → 定為 {float(d.get('final', 58.0)):.1f}（唔係 60）")
        elif not adjustments:
            lines.append("實證調整：無觸發（試閘／人馬往績／換騎訊號均未達門檻）")
        elif d.get("final") is not None:
            lines.append(f"合計（0-100 封頂）＝ {float(d['final']):.1f}")
        if name == "preparation_score":
            # 試閘證據喺報告集中喺試閘備戰（用戶 2026-10-16）。下面兩項嘅分仲係喺騎練訊號計 ——
            # EXP-20261016-79 試過搬入試閘備戰計分，排名變差（§8 fixed Good −0.61pp），所以只係顯示喺度。
            jt = auto.get("jt_fit_detail") or {}
            for a in jt.get("adjustments") or []:
                if a.get("factor") in TRIAL_ITEMS_SCORED_IN_JT:
                    ev = f" ← {a['evidence']}" if a.get("evidence") else ""
                    lines.append(f"（喺騎練訊號計分）{a['factor']} {float(a['delta']):+.1f}{ev}")
        return lines
    return []


def _matrix_why(key, score, auto):
    """一句點解：邊個 sub分帶動、邊個拖低、加權後落喺邊個 band。"""
    comps = MATRIX_FORMULAS.get(key)
    band = _band_label(score)
    if not comps:
        return f"加權後 {score:.1f} 分，屬{band}。"
    fs = auto.get("feature_scores", {})
    rows = [(_component_label(key, n), clip_score(fs.get(n, 60)), w) for n, w in comps]
    driver = max(rows, key=lambda r: r[1] * r[2])
    weakest = min(rows, key=lambda r: r[1])
    bits = [f"主要由{driver[0]} {driver[1]:.0f}（佔比 {driver[2]*100:.0f}%）帶動"]
    if weakest[0] != driver[0]:
        verb = "拖低" if weakest[1] < 55 else "為相對最弱一環"
        bits.append(f"{weakest[0]} {weakest[1]:.0f} {verb}")
    return "；".join(bits) + f"；加權 {score:.1f} 分屬{band}。"


def _render_horse_section(horse_num, horse, auto, market_line=None):
    jockey = _display_text(horse.get("jockey"))
    trainer = _display_text(horse.get("trainer"))
    weight = _display_weight(horse.get("weight"))
    barrier = _display_text(horse.get("barrier"))
    data = horse.get("_data", {}) if isinstance(horse.get("_data"), dict) else {}
    # 唯一嘅總分區：評分總覽緊跟 header，之後唔再重覆總分／評級。
    grade_trans = auto.get("grade_transparency", {})
    grade_summary = grade_trans.get("summary", "") if isinstance(grade_trans, dict) else ""
    lines = [
        f"### 【No.{horse_num}】 {horse.get('horse_name', '')} | 騎師: {jockey} | 練馬師: {trainer} | 負重: {weight} | 檔位: {barrier}",
        "",
        f"⭐ 最終評級: **{auto.get('grade', '')}** | {ABILITY_LABEL}: **{float(auto.get('ability_score', 0)):.1f}** | 排名: **{auto.get('rank', '')}**",
        "",
    ]
    # 配備變更（2026-08-26）：**純敘述，唔入排名**。
    # 實測 817 場 / 2,245 條（按馬匹數修正）：首次配戴 −2.15pp、再次配戴 −2.73pp、
    # 除下 OFF FIRST TIME **−3.86pp [−6.94, −0.75]（顯著）**。
    # 加落 ability 四個 k 全部跨 0，而且同 `form_score` 重複（有變更嘅馬 form
    # 平均 59.83 vs 冇嘅 62.10）—— 所以只講唔計。見 EXP-20260826-07。
    # 市場盤（2026-08-26）：**純顯示，唔入排名**（EXP-20260826-08 —— 最佳混合
    # 比重 w=0.0，即係加模型比重只會令 AUC 跌）。出呢行有兩個實際用途：
    #   1) 讀者見到市場點睇，同模型分歧一目了然
    #   2) dashboard 用 `位賠` 預填落注輸入格，唔使逐匹打
    _d = horse.get("_data") or {}
    _wo, _po = _d.get("win_odds"), _d.get("place_odds")
    if _wo or _po:
        bits = []
        if _wo:
            bits.append(f"贏 ${float(_wo):.2f}")
        if _po:
            bits.append(f"位 ${float(_po):.2f}")
        lines += [f"💰 市場盤（賽前）: {' / '.join(bits)}　（唔入評分）", ""]
    if market_line:
        lines += [market_line, ""]
    gear = horse.get("gear_change")
    if gear:
        drop = "OFF" in gear.upper()
        lines += [
            f"🔧 配備變更: {gear}　"
            + ("（歷史上呢類**除下**配備嘅馬上名率低 3.9 個百分點；純參考，唔入評分）"
               if drop else
               "（歷史上有配備變更嘅馬上名率低約 2–3 個百分點；純參考，唔入評分）"),
            "",
        ]
    if grade_summary:
        lines.extend([
            f"#### 🔢 評分總覽（{_ranking_dimension_label()}加權 · Python Auto 引擎）",
            "",
            grade_summary,
            "",
        ])
    lines.extend([
        *_data_readout_lines(auto),
        "#### ⏱️ 逐駒全程速度",
        render_full_time_detail(auto.get("full_time_speed_detail")),
        "同場地、途程、場況及移欄標準比較；km/h 只描述該仗平均速度。今項不採用試閘時間。",
        "",
        "#### ⏱️ 近績解構",
        f"- **近績序列:** `{_display_text(data.get('recent_form') or horse.get('recent_form'))}`",
        f"- **狀態週期:** `{_status_cycle_display(horse, auto) or '-'}`",
        f"- **趨勢總評:** {_trend_summary(horse, auto) or '-'}",
        "",
        "#### 📋 完整賽績檔案",
        *_complete_record_lines(data),
        "",
        "#### 🧠 核心分析",
        f"- {_render_core_logic(horse, auto)}",
        "",
        f"#### 📊 {_ranking_dimension_label()}矩陣＋參考維度逐項拆解",
        "> 每個維度：**評分構成**（點計出個分）→ 每個 sub分嘅來源 → **實證調整** → **判讀** → **數據**。",
    ])
    for key, label in MATRIX_LABELS.items():
        score = float(auto.get("matrix_scores", {}).get(key, 60))
        reason_bundle = auto.get("matrix_reasoning", {}).get(key, {})
        lines.append("")
        lines.append(f"##### {label}：{score:.1f} 分　{_band_label(score)}"
                     + ("　" + _reference_tag(key) if key in _zero_weight_dimensions() else ""))
        comp = _matrix_composition_line(key, auto)
        if comp:
            lines.append(f"  - **評分構成：** {comp}")
            comp_names = [n for n, _w in (MATRIX_FORMULAS.get(key) or [])]
            for name, sub in zip(comp_names, _matrix_subscore_lines(key, auto)):
                lines.append(f"    - {sub}")
                if key == "stability":
                    for dline in _stability_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
                elif key == "pace_perf":
                    for dline in _pace_perf_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
                elif key == "jockey_trainer":
                    for dline in _jt_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
                elif key == "race_shape":
                    for dline in _race_shape_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
                elif key == "class_weight":
                    for dline in _class_weight_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
                elif key == "track":
                    for dline in _track_dim_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
                elif key == "preparation":
                    # EXP-20261016-77：試閘證據集中喺試閘備戰；之前呢個維度冇細項分支。
                    for dline in _jt_detail_lines(auto, name):
                        lines.append(f"      - {dline}")
        if key == "track" and auto.get("wet_form_detail"):
            lines.append(f"  - **濕地往績調整（唔改呢個維度分）：** {_track.wet_overlay_line(auto['wet_form_detail'])}")
        reasoning_text = str(reason_bundle.get("text") or "").strip()
        lines.append(f"  - **判讀：** {reasoning_text}" if reasoning_text
                     else f"  - **判讀：** {_matrix_why(key, score, auto)}")
        fact_lines = reason_bundle.get("anchors") or _matrix_fact_lines(key, horse, auto)
        if key == "form_line":
            fact_lines = _au_formline_table_lines(auto) + list(fact_lines or [])
        if fact_lines:
            lines.append(f"  - **數據：** {fact_lines[0]}")
            for fact in fact_lines[1:]:
                lines.append(f"    - {fact}")

    lines.extend([
        "",
        "#### 主要優勢",
        *[f"- {_humanize_text(item)}" for item in auto.get("advantages", [])],
        "",
        "#### 主要風險",
        *[f"- {_humanize_text(item)}" for item in auto.get("disadvantages", [])],
        "",
    ])
    return lines


def _au_formline_table_lines(auto):
    """賽績線全表：每場過往賽事 — 本駒名次、對手、對手之後班次與戰績（franking）。"""
    rows = auto.get("formline_rows")
    if not isinstance(rows, list) or not rows:
        return []
    lines = []
    validated = 0
    unverifiable = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        date = str(row.get("date") or "").strip()
        race = str(row.get("race") or "").strip()
        finish = str(row.get("finish") or "").strip()
        opponent = str(row.get("opponent") or "").strip()
        next_class = str(row.get("next_class") or "").strip()
        next_result = str(row.get("next_result") or "").strip()
        strength = str(row.get("strength") or "").strip()
        # 跳過查冊失敗嘅延續行／空行（冇日期又冇對手，得個失敗標記）
        if date in {"查冊失敗", "-", ""} and not opponent:
            continue
        if strength in {"-", "--", "N/A"}:
            strength = ""
        # Complete history says「出 N 次」; partial opponent-index history can
        # only truthfully say「見前三 N 次」.  Both still provide an exact win
        # count, so the renderer must follow the same contract as engine_core.
        m = re.search(r"(?:出|見前三)\s*\d+\s*次:\s*(\d+)\s*勝", next_result)
        wins = int(m.group(1)) if m else 0
        if wins >= 1:
            validated += 1
        if "查冊失敗" in next_result or "查冊失敗" in next_class:
            frank = "對手後續查冊失敗（無法驗證）"
            unverifiable += 1
        elif next_class and next_class != "-" and next_result and next_result != "-":
            frank = f"對手其後{next_class} {next_result}"
        elif next_result and next_result != "-":
            frank = f"對手其後{next_result}"
        else:
            frank = "對手後續未有資料"
            unverifiable += 1
        bits = [b for b in (date, race, strength, f"本駒名次 {finish}" if finish else "", f"對手 {opponent}" if opponent else "", frank) if b]
        lines.append("賽績線明細: " + "；".join(bits))
    if lines:
        n = len(lines)
        if validated >= 2:
            verdict = "已受賽果驗證（franked）"
        elif validated == 1:
            verdict = "有基本背書"
        elif unverifiable == n:
            verdict = "對手後續全部查冊失敗，未能驗證"
        else:
            verdict = "暫未有對手後續勝出背書"
        lines.insert(0, f"賽績線兌現度: {validated}/{n} 個對手其後再勝 → {verdict}")
    return lines


def _render_verdict(verdict, horses, race=None, divergence=()):
    lines = [
        "## [第三部分] 🏆 Top 4 位置精選",
        "",
        *(_going_box_advisory(race) if race else []),
        *divergence,
    ]
    labels = ("🥇", "🥈", "🥉", "🏅")
    text_labels = ("第一選", "第二選", "第三選", "第四選")
    for idx, item in enumerate(verdict.get("top4", [])):
        horse = horses[str(item["horse_number"])]
        auto = horse["python_auto"]
        lines.extend([
            f"{labels[idx]} **{text_labels[idx]}**",
            f"- **馬號及馬名:** [{item['horse_number']}] {item['horse_name']}",
            f"- **定位:** {_horse_positioning(horse, auto)}",
            f"- **核心理據:** {_top4_summary(horse, auto)}",
            f"- **最大風險:** {_risk_summary(auto)}",
            f"- **評級 / 戰力分:** {auto.get('grade', '')} / {float(auto.get('ability_score', 0)):.1f}",
            "",
        ])
    watchlist = verdict.get("rank_4_6_watchlist") or []
    if watchlist:
        lines.extend([
            "## Rank 4-6 Danger Watchlist (Report-only)",
            "",
            "| Rank | 馬號 | 馬名 | Level | Gap | 理由 |",
            "|---:|---:|---|---|---:|---|",
        ])
        for item in watchlist:
            reasons = "；".join(_watchlist_reason_label(reason) for reason in item.get("reasons", []))
            lines.append(
                f"| {item['rank']} | {item['horse_number']} | {item['horse_name']} | "
                f"{item['level']} | {item['gap_to_top3']:.2f} | {reasons} |"
            )
        lines.append("")
    lines.extend([
        "## [第四部分] 分析盲區(緊隨第三部分)",
        "",
        f"- ranking 以 `ability_score`（綜合戰力分）排序；`base_7d_score` 係兼容舊檔名，只作{_ranking_dimension_label()}基礎分解釋。",
        "- 單一評分：`綜合戰力分` = `ability_score` = `final_rank_score` = `pure_7d_score + wet_form_feature + full_time_speed_feature + draw_feature + old_horse_feature + trainer_residual_feature + people_prize_feature + winning_time_speed_feature`（大場次檔位 ≥8 匹先有；老馬、練馬師剩餘表現、騎練總獎金係 2026-11-22、頭馬時間速度分係 2026-11-24 實驗性上線）；額外項目缺證據時都係中性 0。",
        "- Rank 4-6 danger watchlist 只係提醒候選，不會交換 Top3 或 Top4 排名。",
        "- 初出馬若正式賽績空白，會較依賴試閘、馬房、走位結構與路程投影，信心不會無上限放大。",
        "- 如 Facts / Logic 更新，應重新執行 AU Auto orchestrator。",
        "",
    ])
    return lines


def _build_rank_4_6_watchlist(ranked, horses):
    if len(ranked) < 4:
        return []
    top3_cutoff = float(ranked[2]["ability_score"]) if len(ranked) >= 3 else 0.0
    watchlist = []
    for item in ranked[3:6]:
        horse = horses[str(item["horse_number"])]
        auto = horse.get("python_auto", {})
        level, reasons, gap = _watchlist_signal(horse, auto, top3_cutoff)
        auto["watchlist_level"] = level
        auto["watchlist_reasons"] = reasons
        auto["watchlist_report_only"] = bool(level)
        if level:
            watchlist.append({
                "rank": item["rank"],
                "horse_number": item["horse_number"],
                "horse_name": item["horse_name"],
                "level": level,
                "gap_to_top3": gap,
                "reasons": reasons,
            })
    return watchlist


def _watchlist_signal(horse: dict, auto: dict, top3_cutoff: float) -> tuple[str, list[str], float]:
    score = float(auto.get("ability_score") or 0.0)
    gap = max(0.0, top3_cutoff - score)
    matrix = auto.get("matrix_scores") or {}
    features = auto.get("feature_scores") or {}
    data = horse.get("_data", {}) if isinstance(horse.get("_data"), dict) else {}
    reasons = []
    if gap <= 2.5:
        reasons.append("near_top3_score")
    if _as_float(matrix.get("stability"), 60.0) >= 66.0:
        reasons.append("stable_enough")
    if _as_float(matrix.get("class_weight"), 60.0) >= 61.5:
        reasons.append("class_weight_ok")
    # trial_score left the model and the report (EXP-20261016-01); jockey/trainer only.
    if _as_float(matrix.get("jockey_trainer"), 60.0) >= 64.0:
        reasons.append("jt_support")
    if _as_float(features.get("distance_score"), 60.0) >= 60.0:
        reasons.append("distance_ok")
    market_low = _as_float(data.get("current_market_low"), None)
    if market_low is not None and market_low <= 15.0:
        reasons.append("market_context")
    timing_recent = _as_float(data.get("timing_600m_recent_speed"), None)
    if timing_recent is not None and timing_recent >= 17.0:
        reasons.append("timing_context")
    if _as_float(data.get("recent_shape_wide_no_cover_count"), 0.0) or _as_float(data.get("recent_shape_early_work_count"), 0.0):
        reasons.append("excuse_shape_context")
    gear_changes = str(data.get("gear_changes") or "").strip().lower()
    if gear_changes and gear_changes != "none":
        reasons.append("gear_context")
    count = len(reasons)
    level = "High" if count >= 5 else "Medium" if count >= 3 else "Low" if count >= 1 else ""
    return level, reasons, round(gap, 4)


def _watchlist_reason_label(reason: str) -> str:
    labels = {
        "near_top3_score": "分差接近 Top3",
        "stable_enough": "穩定性夠",
        "class_weight_ok": "級數/負磅合理",
        "jt_support": "騎練支持",
        "distance_ok": "路程無明顯扣分",
        "market_context": "市場只作背景支持",
        "timing_context": "時間/段速背景支持",
        "excuse_shape_context": "近仗有走位/形勢藉口",
        "gear_context": "配備變動背景",
    }
    return labels.get(reason, reason)


def _as_float(value, default=0.0):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
        return float(match.group(0)) if match else default


def _horses_by_rank(horses):
    ranked = []
    for num, horse in horses.items():
        auto = horse.get("python_auto", {})
        ranked.append((auto.get("rank", 999), _horse_number_sort_key(num), num, horse))
    ranked.sort()
    return [(num, horse) for _, _, num, horse in ranked]


def _sorted_horses(horses):
    return sorted(((str(num), horse) for num, horse in horses.items()), key=lambda item: _horse_number_sort_key(item[0]))


def _horse_number_sort_key(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _display_text(value):
    text = str(value or "").strip()
    return text if text else "-"


def _display_weight(value):
    if value in (None, "", "-"):
        return "-"
    try:
        return f"{float(value):.1f}kg"
    except (TypeError, ValueError):
        text = str(value).strip()
        return text if text.endswith("kg") else f"{text}kg"


def _complete_record_lines(data: dict) -> list[str]:
    facts_section = str(data.get("facts_section") or "")
    rows = _record_rows(facts_section, limit=6)
    if not rows:
        return ["- 可用紀錄不足。"]
    return rows


def _recent_record_excerpt(facts_section: str) -> str:
    lines = [line.strip() for line in facts_section.splitlines() if line.strip().startswith("|") and "| 類型 |" not in line and "|---" not in line]
    if not lines:
        return ""
    rows = []
    for line in lines[:3]:
        cols = [col.strip() for col in line.strip("|").split("|")]
        if len(cols) < 9:
            continue
        kind = cols[1]
        date = cols[2]
        venue = cols[3]
        distance = cols[4]
        placing = cols[7]
        trajectory = cols[9] if len(cols) > 9 else ""
        row = " / ".join(part for part in (kind, date, venue, distance, f"名次{placing}", trajectory) if part and part != "-")
        if row:
            rows.append(row)
    return "；".join(rows)


def _record_rows(facts_section: str, limit: int = 6) -> list[str]:
    lines = [line.strip() for line in facts_section.splitlines() if line.strip().startswith("|") and "| 類型 |" not in line and "|---" not in line]
    rows = []
    for line in lines[:limit]:
        cols = [col.strip() for col in line.strip("|").split("|")]
        if len(cols) < 10:
            continue
        kind = cols[1]
        date = cols[2]
        venue = cols[3]
        distance = cols[4]
        going = cols[5]
        barrier = cols[6]
        placing = cols[7]
        trajectory = cols[9]
        label = "正式" if "試閘" not in kind else "試閘"
        rows.append(
            f"- `{label}` {date} | {venue} | {distance} | 場地 {going} | 檔位 {barrier} | 名次 {placing} | 走勢 {trajectory}"
        )
    return rows


def _latest_formal_result(facts_section: str) -> str:
    for line in _record_rows(facts_section, limit=6):
        if line.startswith("- `正式`"):
            return line.replace("- `正式` ", "", 1)
    if "共 0 正式" in facts_section:
        return "未有正式賽果可供引用。"
    return ""


def _latest_public_result(facts_section: str) -> str:
    for line in _record_rows(facts_section, limit=6):
        if line.startswith("- `試閘`"):
            return line.replace("- `試閘` ", "", 1)
    racecard = re.search(r"上仗結果\(Racecard\): ([^\n]+)", facts_section)
    if racecard:
        return f"最近公開紀錄顯示 {racecard.group(1).strip()}。"
    return ""


def _fact_block_excerpt(facts_section: str, title: str) -> str:
    if not facts_section or title not in facts_section:
        return ""
    lines = facts_section.splitlines()
    start_idx = None
    for idx, line in enumerate(lines):
        if title in line:
            start_idx = idx + 1
            break
    if start_idx is None:
        return ""
    collected = []
    for line in lines[start_idx:]:
        if line.startswith("- **") and title not in line:
            break
        if line.startswith("### "):
            break
        text = line.strip()
        if not text:
            continue
        if text.startswith("|") and ("日期" in text or "---" in text):
            continue
        if text.startswith(">"):
            continue
        if text.startswith("- "):
            text = text[2:]
        collected.append(text)
        if len(collected) >= 3:
            break
    return " ".join(collected)


def _formline_summary(facts_section: str) -> str:
    headline = ""
    headline_match = re.search(r"\*\*綜合評估:\*\* ([^\n]+)", facts_section)
    if headline_match:
        headline = headline_match.group(1).strip()
    rows = []
    for line in facts_section.splitlines():
        text = line.strip()
        if not text.startswith("|") or "頭馬" not in text and "亞軍" not in text and "季軍" not in text:
            continue
        if "日期" in text or "---" in text:
            continue
        cols = [col.strip() for col in text.strip("|").split("|")]
        if len(cols) < 8:
            continue
        opponent = cols[4]
        next_class = cols[5]
        result = cols[6]
        grade = cols[7]
        if opponent:
            rows.append(" / ".join(part for part in (opponent, next_class, result, grade) if part and part != "-"))
        if len(rows) >= 2:
            break
    pieces = []
    text = "；".join(rows)
    headline_lower = headline or ""
    if "無資料" in headline_lower and rows:
        return f"對手後續暫未有足夠實績承接，賽績線現階段只可視為中性偏正面。代表對手包括 {text}。"
    if "強" in headline_lower:
        if rows:
            return f"對手線有一定支撐，唔係普通水位跑返嚟。代表對手包括 {text}。"
        return "對手線有一定支撐，賽績線可信度屬正面。"
    if rows:
        return f"對手後續證明未算厚，但亦唔係完全冇參考。代表對手包括 {text}。"
    return headline



def _energy_summary(facts_section: str) -> str:
    block = _fact_block_excerpt(facts_section, "⚡ 走位消耗摘要")
    clean = block.replace("  ", " ")
    if "極高" in clean:
        return "近仗曾有外疊或蝕位情況，消耗偏重，今次若能跑得更順會有反彈空間。"
    if "中等" in clean:
        return "近仗消耗屬可控範圍，未見特別傷腳程。"
    if "輕微" in clean or "中低" in clean:
        return "近仗走位成本唔高，體力保留算合理。"
    return clean


def _trial_anchor(data: dict, facts_section: str) -> str:
    trial_count = int(float(data.get("trial_count") or 0))
    trial_top3 = int(float(data.get("trial_top3_count") or 0))
    latest = _latest_public_result(facts_section)
    if trial_count > 0:
        base = f"共 {trial_count} 次試閘，其中 {trial_top3} 次前三"
        return f"{base}；最近一課為 {latest}" if latest else base
    return latest


def _l400_anchor(horse: dict, data: dict) -> str:
    value = horse.get("raw_l400") or data.get("raw_l400")
    if value in (None, "", "-"):
        return ""
    try:
        return f"{float(value):.2f} 秒"
    except (TypeError, ValueError):
        return str(value).strip()


def _matrix_fact_lines(key: str, horse: dict, auto: dict) -> list[str]:
    data = horse.get("_data", {}) if isinstance(horse.get("_data"), dict) else {}
    facts_section = str(data.get("facts_section") or "")
    if key == "stability":
        return _compact_fact_lines(
            ("近況總覽", _recent_record_summary(horse, data, facts_section, auto), 320),
            ("狀態週期", _status_cycle_display(horse, auto), 120),
            ("趨勢總評", _humanize_text(horse.get("trend_summary")), 140),
            ("最近正式賽果", _latest_formal_result(facts_section), 220),
            ("試閘交代", _trial_anchor(data, facts_section), 180),
            ("走位消耗", _energy_summary(facts_section), 180),
        )
    if key == "pace_perf":
        return _compact_fact_lines(
            ("引擎與路程", _engine_distance_summary(data), 320),
            ("L400", _l400_anchor(horse, data), 80),
            ("試閘交代", _trial_anchor(data, facts_section), 180),
            ("最近試閘 / 公開紀錄", _latest_public_result(facts_section), 220),
        )
    if key == "race_shape":
        return _compact_fact_lines(
            ("跑法信心", _inline_text(data.get("style_confidence_line")), 80),
            ("預計走法", _humanize_text(_tactical_position(horse)), 120),
            ("跑法摘要", _inline_text(data.get("running_style_line")), 120),
            ("戰術劇本", _humanize_text(_tactical_scenario(horse)), 260),
            ("走位消耗", _energy_summary(facts_section), 180),
        )
    if key == "jockey_trainer":
        return _compact_fact_lines(
            ("騎師 / 練馬師", " / ".join(part for part in (_inline_text(horse.get("jockey")), _inline_text(horse.get("trainer"))) if part and part != "-"), 180),
            ("試閘交代", _trial_anchor(data, facts_section), 180),
            ("狀態週期", _status_cycle_display(horse, auto), 120),
            ("跑法摘要", _inline_text(data.get("running_style_line")), 120),
            ("戰術劇本", _humanize_text(_tactical_scenario(horse)), 260),
        )
    if key == "class_weight":
        return _compact_fact_lines(
            ("生涯背景", _career_background(facts_section), 220),
            ("班次變動", data.get("class_move"), 80),
            ("負磅", _display_weight(horse.get("weight")), 80),
        )
    if key == "track":
        race_context = auto.get("race_context", {}) if isinstance(auto.get("race_context"), dict) else {}
        return _compact_fact_lines(
            ("場地背景", _track_summary(facts_section), 220),
            ("今場掛牌", race_context.get("going"), 80),
            ("Meeting bias", race_context.get("meeting_bias"), 220),
            ("賽道幾何", race_context.get("track_geometry"), 220),
            ("最近正式賽果", _latest_formal_result(facts_section), 220),
        )
    if key == "form_line":
        return _compact_fact_lines(
            ("賽績線", _formline_summary(facts_section), 320),
            ("最近正式賽果", _latest_formal_result(facts_section), 220),
        )
    return []


def _compact_fact_lines(*items: tuple[str, object, int]) -> list[str]:
    lines = []
    for label, value, limit in items:
        text = _inline_text(value)
        if not text or text in {"-", "N/A", "未知"}:
            continue
        lines.append(f"{label}: {_shorten_fact(text, limit)}")
    return lines


def _settle_forecast_table(speed_map: dict, horses: dict) -> list[str]:
    """預測起步位表：我哋 / 官方 Speedmap / 混合，三條並排。

    兩個來源近乎正交（ρ +0.005，EXP-20260902-03），所以**佢哋唔同意本身就係
    一個要睇嘅嘢** —— 表下面會點名分歧最大嗰匹。
    """
    blended = speed_map.get("blended_settle") or {}
    if not blended:
        return []
    ours = speed_map.get("our_settle") or {}
    official = speed_map.get("official_settle") or {}

    def name_of(num):
        horse = horses.get(str(num)) if isinstance(horses, dict) else None
        return (horse or {}).get("horse_name") or f"#{num}"

    rows = ["| 預測定位 | 馬號 | 馬名 | 我哋 | 官方 | 混合 |",
            "|---:|---:|---|---:|---:|---:|"]
    for num, rank in sorted(blended.items(), key=lambda kv: kv[1]):
        our_v = ours.get(num)
        off_v = official.get(num)
        rows.append(f"| {rank} | {num} | {name_of(num)} | "
                    f"{our_v if our_v is not None else '—'} | "
                    f"{off_v if off_v is not None else '—'} | {rank} |")
    rows.append("")
    rows.append("> 「我哋」= 近仗起步位加權平均（越細 = 越前）；「官方」= Sportsbet Speedmap "
                "預測定位序；「混合」= 30% 官方 + 70% 我哋（場內 z-score）。")

    gaps = []
    for num in blended:
        our_v, off_v = ours.get(num), official.get(num)
        if our_v is None or off_v is None:
            continue
        gaps.append((abs(float(our_v) - float(off_v)), num, float(our_v), float(off_v)))
    if gaps:
        gap, num, our_v, off_v = max(gaps)
        if gap >= 2.0:
            who = "官方睇佢搶前，我哋近仗證據話佢守後" if off_v < our_v \
                else "我哋近仗證據話佢搶前，官方睇佢守後"
            rows.append(f"- ⚠️ 兩個來源分歧最大：{num}. {name_of(num)}"
                        f"（我哋 {our_v:g} / 官方 {off_v:g}）—— {who}。")
    return rows


def _shape_overview_lines(speed_map: dict, horses: dict | None = None) -> list[str]:
    leaders = len(speed_map.get("leaders") or [])
    pressers = len(speed_map.get("pressers") or [])
    on_pace = len(speed_map.get("on_pace") or [])
    mid_pack = len(speed_map.get("mid_pack") or [])
    closers = len(speed_map.get("closers") or [])
    lines = _settle_forecast_table(speed_map, horses or {})
    if not lines:
        lines = ["- 今場冇走位證據，落唔到預測定位；以下只按檔位同跑法分佈判讀。"]
    if leaders + pressers + on_pace <= 2:
        lines.append("- 前置馬唔多，邊匹願意主動搶位會直接影響前中段落位。")
    elif leaders + pressers + on_pace >= 5:
        lines.append("- 前面有幾匹都想搶位，出閘後搶位成本會係關鍵。")
    else:
        lines.append("- 前後分佈尚算平均，臨場誰先搵到舒服位置會更重要。")
    if closers >= 2 or mid_pack >= 5:
        lines.append("- 留後馬若入直路前未開始移位，末段未必追得切。")
    else:
        lines.append("- 若前列馬順利搵到遮擋，後面想一氣追過會有一定難度。")
    return lines


def _track_bias_text(track_bias: object, speed_map: dict) -> str:
    raw = _inline_text(track_bias)
    clean = _humanize_text(raw)
    if clean and clean not in {"按 facts / intelligence 判斷", "未明"} and "using barriers" not in raw:
        return clean
    inside = len(speed_map.get("inside_draws") or [])
    outside = len(speed_map.get("outside_draws") or [])
    if inside and outside:
        if inside > outside:
            return "內檔略有幫助，但未到非常鮮明。"
        if outside > inside:
            return "外檔未算絕對輸蝕，轉彎後落位先係關鍵。"
    return "今場未見特別鮮明檔位偏差，仍以臨場落位為主。"


def _meeting_track_bias_text(race: dict, speed_map: dict) -> str:
    meeting = race.get("meeting_intelligence", {}) if isinstance(race.get("meeting_intelligence"), dict) else {}
    profile = race.get("track_profile", {}) if isinstance(race.get("track_profile"), dict) else {}
    bias = _humanize_text(meeting.get("bias_summary"))
    if bias:
        straight = profile.get("straight_m")
        try:
            straight_text = f" 直路僅約 {int(float(straight))}m。" if straight else ""
        except (TypeError, ValueError):
            straight_text = ""
        return (bias + straight_text).strip()
    return _track_bias_text(race.get("track_bias") or speed_map.get("track_bias"), speed_map)


def _career_background(facts_section: str) -> str:
    match = re.search(r"生涯:\s*([^\n]+)", facts_section)
    stage = re.search(r"生涯標記:\s*`?([^`\n]+)`?", facts_section)
    parts = []
    if match:
        parts.append(match.group(1).strip())
    if stage:
        parts.append(stage.group(1).strip())
    return " | ".join(parts)


def _track_summary(facts_section: str) -> str:
    track = re.search(r"同場:\s*([^\n]+)", facts_section)
    going = re.search(r"好地:\s*([^\n]+)", facts_section)
    parts = []
    if track:
        parts.append("同場/同程 " + track.group(1).strip())
    if going:
        parts.append("場地紀錄 " + going.group(1).strip())
    return " | ".join(parts)


def _status_cycle_display(horse: dict, auto: dict | None = None) -> str:
    cycle = (auto or {}).get("preparation_cycle") or {}
    return cycle.get("label") or _humanize_text(horse.get("status_cycle"))


def _trend_summary(horse: dict, auto: dict | None = None) -> str:
    trend = _humanize_text(horse.get("trend_summary"))
    status = _status_cycle_display(horse, auto)
    if not trend:
        return ""
    compact_trend = trend.replace("休後復出", "久休復出").replace("長休復出", "久休復出")
    if status and (compact_trend == status or compact_trend in status or status in compact_trend):
        return ""
    return trend


def _tactical_position(horse: dict) -> str:
    plan = horse.get("tactical_plan")
    if isinstance(plan, dict):
        return str(plan.get("expected_position") or "").strip()
    return ""


def _tactical_scenario(horse: dict) -> str:
    plan = horse.get("tactical_plan")
    if isinstance(plan, dict):
        text = str(plan.get("race_scenario") or "").strip()
        for src, dst in (
            ("於偏慢場面下，", "入直路前，"),
            ("在偏慢場面下，", "入直路前，"),
            ("於偏慢場面下", "入直路前"),
            ("在偏慢場面下", "入直路前"),
            ("偏慢場面下", "入直路前"),
            ("於極慢步速下，", "入直路前，"),
            ("在極慢步速下，", "入直路前，"),
            ("於極慢步速下", "入直路前"),
            ("在極慢步速下", "入直路前"),
            ("極慢步速下", "入直路前"),
            ("因應偏慢場面而", "視乎落位而"),
            ("因應偏慢場面", "視乎落位"),
            ("能從容控制場面節奏並", "若能順利放出並"),
            ("控制場面節奏", "控制走位主動權"),
            ("控制步速", "控制走位主動權"),
            ("以騎功彌補場面節奏劣勢", "以騎功修正走位成本"),
            ("場面節奏劣勢", "走位成本劣勢"),
        ):
            text = text.replace(src, dst)
        return text
    return ""


def _recent_record_summary(horse: dict, data: dict, facts_section: str, auto: dict | None = None) -> str:
    recent = str(data.get("recent_form") or horse.get("recent_form") or "").strip()
    status_cycle = _status_cycle_display(horse, auto) or "-"
    trend = _humanize_text(horse.get("trend_summary")) or "-"
    excerpt = _recent_record_excerpt(facts_section)
    if recent and recent not in {"-", "N/A"}:
        base = f"近績序列 {recent}，現時屬 {status_cycle} 階段，走勢大致可概括為「{trend}」。"
    else:
        base = f"現時屬 {status_cycle} 階段，走勢大致可概括為「{trend}」。"
    if excerpt:
        return f"{base} 最近賽績重點為 {excerpt}。"
    return base


def _engine_distance_summary(data: dict) -> str:
    line = _inline_text(data.get("engine_line"))
    if not line:
        return ""
    distance_match = re.search(r"今仗\s+([0-9]+m)\s+\(([^)]+)\):\s*([0-9場()\-0-9]+)", line)
    engine_match = re.search(r"引擎:\s*([^|]+)", line)
    confidence_match = re.search(r"信心:\s*([^|]+)", line)
    pieces = []
    if engine_match:
        pieces.append(f"現階段引擎輪廓偏向 {engine_match.group(1).strip()}")
    if distance_match:
        pieces.append(f"今次 {distance_match.group(1)} 暫以上 {distance_match.group(2).strip()} 系列作參考")
    if confidence_match and confidence_match.group(1).strip() in {"低", "中"}:
        pieces.append(f"距離投射信心屬{confidence_match.group(1).strip()}，仍要靠臨場表現補證")
    return "，".join(pieces) + "。" if pieces else line


def _horse_positioning(horse: dict, auto: dict) -> str:
    rank = int(auto.get("rank", 99) or 99)
    ability = float(auto.get("ability_score", 0) or 0)
    race_shape = _as_float(auto.get("matrix_scores", {}).get("race_shape"), 60)
    stability = _as_float(auto.get("matrix_scores", {}).get("stability"), 60)
    if rank <= 2 and ability >= 66:
        return "爭勝"
    if rank <= 4 and stability >= 66:
        return "爭位"
    if race_shape >= 66:
        return "形勢型"
    return "保留"


def _seven_d_summary_lines(auto: dict) -> list[str]:
    """六維排名矩陣 digest；function name retained for compatibility."""
    gt = auto.get("grade_transparency") or {}
    rows = [r for r in (gt.get("rows") or []) if isinstance(r, dict)]
    if not rows:
        return []
    # 排名用貢獻（weight×score）；最弱用原始分，兩者都撇走 0 權重維度（如賽績線）
    live = [r for r in rows if float(r.get("weight") or 0) > 0.001]
    if not live:
        return []
    by_contrib = sorted(live, key=lambda r: float(r.get("contribution") or 0), reverse=True)
    by_score = sorted(live, key=lambda r: _as_float(r.get("score"), 60))

    def cell(r):
        return f"{r.get('label', '')} {_as_float(r.get('score'), 60):.0f} {r.get('band', '➖')}"

    pillars = "、".join(cell(r) for r in by_contrib[:2])
    weakest = by_score[0]
    weak_txt = cell(weakest) if _as_float(weakest.get("score"), 60) < 60 else ""

    # 數據信心：邊啲維度靠中性 fallback（無實測），明講
    prov = auto.get("score_provenance") or {}
    gaps = []
    if str(prov.get("pace_figure_score", "")) in ("missing_neutral", "no_spread"):
        gaps.append("L600 賽事環境（PF 未覆蓋）")
    if str(prov.get("rating_score", "")) in ("missing_neutral", "class_proxy"):
        gaps.append("官方 Rating（處女/未評分）")
    conf = f"{len(live) - len(gaps)}/{len(live)} 維度有實測數據" + (
        f"；靠代理/中性：{'、'.join(gaps)}" if gaps else "")

    grade = auto.get("grade", "")
    ability = float(auto.get("ability_score", 0) or 0)
    rank = auto.get("rank", "")
    lines = [
        "#### 📊 數據判讀",
        "",
        f"- 🧭 **{_ranking_dimension_label()}綜合**：綜合戰力分 {ability:.1f}｜Grade {grade}｜排名 {rank}",
        f"- 🟢 **主要支柱**：{pillars}（佔分最重）",
    ]
    if weak_txt:
        lines.append(f"- 🔴 **最弱環節**：{weak_txt}")
    lines.append(f"- 📶 **數據信心**：{conf}")
    lines.append("")
    return lines


def _seven_d_matrix_digest_lines(auto: dict) -> list[str]:
    """逐維一覽：六個排名維度加 report-only reference dimensions。"""
    reasoning = auto.get("matrix_reasoning") or {}
    mscores = auto.get("matrix_scores") or {}
    if not reasoning:
        return []
    out = ["**逐維一覽：**", ""]
    zero_dims = _zero_weight_dimensions()
    leaf_owner = _ranking_leaf_owner()
    for key, label in MATRIX_LABELS.items():
        rb = reasoning.get(key)
        if not isinstance(rb, dict):
            continue
        score = _as_float(mscores.get(key, rb.get("score", 60)), 60)
        dim_tag = "　" + _reference_tag(key) if key in zero_dims else ""
        out.append(f"**{label}：{score:.1f} 分　{_band_label(score)}**{dim_tag}")
        comps = rb.get("components") or []
        if comps:
            for c in comps:
                note = _clean_subscore_note(c.get("note", ""))
                cl = c.get("label", "")
                cv = _as_float(c.get("score", 60), 60)
                # 同一個 leaf 唔印兩次 —— 只喺佢真正入排名嗰個維度下面出。
                leaf = c.get("key") or c.get("name")
                if leaf and key in zero_dims and leaf_owner.get(leaf, key) != key:
                    continue
                # 權重 = 0 嘅 component 要標明，唔好同真·計分項排到一模一樣。
                # 「級數分 60、負磅分 60」排喺 Rating 分隔籬，讀者會以為成個維度
                # 都係死 60 分噪音，其實嗰兩項根本冇入分。
                in_rank = c.get("in_ranking", True)
                # ⚠️ 已經完全退出矩陣嘅葉唔喺「逐維一覽」出現。呢一段係
                # dashboard 嘅資料來源（`parser_au.py` 逐行 parse 佢），所以喺
                # 呢度剷走就等於 dashboard 唔會再顯示。
                # 而家屬於呢類：段速分（2026-08-05 退出，AUC 0.525）、
                # 負磅分（2026-08-01 退出，AUC 0.467）。
                # 呢一段嘅契約係「解釋個分點嚟」—— 一個唔計分嘅數字放喺度只會
                # 令人以為佢有影響。深層拆解仍然保留佢哋做參考。
                leaf_key = c.get("key") or c.get("name")
                if leaf_key and leaf_key not in _MATRIX_LEAVES:
                    continue
                if not in_rank and abs(cv - 60.0) < 0.05:
                    continue
                tag = "" if in_rank else _reference_tag(leaf_key)
                out.append(f"- {cl} {cv:.0f}{tag}" + (f" ← {note}" if note else ""))
        else:
            # 單 leaf 維度（如場地適性）— 用判讀短句
            txt = str(rb.get("text") or "").strip()
            if txt:
                out.append(f"- {txt}")
        out.append("")
    return out


#: 現時仍然喺矩陣公式入面嘅所有葉。退出咗嘅葉唔應該喺「逐維一覽」出現。
_MATRIX_LEAVES = {leaf for comps in MATRIX_FORMULAS.values() for leaf, _w in comps}


def _zero_weight_dimensions() -> set:
    """Return report dimensions absent from (or zeroed in) ranking weights。

    ⚠️ 2026-08-05：`form_line` 權重係 0.0000，但佢照樣以「賽績線：60.2 分 ➖ 中性」
    嘅樣出現，而佢入面有 `form_score`（0.22）—— 於是**近績分同一個數字喺同一匹馬
    嘅拆解出現兩次**（一次喺「狀態與穩定性」，一次喺「賽績線」），讀者會以為
    近績被計咗兩次。Kelvin 就係咁發現嘅。
    """
    try:
        from .scoring import MATRIX_WEIGHTS
    except Exception:  # noqa: BLE001 — 攞唔到權重就當全部入排名，唔好靜靜咁隱藏
        return set()
    return (
        set(MATRIX_FORMULAS) - set(MATRIX_WEIGHTS)
    ) | {k for k, w in MATRIX_WEIGHTS.items() if not w}


def _ranking_leaf_owner() -> dict:
    """leaf → 第一個**有權重**而且包住佢嘅維度。用嚟避免同一個 leaf 印兩次。"""
    zero = _zero_weight_dimensions()
    owner = {}
    for dim, comps in MATRIX_FORMULAS.items():
        if dim in zero:
            continue
        for leaf, _w in comps:
            owner.setdefault(leaf, dim)
    return owner


def _data_readout_lines(auto: dict) -> list[str]:
    """Render the structured 數據判讀 block: six ranking dimensions + references。
    原始數據錨點已移除（2026-07-11，用戶要求）—— 原始事實已散落各維度嘅
    『數據』錨點，唔需要喺呢度重覆一次。"""
    summary = _seven_d_summary_lines(auto)
    digest = _seven_d_matrix_digest_lines(auto)
    if not summary and not digest and not (auto.get("lpos_avg4") is not None and auto.get("lpos_adj")):
        return []
    lines = list(summary) if summary else ["#### 📊 數據判讀", ""]
    lines.extend(_tag_lines(auto))
    lines.extend(digest)
    lines.append("")
    return lines


def _tag_lines(auto: dict) -> list[str]:
    """標籤（`tags.py`，純顯示）：✅ 加分位／⚠️ 扣分位／📌 留意；冇入分嘅寫明（未入分）。"""
    tags = _display_tags(auto)
    if not isinstance(tags, dict) or "_error" in tags:
        return []
    def text(t):
        label = t["label"] + ("" if t.get("scored") else "（未入分）")
        if label.startswith("末段扣位 Lpos"):
            return f'<span title="{html.escape(t["why"], quote=True)}">{html.escape(label)}</span>'
        return label
    out = []
    for icon, tone, name in (("✅", "good", "加分位"), ("⚠️", "bad", "扣分位"), ("📌", "note", "留意")):
        if tags.get(tone):
            out.append(f"- {icon} **{name}**：{'、'.join(text(t) for t in tags[tone])}")
    return out


def _render_core_logic(horse: dict, auto: dict) -> str:
    # 核心分析 = 一句六維排名 framing（最強/最弱維度）+ 一句定位結論。
    # 跑法／戰術劇本只喺「檔位形勢」維度出一次，呢度唔再覆述，避免廢話。
    base = _humanize_text(str(auto.get("core_logic") or "").strip())
    positioning = _horse_positioning(horse, auto)
    risk = _risk_summary(auto)
    pieces = []
    if base:
        pieces.append(base)
    if positioning == "爭勝":
        pieces.append("整體屬於有條件主動爭勝嗰類。")
    elif positioning == "爭位":
        pieces.append("整體較似穩紮穩打嘅爭位份子。")
    elif positioning == "形勢型":
        pieces.append("整體更似要靠場面幫手先最易兌現。")
    else:
        pieces.append(f"現階段仍有保留，尤其要留意 {risk}。")
    return " ".join(piece for piece in pieces if piece)


def _top4_summary(horse: dict, auto: dict) -> str:
    position = _horse_positioning(horse, auto)
    expected_position = _humanize_text(_tactical_position(horse))
    summary = _humanize_text(str(auto.get("core_logic") or "").strip())
    if position == "爭勝":
        prefix = "今場最主要係睇佢能否將自身條件順利兌現。"
    elif position == "爭位":
        prefix = "今場贏馬把握未必最硬，但放入前列範圍相對合理。"
    elif position == "形勢型":
        prefix = "今場更似場面啱先會特別突出嘅一匹。"
    else:
        prefix = "今場仍要靠幾方面同時配合，先較易跑出預期。"
    if expected_position not in {"", "-"}:
        prefix += f" 若能以「{expected_position}」姿態順利入局，會較容易交代。"
    return f"{prefix} {summary}"


def _risk_summary(auto: dict) -> str:
    risks = [_humanize_text(item) for item in auto.get("disadvantages", []) if str(item).strip()]
    if not risks:
        return "暫未見特別鮮明紅旗"
    if len(risks) == 1:
        return risks[0]
    return "；".join(risks[:2])


def _humanize_text(text: object) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    value = " ".join(value.split())
    value = re.sub(r"(?<!段)步速", "場面節奏", value)
    value = re.sub(r"\bpace\b", "節奏", value, flags=re.I)
    value = value.replace("FACTS_SPEED_MODEL", "")
    value = value.replace("FACTS_SHAPE_MODEL", "")
    value = re.sub(r"Warwick Farm Race \d+(?:-\d+)? \d+m; using barriers, EEM/settled weighted recent run style, and engine cross-check\.?", "", value)
    value = re.sub(r"using barriers, EEM/settled weighted recent run style, and engine cross-check\.?", "", value, flags=re.I)
    value = re.sub(r"Warwick Farm Race \d+(?:-\d+)? \d+m; using barriers, video/settled weighted recent run style, and engine cross-check\.?", "", value)
    value = re.sub(r"using barriers, video/settled weighted recent run style, and engine cross-check\.?", "", value, flags=re.I)
    replacements = {
        "Leader/On-Pace": "前領跟前",
        "On-節奏 BIAS": "前置偏差",
        "On-節奏": "前領跟前",
        "Lead": "領放",
        "On-Pace": "前領跟前",
        "Tight-turning": "急彎賽道",
        "Handy/On Pace": "跟前前置",
        "Mid-pack to Closer": "中後跟跑",
        "Midfield/WTMF": "居中跟跑",
        "Box Seat/Midfield": "守中靠欄",
        "Back/Tail": "居後包尾",
        "Midfield": "居中",
        "Closer": "後上",
        "Tail": "包尾",
        "Back": "後追",
        "Third-up": "第三仗",
        "Second-up": "第二仗",
        "First-up": "久休復出",
        "Fourth-up": "第四仗",
        "Deep Prep": "長期作戰期",
        "Unknown": "未明",
        "前領 / 跟前": "前領跟前",
        "跟前 / 前置": "跟前前置",
        "居中 / 中後": "居中稍後",
        "居後 / 包尾": "居後包尾",
        "偏慢的起場面節奏度": "起步未算快",
        "起場面節奏度": "起步反應",
        "整場賽事節奏": "場面主導權",
    }
    for src, dst in replacements.items():
        value = value.replace(src, dst)
    value = value.replace("極慢場面節奏", "偏慢場面")
    value = value.replace("慢場面節奏", "偏慢場面")
    value = value.replace("極快場面節奏", "偏快場面")
    value = value.replace("快場面節奏", "偏快場面")
    value = value.replace("臨場場面節奏", "臨場節奏")
    value = re.sub(r"\b(?:leaders|pressers|closers|mid|on_節奏|predicted|confidence)\b\s*=?\s*[\w.\-]+", "", value, flags=re.I)
    value = re.sub(r"\s*\([^)]*\)", "", value)
    value = re.sub(r"\s{2,}", " ", value).strip(" ;,:")
    return value


def _shorten_fact(text: object, limit: int) -> str:
    clean = _inline_text(text)
    if not clean:
        return ""
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


def _inline_text(value: object) -> str:
    text = str(value or "").strip()
    return " ".join(text.split()) if text else ""
