"""澳洲馬候選訊號（全部預設關，唔改正式評分）：試閘備戰兩臂（EXP-20261227-01）＋ 人造地一臂（EXP-20261224-25）。

三個獨立環境變數開關（全部預設 `"0"`）：
  - `WC_AU_TRIAL_PLACE_FRAC_CAND=1`（T1）：今輪最近一課試閘名次比例（`trial_1_frac`）場內去均，
    入 `preparation_score`（試閘備戰維度）。單一標準同 `EXP-20261224-46` `au_hypothesis_forward._field_trial_1_frac` 一致：
    `fg_trials` 日期嚴格大過 `fg_last_formal_date`（初出 = 全部），取最新一課，最近一課名次不明就留空（唔退去再舊嗰課）。
  - `WC_AU_TRIAL_RECENCY_CAND=1`（T2）：今輪試閘備戰課數（封頂 3）＋最近一課新鮮度（7–28 日 +1.0、29–60 日 +0.5、其他 0），
    場內去均，入 `preparation_score`（試閘備戰維度）。
  - `WC_AU_SYNTH_CAND=1`（S1）：今日人造地時，用 Formguide `Synth:` 生涯收縮上名率調整 `track_score`（場地維度）；
    若草地初轉人造地且 `Synth:` 0 戰，扣固定未經驗證轉換分。草地日唔加唔減（避免同近績分重覆計）。

預設全關時 `prepare_field` 只清走舊 `cand_*` 暫存 key，唔讀檔、唔改任何分數或輸出鍵。
"""
from __future__ import annotations

from datetime import date
import math
import os
import re
from pathlib import Path

from .dimensions import MATRIX_FORMULAS
from .scoring import MATRIX_WEIGHTS, clip_score

TRIAL_PLACE_FRAC_ENV = "WC_AU_TRIAL_PLACE_FRAC_CAND"
TRIAL_RECENCY_ENV = "WC_AU_TRIAL_RECENCY_CAND"
SYNTH_ENV = "WC_AU_SYNTH_CAND"

# 固定、未經調參嘅候選尺度（全部喺 leaf 尺，避免直接套 ability 尺撞 0/100 clip）。
# `preparation` = 0.5 × preparation_score + 0.5 × trial_speed_score，係數 0.1865197 → 1 leaf 分 ≈ 0.0933 綜合分。
TRIAL_PLACE_FRAC_SCALE = 20.0   # 1/8 對場均 0.50（gap −0.375）→ +7.5 leaf 分（≈ +0.70 綜合分）
TRIAL_RECENCY_SCALE = 5.0       # raw 範圍 1–4；差 2.0 → +10.0 leaf 分（≈ +0.93 綜合分）

# 人造地：先驗與收縮 K 同 EXP-20261224-25（au_factor_pack_20261224/build.py）一致；
# 尺度 40.0 同 `track_going.DISTANCE_SCALE` 一致（`track` 係數 0.09599 → +10 leaf 分 ≈ +0.96 綜合分）。
SYNTH_SHRINK_K = 20.0
SYNTH_PRIOR = 0.30
SYNTH_RECORD_SCALE = 40.0
SYNTH_UNPROVEN_SWITCH_PENALTY = -2.0

_STALE_KEYS = ("cand_trial_place_frac", "cand_trial_recency", "cand_synth_surface")
_HEAD_RE = re.compile(r"^\[(\d+)\]\s+(.+?) \((\d+)\)\s*$", re.M)
_SURFACE_REC_RE = {
    "syn": re.compile(r"\bSynth:\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)"),
    "turf": re.compile(r"\bTurf:\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)"),
}

CANDIDATE_TAG_KEYS = frozenset({
    "cand_trial_place_frac",
    "cand_trial_recency",
    "cand_synth",
})


def trial_place_frac_live() -> bool:
    return os.environ.get(TRIAL_PLACE_FRAC_ENV, "0") == "1"


def trial_recency_live() -> bool:
    return os.environ.get(TRIAL_RECENCY_ENV, "0") == "1"


def synth_live() -> bool:
    return os.environ.get(SYNTH_ENV, "0") == "1"


def any_live() -> bool:
    return trial_place_frac_live() or trial_recency_live() or synth_live()


def _valid_int_pos(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num != int(num) or num < 1:
        return None
    return int(num)


def _iso_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _current_prep_trials(data: dict | None) -> list[dict]:
    """今輪試閘：日期嚴格大過 `fg_last_formal_date`（初出 = 全部）。"""
    if not isinstance(data, dict):
        return []
    trials = data.get("fg_trials")
    if not isinstance(trials, list):
        return []
    last = str(data.get("fg_last_formal_date") or "")
    return [t for t in trials if isinstance(t, dict) and str(t.get("date") or "") > last]


def trial_1_frac_from_data(data: dict | None) -> tuple[float | None, dict | None]:
    """同 `au_hypothesis_forward._field_trial_1_frac` 同一條規則（單一標準）。

    → `(pos / starters, meta)` 或 `(None, None)`。最近一課名次不明唔退去再舊嗰課。
    """
    prep = _current_prep_trials(data)
    if not prep:
        return None, None
    latest = max(prep, key=lambda t: str(t.get("date") or ""))
    pos = _valid_int_pos(latest.get("finish_pos"))
    starters = _valid_int_pos(latest.get("starters"))
    if pos is None or starters is None or pos > starters:
        return None, None
    return pos / starters, {
        "pos": pos,
        "starters": starters,
        "date": str(latest.get("date") or ""),
        "n_prep": len(prep),
    }


def trial_prep_density_from_data(data: dict | None, meeting_date: str) -> tuple[float | None, dict | None]:
    """今輪試閘課數（封頂 3）＋最近一課新鮮度分數。

    新鮮度：`7–28 日 = +1.0`、`29–60 日 = +0.5`、`<7 日或 >60 日 = 0.0`。
    若 `days_1 <= 0`（同日或未來試閘防線），直接拒絕（返回 None）。
    """
    target = _iso_date(meeting_date)
    prep = _current_prep_trials(data)
    if target is None or not prep:
        return None, None
    latest = max(prep, key=lambda t: str(t.get("date") or ""))
    latest_day = _iso_date(latest.get("date"))
    if latest_day is None:
        return None, None
    days_1 = (target - latest_day).days
    if days_1 <= 0:
        return None, None
    n_prep = len(prep)
    recency = 1.0 if 7 <= days_1 <= 28 else (0.5 if 29 <= days_1 <= 60 else 0.0)
    raw = float(min(n_prep, 3)) + recency
    return raw, {
        "n_prep": n_prep,
        "days_1": days_1,
        "latest_date": latest_day.isoformat(),
        "recency_bonus": recency,
        "raw": raw,
    }


def parse_surface_records(section: str) -> dict[str, dict | None]:
    """由 Formguide 單駒段落解析完整 `Synth:` / `Turf:` 紀錄；缺行 = None。"""
    out: dict[str, dict | None] = {}
    text = str(section or "")
    for key, regex in _SURFACE_REC_RE.items():
        match = regex.search(text)
        if not match:
            out[key] = None
            continue
        starts, wins, seconds, thirds = (int(match.group(i)) for i in range(1, 5))
        out[key] = {
            "starts": starts,
            "wins": wins,
            "seconds": seconds,
            "thirds": thirds,
            "places": wins + seconds + thirds,
        }
    return out


def _leaf_ability_factor(dim: str, leaf: str) -> float:
    """1 leaf 分對綜合分嘅影響比例（直接讀 `dimensions.py` / `scoring.py`）。"""
    share = dict(MATRIX_FORMULAS.get(dim) or ()).get(leaf, 0.0)
    weight = MATRIX_WEIGHTS.get(dim) or 0.0
    return float(share) * float(weight)


def _infer_meeting_date(logic_data: dict, facts_path: Path | None, meeting_date: str) -> str:
    if meeting_date:
        return str(meeting_date)[:10]
    ra = logic_data.get("race_analysis") if isinstance(logic_data, dict) else {}
    mi = (ra or {}).get("meeting_intelligence") if isinstance((ra or {}).get("meeting_intelligence"), dict) else {}
    if mi.get("date"):
        return str(mi["date"])[:10]
    if (ra or {}).get("date"):
        return str(ra["date"])[:10]
    if facts_path is not None:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", Path(facts_path).parent.name)
        if m:
            return m.group(1)
    return ""


def prepare_field(logic_data: dict, facts_path: Path | None, *, meeting_date: str = "") -> None:
    """場次級預備（喺 `refresh_trial_runs` 之後、`RacingEngine` 之前叫）。

    先清走舊 `cand_*` key，防止環境變數關咗仲留低舊值。三個開關全關時直接返回，零 I/O。
    """
    horses = logic_data.get("horses") if isinstance(logic_data, dict) else None
    if not isinstance(horses, dict):
        return
    for horse in horses.values():
        if isinstance(horse, dict) and isinstance(horse.get("_data"), dict):
            for key in _STALE_KEYS:
                horse["_data"].pop(key, None)
    if not any_live() or not horses:
        return

    day = _infer_meeting_date(logic_data, facts_path, meeting_date)

    # T1：今輪最近一課試閘名次比例（場內去均，至少 2 匹有值）
    if trial_place_frac_live():
        rows = {}
        for hnum, horse in horses.items():
            if not isinstance(horse, dict):
                continue
            data = horse.get("_data")
            val, meta = trial_1_frac_from_data(data)
            if val is not None and isinstance(data, dict):
                rows[hnum] = (val, meta)
        if len(rows) >= 2:
            mean = sum(v for v, _ in rows.values()) / len(rows)
            for hnum, (val, meta) in rows.items():
                gap = val - mean
                delta_leaf = -TRIAL_PLACE_FRAC_SCALE * gap
                horses[hnum]["_data"]["cand_trial_place_frac"] = {
                    "value": round(val, 6),
                    "field_mean": round(mean, 6),
                    "field_count": len(rows),
                    "gap": round(gap, 6),
                    "delta_leaf": round(delta_leaf, 4),
                    **meta,
                }

    # T2：今輪試閘備戰課數＋新鮮度日數（場內去均，至少 2 匹有今輪試閘）
    if trial_recency_live():
        rows = {}
        for hnum, horse in horses.items():
            if not isinstance(horse, dict):
                continue
            data = horse.get("_data")
            val, meta = trial_prep_density_from_data(data, day)
            if val is not None and isinstance(data, dict):
                rows[hnum] = (val, meta)
        if len(rows) >= 2:
            mean = sum(v for v, _ in rows.values()) / len(rows)
            for hnum, (val, meta) in rows.items():
                gap = val - mean
                delta_leaf = TRIAL_RECENCY_SCALE * gap
                horses[hnum]["_data"]["cand_trial_recency"] = {
                    "field_mean": round(mean, 6),
                    "field_count": len(rows),
                    "gap": round(gap, 6),
                    "delta_leaf": round(delta_leaf, 4),
                    **meta,
                }

    # S1：由 Formguide 讀 `Synth:` / `Turf:` 完整生涯紀錄（嚴格同 refresh_trial_runs 用同一份檔）
    if synth_live() and facts_path:
        from . import data_prep as _dp
        race_number = (logic_data.get("race_analysis") or {}).get("race_number") or 0
        try:
            formguide = _dp._formguide_path_for_facts(Path(facts_path), int(race_number or 0))
        except (OSError, ValueError):
            formguide = None
        if formguide and formguide.exists():
            text = formguide.read_text(encoding="utf-8", errors="replace")
            heads = list(_HEAD_RE.finditer(text))
            parsed = {}
            for i, head in enumerate(heads):
                end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
                parsed[head.group(1)] = parse_surface_records(text[head.start():end])
            for hnum, horse in horses.items():
                if not isinstance(horse, dict):
                    continue
                recs = parsed.get(str(hnum))
                if recs is not None:
                    horse.setdefault("_data", {})["cand_synth_surface"] = recs


def preparation_adjustments(data: dict | None, base_score: float) -> tuple[float, list[dict], list[str]]:
    """計算 T1 / T2 對 `preparation_score` 嘅實際（clip 後）加減同 chip 明細。"""
    if not isinstance(data, dict) or not (trial_place_frac_live() or trial_recency_live()):
        return 0.0, [], []
    factor = _leaf_ability_factor("preparation", "preparation_score")
    current = clip_score(base_score)
    total_delta = 0.0
    chips: list[dict] = []
    notes: list[str] = []

    if trial_place_frac_live():
        info = data.get("cand_trial_place_frac")
        if isinstance(info, dict):
            raw_delta = float(info.get("delta_leaf") or 0.0)
            nxt = clip_score(current + raw_delta)
            applied = round(nxt - current, 4)
            current = nxt
            total_delta = round(total_delta + applied, 4)
            if applied:
                impact = round(applied * factor, 4)
                pos, starters = info.get("pos"), info.get("starters")
                ev = f"今輪最近試閘 {pos}/{starters}（比例 {info['value']:.2f} vs 場均 {info['field_mean']:.2f}，n={info['field_count']}）"
                chips.append({
                    "key": "cand_trial_place_frac",
                    "factor": "試閘名次比例（候選 T1）",
                    "label": f"試閘名次比例 {pos}/{starters}",
                    "delta_leaf": applied,
                    "impact": impact,
                    "tone": "good" if impact > 0 else "bad",
                    "evidence": ev,
                    "why": f"試上線・撤回監察中（EXP-20261227-01 衍生 T1）：{ev}；對試閘備戰分 {applied:+.2f}（綜合分 {impact:+.4f}）",
                })
                notes.append(f"{ev} {applied:+.2f}")

    if trial_recency_live():
        info = data.get("cand_trial_recency")
        if isinstance(info, dict):
            raw_delta = float(info.get("delta_leaf") or 0.0)
            nxt = clip_score(current + raw_delta)
            applied = round(nxt - current, 4)
            current = nxt
            total_delta = round(total_delta + applied, 4)
            if applied:
                impact = round(applied * factor, 4)
                n_prep, days_1 = info.get("n_prep"), info.get("days_1")
                ev = f"今輪試閘 {n_prep} 課、最近 {days_1} 日前（原始 {info['raw']:.1f} vs 場均 {info['field_mean']:.2f}，n={info['field_count']}）"
                chips.append({
                    "key": "cand_trial_recency",
                    "factor": "試閘備戰密度（候選 T2）",
                    "label": f"試閘備戰 {n_prep}課/{days_1}日",
                    "delta_leaf": applied,
                    "impact": impact,
                    "tone": "good" if impact > 0 else "bad",
                    "evidence": ev,
                    "why": f"試上線・撤回監察中（EXP-20261227-01 衍生 T2）：{ev}；對試閘備戰分 {applied:+.2f}（綜合分 {impact:+.4f}）",
                })
                notes.append(f"{ev} {applied:+.2f}")

    return total_delta, chips, notes


def synth_adjustment(
    data: dict | None,
    today_surface: str,
    last_run_surface: str,
    base_score: float,
) -> tuple[float, dict | None, str]:
    """計算 S1（人造地）對 `track_score` 嘅實際（clip 後）加減同 chip 明細。"""
    if not synth_live() or not isinstance(data, dict):
        return 0.0, None, ""
    stats = data.get("cand_synth_surface")
    if not isinstance(stats, dict):
        return 0.0, None, ""
    if today_surface != "synthetic":
        return 0.0, None, ""

    syn = stats.get("syn")
    switched_to_synth = last_run_surface == "turf"
    raw_delta = 0.0
    label = ""
    ev = ""
    if isinstance(syn, dict) and syn.get("starts", 0) >= 1:
        starts, places = int(syn["starts"]), int(syn["places"])
        rate = (places + SYNTH_SHRINK_K * SYNTH_PRIOR) / (starts + SYNTH_SHRINK_K)
        raw_delta = SYNTH_RECORD_SCALE * (rate - SYNTH_PRIOR)
        label = f"人造地往績 {starts}戰{places}上名"
        ev = f"人造地生涯 {starts} 戰 {places} 上名（收縮率 {rate:.1%} vs 先驗 {SYNTH_PRIOR:.0%}）"
    elif switched_to_synth and (not isinstance(syn, dict) or int(syn.get("starts", 0)) == 0):
        raw_delta = SYNTH_UNPROVEN_SWITCH_PENALTY
        label = "草地初轉人造地"
        ev = "上仗草地、今仗人造地且生涯未有證明紀錄"
    else:
        return 0.0, None, ""

    current = clip_score(base_score)
    applied = round(clip_score(current + raw_delta) - current, 4)
    if not applied:
        return 0.0, None, ""
    impact = round(applied * _leaf_ability_factor("track", "track_score"), 4)
    chip = {
        "key": "cand_synth",
        "factor": "人造地適性（候選 S1）",
        "label": label,
        "delta_leaf": applied,
        "impact": impact,
        "tone": "good" if impact > 0 else "bad",
        "evidence": ev,
        "why": f"試上線・撤回監察中（EXP-20261224-25 衍生 S1）：{ev}；對場地分 {applied:+.2f}（綜合分 {impact:+.4f}）",
    }
    return applied, chip, f"{ev} {applied:+.2f}"
