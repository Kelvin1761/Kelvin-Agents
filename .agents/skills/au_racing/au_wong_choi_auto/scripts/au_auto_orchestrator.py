#!/usr/bin/env python3
"""
AU Wong Choi Auto Orchestrator.
Deterministic full-Python AU scoring/ranking/output pipeline.
"""

from __future__ import annotations

import math

import argparse
import json
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[4]
sys.path.append(str(SCRIPT_DIR))

from au_racing_engine.engine_core import (
    RacingEngine,
    backfill_pf_metrics,
    enrich_logic_from_facts,
    horse_prize_level,
    horse_proven_class_level,
    normalise_field_barriers,
    finite_pf_number,
    performance_pf_metrics,
    trial_speed_raw,
    refresh_form_quality,
    refresh_trial_runs,
)
from au_racing_engine.io_utils import write_json_atomic as _write_json_atomic
from au_racing_engine.io_utils import write_text_atomic as _atomic_write_text
from au_racing_engine.renderer import ensure_verdict, render_meeting_csv, validate_report_text, write_race_outputs
from au_racing_engine.validation import validate_engine_scripts, validate_logic_data
from au_racing_engine.full_time_speed import prepare_field
from au_racing_engine import winning_time_speed as _wts
from au_racing_engine import sb_full_time as _s2
from au_racing_engine import model_blend as _model_blend


LPOS_LIVE = True


def _apply_lpos(logic_data: dict, logic_path: Path, scored_at: datetime) -> None:
    """Apply only a uniquely identified, pre-jump snapshot; otherwise leave bytes alone."""
    if not LPOS_LIVE:
        return
    horses = [h for h in logic_data.get("horses", {}).values()
              if isinstance(h, dict) and not h.get("scratched") and isinstance(h.get("python_auto"), dict)
              and h["python_auto"].get("ability_score") is not None]
    for horse in horses:
        auto = horse["python_auto"]
        auto.update(score_pre_lpos=auto["ability_score"], lpos_avg4=None, lpos_adj=0,
                    lpos_status="no_prerace_page", lpos_sentinel_excluded=False)
    import au_mobile_sectionals as mobile
    from au_lpos_common import (_norm, venue_key, formguide_runs, lpos_avg4,
                                candidate_scores, valid_prerace_snapshot)
    from au_racing_engine.scoring import compute_grade

    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (.+) Race 1-\d+", logic_path.parent.name)
    race = str((logic_data.get("race_analysis") or {}).get("race_number") or "")
    if not match or not race.isdigit():
        return
    day, venue = match.groups()
    race_data = logic_data.get("race_analysis") or {}
    identity = race_data.get("meeting_intelligence") or {}
    logic_day = str(identity.get("date") or race_data.get("date") or "")[:10]
    logic_venue = identity.get("venue") or race_data.get("venue") or ""
    if (logic_day != day or not venue_key(logic_venue) or venue_key(logic_venue) != venue_key(venue)
            or logic_path.name != f"Race_{race}_Logic.json"):
        for horse in horses:
            horse["python_auto"]["lpos_status"] = "identity_mismatch"
        return
    try:
        timetable = json.loads((logic_path.parent / "Race_Start_Times.json").read_text(encoding="utf-8"))
        if venue_key(timetable.get("venue", "")) != venue_key(venue) or int(race) in timetable.get("abandoned", []):
            return
        start = timetable["races"][race]
        if not isinstance(start, (str, int, float)) or isinstance(start, bool):
            return
        jump = (datetime.fromtimestamp(start, timezone.utc) if isinstance(start, (int, float))
                else datetime.fromisoformat(start.replace("Z", "+00:00")))
        if jump.tzinfo is None or jump.utcoffset() is None:
            return
        pages = [p for p in mobile.load_prerace(day, before=scored_at)
                 if p.get("day") == day and venue_key(p.get("venue", "")) == venue_key(venue)
                 and str(p.get("race")) == race and type(p.get("event_id")) is int
                 and valid_prerace_snapshot(p, event_id=None, race_day=logic_day,
                                            scored_at=scored_at, jump_at=jump)]
        guides = list(logic_path.parent.glob(f"* Race {race} Formguide.md"))
        if len(pages) != 1 or len(guides) != 1:
            return
        fg = formguide_runs(guides[0].read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return
    by_name = {}
    for runner in pages[0]["runners"]:
        if not isinstance(runner, dict):
            continue
        name = _norm(runner.get("name"))
        if name:
            by_name.setdefault(name, []).append(runner)
    names = [_norm(h.get("horse_name")) for h in horses]
    if not horses:
        return
    bases = [float(h["python_auto"]["ability_score"]) for h in horses]
    excluded = [[] for _ in horses]
    feats = [lpos_avg4(by_name[n][0].get("runs") or [], fg.get(n, {}), day, excluded=trace)
             if n and names.count(n) == 1 and len(by_name.get(n, [])) == 1
             and str(by_name[n][0].get("number")) == str(h.get("horse_number")) else None
             for n, h, trace in zip(names, horses, excluded)]
    for horse, name, base, feat, candidate, trace in zip(horses, names, bases, feats, candidate_scores(bases, feats), excluded):
        auto = horse["python_auto"]
        auto["lpos_sentinel_excluded"] = bool(trace)
        final = round(candidate, 4)
        grade = compute_grade(final)
        auto.update(score_pre_lpos=base, lpos_avg4=feat, lpos_adj=round(final - base, 4),
                    lpos_status=("identity_mismatch" if not name or names.count(name) != 1
                                 or len(by_name.get(name, [])) != 1
                                 or str(by_name[name][0].get("number")) != str(horse.get("horse_number"))
                                 else "ok" if feat is not None else "no_history"),
                    ability_score=final, final_rank_score=final, rank_score=final, grade=grade)
        transparency = auto.get("grade_transparency") or {}
        if isinstance(transparency.get("summary"), str):
            transparency["summary"] = re.sub(
                r"綜合戰力分 = [-\d.]+ 分 → Grade = \[.*?\]\*\*",
                f"Lpos 調整 {auto['lpos_adj']:+.4f}；綜合戰力分 = {final:.2f} 分 → Grade = [{grade}]**",
                transparency["summary"], count=1)


def _apply_model_blend(logic_data: dict, logic_path: Path, scored_at: datetime) -> None:
    """新模型混合（試上線）；`WC_AU_MODEL_BLEND` 冇開就唔郁任何輸出。"""
    race_no = re.fullmatch(r"Race_(\d+)_Logic", logic_path.stem)
    from au_racing_engine.scoring import compute_grade
    for key, (delta, prob) in _model_blend.plan(
            logic_data, logic_path.parent, race_no[1] if race_no else "", scored_at).items():
        auto = logic_data["horses"][key]["python_auto"]
        final = round(float(auto["ability_score"]) + delta, 4)
        grade = compute_grade(final)
        auto.update({_model_blend.DELTA_KEY: delta, _model_blend.PROB_KEY: prob},
                    ability_score=final, final_rank_score=final, rank_score=final, grade=grade)
        transparency = auto.get("grade_transparency") or {}
        if isinstance(transparency.get("summary"), str):
            transparency["summary"] = re.sub(
                r"綜合戰力分 = [-\d.]+ 分 → Grade = \[.*?\]\*\*",
                f"{_model_blend.LABEL} {delta:+.4f}；綜合戰力分 = {final:.2f} 分 → Grade = [{grade}]**",
                transparency["summary"], count=1)


def _condition_family(condition: str) -> str:
    from au_archive_calibrator import normalize_condition_bucket

    return normalize_condition_bucket(condition)


def stored_going(logic_data: dict) -> str:
    """Today's going exactly as the engine would read it (same precedence)."""
    race = logic_data.get("race_analysis") or {}
    meeting = race.get("meeting_intelligence") if isinstance(race.get("meeting_intelligence"), dict) else {}
    speed_map = race.get("speed_map") if isinstance(race.get("speed_map"), dict) else {}
    return str(
        meeting.get("going")
        or speed_map.get("going")
        or speed_map.get("track_condition")
        or race.get("going")
        or ""
    ).strip()


def apply_going_refresh(logic_data: dict, official_going: str) -> dict:
    """Overwrite every going field the engine reads with the official pre-race going.

    Data-correctness gate from the 2026-07-16 shadow review: Warwick Farm
    2026-07-15 was scored on stale Soft 5 Logic data while the meeting raced
    Good 4 (4/7 races mismatched). Going must be refreshed immediately before
    scoring; the audit trail is stored in race_analysis["going_refresh"].
    """
    official_going = str(official_going).strip()
    race = logic_data.setdefault("race_analysis", {})
    previous = stored_going(logic_data)
    race["going"] = official_going
    speed_map = race.get("speed_map")
    if isinstance(speed_map, dict):
        speed_map["going"] = official_going
        if "track_condition" in speed_map:
            speed_map["track_condition"] = official_going
    meeting = race.get("meeting_intelligence")
    if isinstance(meeting, dict):
        meeting["going"] = official_going
        meeting["track_summary"] = official_going
    from datetime import datetime, timezone
    audit = {
        "previous": previous,
        "applied": official_going,
        "changed": previous != official_going,
        "family_changed": _condition_family(previous) != _condition_family(official_going),
        # 有時間先判斷得到「呢次刷新係咪新過 Facts」（見 `_prepare_logic_data`）。
        "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    race["going_refresh"] = audit
    return audit


def _load_logic_file(logic_path: Path) -> dict:
    try:
        logic_data = json.loads(logic_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        raise ValueError(f"Failed to read/parse Logic.json: {logic_path}\n{e}")
    _validate_input_shape(logic_path, logic_data)
    race_number = logic_data["race_analysis"].get("race_number")
    _validate_race_identity(logic_path, race_number)
    return logic_data


def score_logic_data(
    logic_path: Path,
    going_override: str | None = None,
    *,
    logic_data: dict | None = None,
) -> dict:
    """Use the complete production preprocessing/scoring path without output writes.

    Source readers, profile/resources and cutoff provenance must be verified by
    the caller; this API does not turn historical files into PIT evidence.
    Caller-provided data is updated in place, matching process_logic_file.
    """
    scored_at = datetime.now(timezone.utc)
    logic_data = (
        _load_logic_file(logic_path)
        if logic_data is None
        else logic_data
    )
    race_number = logic_data["race_analysis"].get("race_number")
    facts_path = _facts_path_for_logic(logic_path, race_number)
    logic_data, audit = _prepare_logic_data(
        logic_data,
        facts_path=facts_path,
        going_override=going_override,
    )
    if audit:
        _report_going_refresh(logic_path, audit)
    if "race_analysis" not in logic_data:
        logic_data["race_analysis"] = {}
    race_context = logic_data["race_analysis"]
    # Before the field summary: 段速實速 is field-relative, so PF has to be
    # complete for the whole race or not counted at all.
    backfill_pf_metrics(logic_data, facts_path)
    # 近績質素分 is field-relative too: every runner's raw value before the summary.
    refresh_form_quality(logic_data, facts_path)
    refresh_trial_runs(logic_data, facts_path)
    # 防禦性：`enrich_logic_from_facts` 已經正規化過，但 facts 缺失時 enrich 唔跑，
    # 而檔位分桶同馬群摘要都食絕對檔位。函數係 idempotent，乾淨場次係 no-op。
    normalise_field_barriers(logic_data)
    prepare_field(logic_data, facts_path)
    race_context["field_summary"] = _build_field_summary(logic_data.get("horses", {}))
    # Today's runner names so the engine can flag 賽績線 head-to-head rematches.
    race_context["field_horse_names"] = [
        h.get("horse_name") for h in logic_data.get("horses", {}).values()
        if isinstance(h, dict) and h.get("horse_name")
    ]
    # 練馬師剩餘表現 overlay 要全場平均（`people_overlays.trainer_feature`）。
    race_context["field_trainers"] = [
        h.get("trainer") for h in logic_data.get("horses", {}).values()
        if isinstance(h, dict) and h.get("trainer")
    ]
    race_context["field_jockeys"] = [   # 騎練總獎金 overlay（EXP-20261122-03）
        h.get("jockey") for h in logic_data.get("horses", {}).values()
        if isinstance(h, dict) and h.get("jockey")
    ]
    # WinningTime 速度分 overlay（EXP-20261124-40）要全場速度；dump 工具用同一個函數（唔好再漏傳，EXP-20261123-06 教訓）。
    _meeting_date = re.match(r"(\d{4}-\d{2}-\d{2})", logic_path.parent.name)
    _race_digits = re.search(r"\d+", str(race_number or ""))
    race_context["field_speeds"] = _wts.prepare_field(
        logic_data, logic_path.parent, int(_race_digits.group(0)) if _race_digits else 0,
        _meeting_date.group(1) if (_meeting_date and _race_digits) else "")   # 冇日期／場號 = 冇速度分（中性）
    # S2（EXP-20261127-02）：全場 Sportsbet 全程速度 z；dump 工具用同一個函數
    _s2.prepare_field(logic_data, logic_path.parent, int(_race_digits.group(0)) if _race_digits else 0,
                      _meeting_date.group(1) if (_meeting_date and _race_digits) else "",
                      race_context.get("distance"), race_context.get("going"))
    for horse_num, horse in logic_data.get("horses", {}).items():
        # Inject the saddlecloth number (it is the dict key, not a field) so the
        # engine can match the horse to its speed-map pace role / settling pattern.
        horse.setdefault("horse_number", horse_num)
        facts_section = ""
        data = horse.get("_data", {}) if isinstance(horse.get("_data"), dict) else {}
        if isinstance(data, dict):
            facts_section = data.get("facts_section", "")
        engine = RacingEngine(horse, race_context, facts_section=facts_section, facts_path=facts_path)
        horse["python_auto"] = engine.analyze_horse()
    _apply_lpos(logic_data, logic_path, scored_at)
    _apply_model_blend(logic_data, logic_path, scored_at)
    # SIP-030: legacy post-hoc place rerank layer removed; engine ability_score is computed upstream.
    ensure_verdict(logic_data)
    errors = validate_logic_data(logic_data)
    if errors:
        raise ValueError(f"Logic validation failed for {logic_path}:\n" + "\n".join(errors))
    return logic_data


def process_logic_file(
    logic_path: Path,
    going_override: str | None = None,
    *,
    logic_data: dict | None = None,
) -> dict:
    logic_data = score_logic_data(
        logic_path,
        going_override,
        logic_data=logic_data,
    )
    # Write JSON first to avoid inconsistent state (json write before md/csv)
    from au_refresh_guard import check_refresh_write
    check_refresh_write(logic_path)
    _write_json_atomic(logic_path, logic_data)
    md_path, csv_path = write_race_outputs(logic_path, logic_data)
    report_errors = validate_report_text(md_path.read_text(encoding="utf-8"))
    if report_errors:
        raise ValueError(f"Report validation failed for {md_path}:\n" + "\n".join(report_errors))
    print(f"✅ Auto analysis written: {md_path.name}")
    print(f"✅ Auto scoring written: {csv_path.name}")
    return logic_data


def process_meeting_dir(meeting_dir: Path, going_override: str | None = None) -> list[dict]:
    logic_files = sorted(meeting_dir.glob("Race_*_Logic.json"), key=_logic_sort_key)
    if not logic_files:
        raise FileNotFoundError(f"No Race_*_Logic.json files found in {meeting_dir}")
    # Preflight the whole meeting before any JSON/Markdown/CSV mutation. A
    # corrupt late-race file must not leave earlier races refreshed and the
    # meeting summary stale.
    preloaded = [
        (logic_path, _load_logic_file(logic_path))
        for logic_path in logic_files
    ]
    results = [
        process_logic_file(
            logic_path,
            going_override=going_override,
            logic_data=logic_data,
        )
        for logic_path, logic_data in preloaded
    ]
    meeting_csv = render_meeting_csv(results)
    if meeting_csv:
        _atomic_write_text(meeting_dir / "Meeting_Auto_Scoring.csv", meeting_csv)
        print("✅ Meeting_Auto_Scoring.csv updated")
    refreshed = [r.get("race_analysis", {}).get("going_refresh") for r in results]
    refreshed = [audit for audit in refreshed if audit]
    if refreshed:
        family_changes = sum(1 for audit in refreshed if audit["family_changed"])
        text_changes = sum(1 for audit in refreshed if audit["changed"])
        print(
            f"✅ Going refresh applied to {len(refreshed)} races "
            f"({text_changes} changed, {family_changes} family changes)"
        )
    return results


def _prepare_logic_data(
    logic_data: dict,
    *,
    facts_path: Path | None,
    going_override: str | None,
) -> tuple[dict, dict | None]:
    prior = dict((logic_data.get("race_analysis") or {}).get("going_refresh") or {})
    if facts_path and facts_path.exists():
        logic_data = enrich_logic_from_facts(logic_data, facts_path)
    if not going_override:
        going_override = _still_valid_going_refresh(prior, facts_path)
    audit = apply_going_refresh(logic_data, going_override) if going_override else None
    _normalise_synthetic_going(logic_data)
    return logic_data, audit


def _still_valid_going_refresh(prior: dict, facts_path: Path | None) -> str | None:
    """上一次官方場地刷新，如果新過 Facts，就要再套用。

    2026-10-10 審計：冇 `--going` 重評分嗰陣，`enrich_logic_from_facts` 會用
    Facts（抽取嗰陣）嘅舊場地覆蓋 Logic 入面已經刷新咗嘅官方場地
    （例：Bunbury 09-28 R8 Good 4 → 又變返 Soft 5）。Facts 比刷新新（即係
    重新抽取過）就信 Facts；冇時間戳嘅舊記錄維持舊行為。
    """
    applied = str(prior.get("applied") or "").strip()
    applied_at = str(prior.get("applied_at") or "").strip()
    if not applied or not applied_at or not facts_path or not facts_path.exists():
        return None
    from datetime import datetime, timezone
    try:
        refreshed = datetime.fromisoformat(applied_at)
    except ValueError:
        return None
    if refreshed.tzinfo is None:
        refreshed = refreshed.replace(tzinfo=timezone.utc)
    facts_written = datetime.fromtimestamp(facts_path.stat().st_mtime, tz=timezone.utc)
    return applied if refreshed >= facts_written else None


def _normalise_synthetic_going(logic_data: dict) -> None:
    """Logic／報告層同引擎 `_today_going()` 一致：合成跑道唔顯示草地掛牌。"""
    from au_racing_engine.engine_core import normalise_synthetic_going

    race = logic_data.get("race_analysis")
    if not isinstance(race, dict):
        return
    intel = race.get("meeting_intelligence") if isinstance(race.get("meeting_intelligence"), dict) else {}
    venue = intel.get("venue") or (race.get("track_profile") or {}).get("venue") or ""
    for holder in (race, intel):
        if "going" in holder:
            holder["going"] = normalise_synthetic_going(venue, holder.get("going"))


def _report_going_refresh(logic_path: Path, audit: dict) -> None:
    if audit["family_changed"]:
        print(
            f"⚠️  GOING REFRESH {logic_path.name}: stored '{audit['previous']}' → official "
            f"'{audit['applied']}' (family change — wet/soft handling recomputed)",
            file=sys.stderr,
        )
    elif audit["changed"]:
        print(
            f"ℹ️  Going refresh {logic_path.name}: '{audit['previous']}' → '{audit['applied']}'",
            file=sys.stderr,
        )


def _validate_race_identity(logic_path: Path, race_number: object) -> None:
    filename_match = re.fullmatch(r"Race_(\d+)_Logic", logic_path.stem)
    if not filename_match:
        raise ValueError(f"Invalid Logic filename: {logic_path.name}")
    metadata_match = re.search(r"\d+", str(race_number or ""))
    if not metadata_match:
        raise ValueError(f"Missing race_analysis.race_number in {logic_path.name}")
    if int(filename_match.group(1)) != int(metadata_match.group(0)):
        raise ValueError(
            f"Race identity mismatch: {logic_path.name} contains Race "
            f"{filename_match.group(1)} but metadata says Race {race_number}"
        )


def _validate_input_shape(logic_path: Path, logic_data: object) -> None:
    if not isinstance(logic_data, dict):
        raise ValueError(f"Logic root must be an object: {logic_path}")
    if not isinstance(logic_data.get("race_analysis"), dict):
        raise ValueError(f"race_analysis must be an object: {logic_path}")
    if not isinstance(logic_data.get("horses"), dict) or not logic_data["horses"]:
        raise ValueError(f"horses must be a non-empty object: {logic_path}")


def _facts_path_for_logic(logic_path: Path, race_number):
    if race_number in (None, ""):
        return None
    # Sanitise race_number to prevent glob injection
    safe_race_num = re.sub(r"[^0-9]", "", str(race_number))
    if not safe_race_num:
        return None
    # Archive meetings name Facts files "MM-DD Race N Facts.md" (spaces), live
    # tooling uses "Race_N_Facts.md" (underscores) — accept both.
    for pattern in (f"*Race_{safe_race_num}_Facts.md", f"*Race {safe_race_num} Facts.md"):
        # A malformed archive can contain a directory whose name ends in
        # ``Facts.md`` (for example a run-log directory).  ``exists()`` is not
        # enough: passing that directory to the enricher raises
        # IsADirectoryError and aborts the whole meeting.
        matches = sorted(
            path for path in logic_path.parent.glob(pattern) if path.is_file()
        )
        if matches:
            return matches[0]
    return None


def _logic_sort_key(path: Path):
    stem = path.stem
    try:
        return int(stem.split("_")[1])
    except (IndexError, ValueError):
        return 999


def _build_field_summary(horses):
    weights = []
    ratings = []
    performance_quality = []
    form_quality = []
    trial_speed = []   # EXP-20261016-77：試閘速度分場內標準化
    proven_class_levels = []
    # 班次代理（2026-07-31）：逐匹馬近仗獎金水平嘅場內中位數，供 `_form_score`
    # 做場內相對班次調整。同下面 pf_fields 嘅場內 mean/stdev 同一個 pattern。
    prize_levels = []
    # 速度分（speed.py）嘅場均／場內標準差。z 一定要同分子同一個量，所以 own 同 race 各出一套。
    pf_fields = {"l600_delta": [], "own_l600_delta": []}
    for horse in horses.values():
        try:
            weight = float(horse.get("weight"))
        except (TypeError, ValueError):
            weight = None
        if weight is not None:
            weights.append(weight)
        try:
            rating = float(horse.get("rating"))
        except (TypeError, ValueError):
            rating = None
        if rating is not None:
            ratings.append(rating)
        horse_data = horse.get("_data")
        if not isinstance(horse_data, dict):
            horse_data = {}
            horse["_data"] = horse_data
        facts_section = horse_data.get("facts_section")
        level = horse_prize_level(facts_section)
        if level is not None:
            prize_levels.append(level)
        proven_class = horse_proven_class_level(facts_section)
        if isinstance(horse_data, dict):
            # One parse before scoring; every per-horse engine then consumes
            # the same raw value and the same whole-field mean/stdev.
            horse_data["proven_class_raw"] = proven_class
        if proven_class is not None:
            proven_class_levels.append(proven_class)
        try:
            quality = float(
                (horse.get("_data") or {}).get("performance_quality_raw")
            )
        except (TypeError, ValueError):
            quality = None
        if quality is not None:
            performance_quality.append(quality)
        try:
            form_q = float((horse.get("_data") or {}).get("form_quality_raw"))
        except (TypeError, ValueError):
            form_q = None
        if form_q is not None and math.isfinite(form_q):
            form_quality.append(form_q)
        ts_raw = trial_speed_raw(horse)
        if ts_raw is not None:
            trial_speed.append(ts_raw)
        pf_agg = performance_pf_metrics(horse).get("pf_aggregates") or {}
        for key, values in pf_fields.items():
            value = pf_agg.get(f"{key}_avg")
            if value is None:
                continue
            values.append(finite_pf_number(value, f"{key}_avg"))
    if not horses:
        return {}
    ratings_sorted = sorted(ratings, reverse=True)
    summary = {
        "count": len(horses),
        # 大場次檔位分（draw.py）：同場全部馬嘅檔位，任何一匹冇就唔計。
        "barriers": [horse.get("barrier") for horse in horses.values()],
        "min_weight": min(weights) if weights else 0.0,
        "max_weight": max(weights) if weights else 0.0,
        "avg_weight": (sum(weights) / len(weights)) if weights else 0.0,
        # Spread of the handicapper's own ability ranking. Used only where the
        # official rating is absent (`_rating_score` proxy) — see that method.
        "weighted_count": len(weights),
        "weight_stdev": (
            (
                sum(
                    (value - (sum(weights) / len(weights))) ** 2
                    for value in weights
                )
                / len(weights)
            )
            ** 0.5
            if len(weights) >= 2
            else 0.0
        ),
        "rated_count": len(ratings),
        "min_rating": min(ratings) if ratings else 0.0,
        "max_rating": max(ratings) if ratings else 0.0,
        "avg_rating": (sum(ratings) / len(ratings)) if ratings else 0.0,
        "rating_stdev": (
            (sum((value - (sum(ratings) / len(ratings))) ** 2 for value in ratings) / len(ratings)) ** 0.5
            if ratings
            else 0.0
        ),
        "top3_rating_cutoff": ratings_sorted[2] if len(ratings_sorted) >= 3 else (ratings_sorted[-1] if ratings_sorted else 0.0),
    }
    for key, values in pf_fields.items():
        mean = (sum(values) / len(values)) if values else 0.0
        stdev = (
            (sum((value - mean) ** 2 for value in values) / len(values)) ** 0.5
            if len(values) >= 2
            else 0.0
        )
        finite_pf_number(mean, f"{key}_field_mean")
        finite_pf_number(stdev, f"{key}_field_stdev")
        summary[f"{key}_field_count"] = len(values)
        summary[f"{key}_field_mean"] = mean
        summary[f"{key}_field_stdev"] = stdev
    quality_mean = (
        sum(performance_quality) / len(performance_quality)
        if performance_quality
        else 0.0
    )
    summary["performance_quality_field_count"] = len(performance_quality)
    summary["performance_quality_field_mean"] = quality_mean
    summary["performance_quality_field_stdev"] = (
        (
            sum((value - quality_mean) ** 2 for value in performance_quality)
            / len(performance_quality)
        )
        ** 0.5
        if len(performance_quality) >= 2
        else 0.0
    )
    # 近績質素分（EXP-20261016-06）：同表現質素分一樣用全場 population stdev。
    form_quality_mean = sum(form_quality) / len(form_quality) if form_quality else None
    summary["trial_speed_field_count"] = len(trial_speed)
    if trial_speed:
        ts_mean = sum(trial_speed) / len(trial_speed)
        summary["trial_speed_field_mean"] = ts_mean
        summary["trial_speed_field_stdev"] = (sum((v - ts_mean) ** 2 for v in trial_speed) / len(trial_speed)) ** 0.5
    summary["form_quality_field_count"] = len(form_quality)
    summary["form_quality_field_mean"] = form_quality_mean
    summary["form_quality_field_stdev"] = (
        (sum((v - form_quality_mean) ** 2 for v in form_quality) / len(form_quality)) ** 0.5
        if len(form_quality) >= 2 else 0.0
    )
    proven_class_mean = (
        sum(proven_class_levels) / len(proven_class_levels)
        if proven_class_levels
        else 0.0
    )
    summary["proven_class_field_count"] = len(proven_class_levels)
    summary["proven_class_field_mean"] = proven_class_mean
    summary["proven_class_field_stdev"] = (
        (
            sum((value - proven_class_mean) ** 2 for value in proven_class_levels)
            / len(proven_class_levels)
        )
        ** 0.5
        if len(proven_class_levels) >= 3
        else 0.0
    )
    # 用中位數而唔係平均：獎金 log10 分佈有長尾（一匹跑過 Group 1 嘅馬會拉高平均，
    # 令全場其他馬齊齊被扣分）。少於 4 匹有數據就唔提供 —— 樣本太細嘅「場內中位」
    # 冇意義，`_form_score` 會自動跳過班次調整。
    if len(prize_levels) >= 4:
        summary["prize_level_field_count"] = len(prize_levels)
        summary["prize_level_field_median"] = statistics.median(prize_levels)
    return summary


def _horse_number_sort_key(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 999


def main():
    parser = argparse.ArgumentParser(description="AU Wong Choi Auto Orchestrator")
    parser.add_argument("target", help="Meeting directory or Race_X_Logic.json")
    parser.add_argument(
        "--going",
        default=None,
        help=(
            "Official current track condition (e.g. 'Good 4'). Applied to every going "
            "field the engine reads immediately before scoring, with an audit trail in "
            "race_analysis.going_refresh. Always pass this for live meetings — stored "
            "Logic going can be stale (Warwick Farm 2026-07-15 raced Good 4 but was "
            "scored on Soft 5 Logic data)."
        ),
    )
    parser.add_argument("--refresh-time-data", action="store_true", help="Refresh captured official runner-time sources before live scoring")
    args = parser.parse_args()

    script_errors = validate_engine_scripts(SCRIPT_DIR / "au_racing_engine")
    if script_errors:
        raise ValueError("Engine validation failed:\n" + "\n".join(script_errors))

    target = Path(args.target).resolve()
    if args.refresh_time_data:
        from au_time_sources import refresh
        try:
            print("⏱️ AU full-time evidence:", refresh())
        except (OSError, ValueError) as exc:
            print(f"⚠️ AU full-time refresh unavailable; scoring uses captured cache if valid: {exc}")
    if target.is_file():
        process_logic_file(target, going_override=args.going)
    elif target.is_dir():
        process_meeting_dir(target, going_override=args.going)
    else:
        raise FileNotFoundError(target)


if __name__ == "__main__":
    main()
