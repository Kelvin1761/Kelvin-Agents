#!/usr/bin/env python3
"""
hkjc_auto_orchestrator.py — HKJC Wong Choi Auto Orchestrator (V1)
=================================================================
Main entry point for the Python-only deterministic scoring pipeline.
"""

import os
import sys
import json
import logging
import argparse
import re
import tempfile
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from datetime import date, datetime
from pathlib import Path

# Add project root and engine to path
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[4]
sys.path.append(str(PROJECT_ROOT))
sys.path.append(str(SCRIPT_DIR))
sys.path.append(str(PROJECT_ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_reflector" / "scripts"))
sys.path.append(str(PROJECT_ROOT / ".agents" / "scripts"))

from hkjc_racing_engine.engine_core import RacingEngine, scoring_run_contract
from hkjc_racing_engine._shadows import SHADOW_PROFILES
from hkjc_racing_engine import summary as race_summary
from hkjc_racing_engine import scoring as engine_scoring
from hkjc_racing_engine.renderer import (
    ensure_verdict,
    prepare_race_outputs,
    render_meeting_csv,
    write_prepared_race_outputs,
)
from hkjc_racing_engine.scoring import (
    CENTRED_MATRIX_WEIGHTS,
    score_band,
    DEBUT_MATRIX_WEIGHTS,
    MATRIX_DISPLAY_CENTRES,
    MATRIX_WEIGHTS,
    RACE_SHAPE_ROBUST_DEVIATION_CAP,
    active_race_shape_robustness_profile,
    compute_grade,
    from_display_scale,
    to_dimension_display,
    to_display_scale,
)
from hkjc_racing_engine import overlays as overlay_registry
from hkjc_racing_engine import past_runs
from hkjc_racing_engine import guest_jockey
from hkjc_racing_engine import market_history
from hkjc_racing_engine import draw_style
from hkjc_racing_engine import model_blend
from hkjc_racing_engine import incident_history, distance_move
from hkjc_racing_engine import surface_move
from hkjc_racing_engine import venue_distance, horse_age, performance_figure, debut_trainer, straight_figure, barrier_trial
from hkjc_racing_engine import thin_evidence, excuse_streak, foreign_shadow
from hkjc_racing_engine.venue_names import canonical_venue
from hkjc_racing_engine.validation import validate_engine_scripts, validate_logic_data
from wongchoi_paths import is_materialized_file
from hkjc_formline_dedupe import before_cutoff, dedupe_opponents, strength_rating

# Optional: horse-profile scraper for multi-season (近三季) readout enrichment.
# Profile history supplies both runner descriptions and scoring inputs.
_PROFILE_SCRAPER = None


@lru_cache(maxsize=1)
def _scoring_engine_id():
    from engine_fingerprint import local
    return local()


def _get_profile_scraper():
    """Lazy-load display enrichment so scoring-only runs have no cache side effect."""
    global _PROFILE_SCRAPER
    if os.environ.get("WC_DISABLE_HKJC_PROFILE_ENRICH") == "1":
        return None
    if _PROFILE_SCRAPER is False:
        return None
    if _PROFILE_SCRAPER is None:
        try:
            from scrape_hkjc_horse_profile import scrape_horse_profile
            _PROFILE_SCRAPER = scrape_horse_profile
        except Exception:
            _PROFILE_SCRAPER = False
            return None
    return _PROFILE_SCRAPER

# class_grade → readable label (graded races vs 班次)
_PROFILE_CLASS_LABEL = {
    "G1": "一級賽", "G2": "二級賽", "G3": "三級賽",
    "1": "第一班", "2": "第二班", "3": "第三班", "4": "第四班", "5": "第五班",
}
_PROFILE_CLASS_ORDER = {
    "一級賽": 1, "二級賽": 2, "三級賽": 3, "上市賽": 4,
    "第一班": 10, "第二班": 11, "第三班": 12, "第四班": 13, "第五班": 14,
}


def _race_file_sort_key(path):
    match = re.search(r"Race_(\d+)_Logic\.json$", path.name, re.I)
    return (int(match.group(1)) if match else 10**9, path.name)


def _atomic_write_json(path, data):
    path = Path(path)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            tmp_path = Path(handle.name)
        os.replace(tmp_path, path)
    finally:
        if tmp_path and tmp_path.exists():
            tmp_path.unlink()


def _profile_entry_date(value):
    return foreign_shadow._parse_race_date(value)


def _confirmed_prior_profile_row(row, as_of_date):
    if not isinstance(row, dict) or as_of_date is None:
        return False
    dates = [_profile_entry_date(row[k]) for k in ("date", "race_date_full") if row.get(k)]
    return bool(dates) and all(day is not None and day < as_of_date and day == dates[0] for day in dates)


def _meeting_date_for_logic(logic_path, race_context):
    for value in (race_context.get("race_date"), race_context.get("racedate"), race_context.get("date")):
        if value:
            parsed = _profile_entry_date(value)
            if parsed is None:
                raise ValueError(f"invalid meeting date: {value}")
            return parsed
    match = re.search(r"(20\d{2}-\d{2}-\d{2})", str(Path(logic_path).parent))
    if match:
        parsed = _profile_entry_date(match.group(1))
        if parsed is not None:
            return parsed
    raise ValueError(f"missing meeting date: {logic_path}")


_FOLDER_VENUES = {"ShaTin": "沙田", "HappyValley": "跑馬地"}


def _meeting_venue_for_logic(logic_path):
    """Venue from the meeting folder name (`YYYY-MM-DD_ShaTin` / `_HappyValley`).

    The 2026-04-12 → 05-09 archive Logic files carry no `race_analysis.venue`
    (or 'Unknown'); DrawScorer then treats every such race as 跑馬地 and the
    Sha Tin recipes never apply. Live Logic always has the venue
    (EXP-20261018-01, §7).
    """
    match = re.search(r"\d{4}-\d{2}-\d{2}_(ShaTin|HappyValley)", str(Path(logic_path).parent))
    return _FOLDER_VENUES[match.group(1)] if match else None


def _profile_season_key(date_str):
    """HK racing season (Sep–Aug) start year from a dd/mm/yy date."""
    parsed = _profile_entry_date(date_str)
    if parsed is None:
        return None
    return parsed.year if parsed.month >= 9 else parsed.year - 1


def _attach_upcoming_entries(horses, meeting_date):
    """報名表（EXP-20261117-04）：今仗開跑前已報咗 1–7 日內另一場 → `_data.next_entry`（顯示＋forward，唔入分）。
    只有排程 live 賽前 run（WC_HKJC_LIVE_CARD=1）先會抓網頁；回放／測試只讀已存嘅賽前快照。"""
    if meeting_date is None:
        return
    try:
        import os
        import wongchoi_paths
        from hkjc_racing_engine import upcoming_entries
        root = Path(wongchoi_paths.HK_RACING)
        if os.environ.get("WC_HKJC_LIVE_CARD") == "1" and os.environ.get("WC_HKJC_SHADOW") != "1":
            upcoming_entries.fetch_and_store(root)
        soon = upcoming_entries.entered_soon(root, meeting_date.isoformat())
    except Exception:
        return
    for h_obj in horses.values():
        if not isinstance(h_obj, dict):
            continue
        hid = str(h_obj.get("hkjc_horse_id") or "").upper()
        if hid in soon:
            h_obj.setdefault("_data", {})["next_entry"] = soon[hid]


def _card_profile_history(race_file, horses, meeting_date):
    if os.environ.get("WC_HKJC_SHADOW") == "1":
        # Validate the entire race outside the optional per-horse catch. A
        # broken observation must invalidate this comparison, never the card.
        from hkjc_frozen_enrichment import replay_auto
        reader = replay_auto(os.environ["WC_HKJC_STATS_ROOT"], race_file, horses, meeting_date)
        return _enrich_profile_history(horses, as_of_date=meeting_date, reader=reader)

    root = os.environ.get("WC_HKJC_FREEZE_STATS_TO")
    if not root:
        return _enrich_profile_history(horses, as_of_date=meeting_date)
    observed = {}
    _enrich_profile_history(horses, as_of_date=meeting_date, observed=observed)
    try:
        from hkjc_frozen_enrichment import capture_auto
        capture_auto(root, race_file, horses, meeting_date, observed)
    except Exception as exc:
        logging.warning("未能保留 %s 評分用往績供退出對照 (%s)", Path(race_file).name, type(exc).__name__)


def _drop_stale_history(h_obj):
    """馬匹頁讀到就由頭重建往績欄：舊檔留低嘅唔准再用（可能包今仗之後嘅賽事）。讀唔到就沿用舊檔。"""
    data = h_obj.get("_data")
    if isinstance(data, dict):
        for key in ("hk_history", "prev_distance", "profile_runs", "class_perf_3s",
                    "rating_high_3s", "rating_low_3s", "rating_season_start"):
            data.pop(key, None)


def _filter_fallback_history(h_obj, as_of_date):
    """舊檔沿用嘅 `hk_history` 都要嚴格早過今仗：剔走同日／未來列，再由剩低嗰份重建 `prev_distance`。

    日期無法確認嘅列唔可以當作賽前往績。
    馬匹頁讀到往績會再由頭重建（`_drop_stale_history`），所以喺讀之前做唔影響嗰條路。"""
    data = h_obj.get("_data") if isinstance(h_obj, dict) else None
    if not isinstance(data, dict):
        return
    # 舊統計冇逐仗來源，無法證明只包含賽前紀錄；有有效馬匹頁時會重新計算。
    for key in ("class_perf_3s", "rating_high_3s", "rating_low_3s", "rating_season_start"):
        data.pop(key, None)
    if isinstance(data.get("profile_runs"), list):
        data["profile_runs"] = [row for row in data["profile_runs"]
                                if _confirmed_prior_profile_row(row, as_of_date)]
    if as_of_date is None or not isinstance(data.get("hk_history"), list):
        data.pop("prev_distance", None)
        return
    kept = [row for row in data["hk_history"] if isinstance(row, dict)
            and (day := _profile_entry_date(row.get("date"))) is not None
            and day < as_of_date]
    dropped = len(data["hk_history"]) - len(kept)
    data["hk_history"] = kept
    confirmed = next((row for row in kept if isinstance(row, dict)
                      and (day := _profile_entry_date(row.get("date"))) is not None
                      and day < as_of_date), None)
    if confirmed and confirmed.get("distance"):
        data["prev_distance"] = confirmed["distance"]
    else:
        data.pop("prev_distance", None)
    if dropped:
        logging.warning("%s 舊檔往績有 %d 條唔早過 %s，已剔走並重建上仗路程",
                        h_obj.get("horse_name") or h_obj.get("hkjc_horse_id") or "?", dropped, as_of_date)


def _enrich_profile_history(horses, *, as_of_date=None, reader=None, observed=None):
    """Inject point-in-time multi-season profile fields, some used for scoring.

    Same-day and future entries are excluded before any summary is built.  This
    matters when an archive is rescored after results have appeared on HKJC.
    """
    from hkjc_racing_engine.rating_manage import _date as rating_date, valid_profile_id
    for h_obj in horses.values():
        if isinstance(h_obj, dict) and isinstance(h_obj.get("_data"), dict):
            h_obj["_data"].pop("rating_history", None)
            # 馬匹頁讀唔到／空／停用都會沿用舊檔往績 —— 一樣要截日期（審計 #4）。
            _filter_fallback_history(h_obj, as_of_date)
    scrape_horse_profile = reader if reader is not None else _get_profile_scraper()
    for h_obj in horses.values():
        if not isinstance(h_obj, dict):
            continue
        data = h_obj.get("_data")
        tw = h_obj.get("trackwork")
        tw_id = tw.get("horseid") if isinstance(tw, dict) else None
        card_id = h_obj.get("hkjc_horse_id")
        brand = _horse_brand(h_obj)
        code = str(h_obj.get("horse_code") or "").strip().upper()
        card_match = re.fullmatch(r"HK_\d{4}_([A-Z]\d{3})", str(card_id or "").strip().upper())
        stale_card = bool(code and card_match and code != card_match.group(1))
        if stale_card:
            card_id = None
            brand = code
        track_match = re.fullmatch(r"HK_\d{4}_([A-Z]\d{3})", str(tw_id or "").strip().upper())
        conflict = stale_card or bool(tw_id and ((card_id and str(tw_id).upper() != str(card_id).upper())
                                  or (brand and track_match and brand != track_match.group(1))))
        if conflict:
            if isinstance(data, dict):
                for key in ("prev_jockey", "jockey_prior_rides", "jockey_prior_rides_for", "jockey_change_note"):
                    data.pop(key, None)
            _drop_stale_history(h_obj)
            if isinstance(data, dict):
                data.pop("age", None)
            if not card_id and not (stale_card and track_match and brand == track_match.group(1)):
                continue
        if isinstance(data, dict) and (conflict or scrape_horse_profile is not None):
            for key in ("prev_jockey", "jockey_prior_rides", "jockey_prior_rides_for", "jockey_change_note"):
                data.pop(key, None)
        if tw_id and card_id and str(tw_id).upper() != str(card_id).upper():
            # 排位 ID 係呢匹出賽馬自己嘅身份；晨操配錯馬時用晨操 ID 會將另一匹馬嘅往績寫入（審計 #4）。
            logging.warning("晨操 ID %s 與排位 ID %s 不一致，改用排位 ID", tw_id, card_id)
        hid = card_id or tw_id
        if not hid or scrape_horse_profile is None:
            continue
        try:
            prof = scrape_horse_profile(hid) or {}
            ents = prof.get("entries") or []
        except Exception:
            if observed is not None:
                observed[str(hid)] = None
            continue
        if observed is not None:
            observed[str(hid)] = prof
        ents = [entry for entry in ents if _confirmed_prior_profile_row(entry, as_of_date)]
        # This snapshot is display-only; identity and chronology must be unambiguous.
        card = str(card_id or "").strip().upper()
        track = str(tw_id or "").strip().upper()
        profile_id = str(prof.get("horse_id") or "").strip().upper()
        if (as_of_date is not None and valid_profile_id(card)
                and card == track == profile_id):
            rating_rows = []
            for entry in ents:
                if not isinstance(entry, dict):
                    continue
                day = rating_date(entry.get("race_date_full") or entry.get("date"))
                if day is not None and day < as_of_date and past_runs.is_actual_start(entry):
                    rating_rows.append((day, entry))
            days = [day for day, _ in rating_rows]
            if len(days) == len(set(days)):
                rating_rows.sort(key=lambda item: item[0], reverse=True)
                h_obj.setdefault("_data", {})["rating_history"] = {
                    "horse_id": card,
                    "entries": [{"date": day.isoformat(), "rating": entry.get("rating"),
                                 "lbw": entry.get("margin_raw")}
                                for day, entry in rating_rows[:8]],
                }
        if not ents:
            continue
        # WV/WX 前綴及 W、退出為退出；其他未完成賽事仍屬實際出賽。
        ents = [e for e in ents if ("placing_raw" not in e and "placing" not in e)
                or past_runs.is_actual_start(e)]
        if not ents:
            continue
        _drop_stale_history(h_obj)
        data = h_obj.setdefault("_data", {})
        if prof.get("age"):
            data["age"] = prof["age"]
        # 香港往績（新 → 舊；EXP-20261117-06）：轉場組件、初落班／升班、騎師揀馬標籤共用；海外賽唔計
        from hkjc_racing_engine.surface_move import surface_of
        hist = []
        for e in ents:
            sf = surface_of(e.get("venue_track"))
            d = _profile_entry_date(e.get("date"))
            if sf is None or d is None:
                continue
            hist.append({"date": d.isoformat(), "surface": sf, "distance": e.get("distance"),
                         "class": e.get("class_grade"), "placing": e.get("placing"),
                         "jockey": str(e.get("jockey") or "").strip(), "weight": e.get("weight_carried")})
        data["hk_history"] = hist[:40]
        # 純顯示（Kelvin 2026-11-18）：dashboard 近績格逐仗表＋重播連結。唔入任何評分。
        data["profile_runs"] = [
            {k: e.get(k) for k in ("race_date_full", "race_no", "racecourse", "date", "placing_raw",
                                   "venue_track", "distance", "going", "class_grade", "barrier", "rating",
                                   "trainer", "jockey", "margin_raw", "_win_odds", "weight_carried",
                                   "running_positions_raw", "finish_time_raw", "declared_weight", "gear")}
            for e in ents[:6]
        ]
        # 大幅增程組件（EXP-20261117-03）：最近一場香港賽事路程（同回放用嘅馬匹頁往績一樣，海外紀錄唔計）
        hk_prev = next((e for e in ents if str(e.get("venue_track") or "").startswith(("沙田", "跑馬地"))), None)
        if hk_prev is not None and hk_prev.get("distance"):
            data["prev_distance"] = hk_prev.get("distance")
        seasons = sorted({s for s in (_profile_season_key(e.get("date")) for e in ents) if s},
                         reverse=True)[:3]
        recent = [e for e in ents if _profile_season_key(e.get("date")) in seasons] if seasons else ents
        buckets, ratings = {}, []
        for e in recent:
            lbl = _PROFILE_CLASS_LABEL.get(str(e.get("class_grade") or "").strip(),
                                           str(e.get("class_grade") or "").strip())
            pl = e.get("placing")
            if lbl and isinstance(pl, int) and pl > 0:
                buckets.setdefault(lbl, []).append(pl)
            rt = e.get("rating")
            if isinstance(rt, int) and rt > 0:
                ratings.append(rt)
        if buckets:
            parts = [f"{lbl} 平均{sum(v) / len(v):.1f}名（{len(v)}場）"
                     for lbl, v in sorted(buckets.items(), key=lambda kv: _PROFILE_CLASS_ORDER.get(kv[0], 99))]
            data["class_perf_3s"] = " ｜ ".join(parts)
        if ratings:
            data["rating_high_3s"] = max(ratings)
            data["rating_low_3s"] = min(ratings)
        if seasons:
            cur = [e["rating"] for e in ents
                   if _profile_season_key(e.get("date")) == seasons[0]
                   and isinstance(e.get("rating"), int) and e["rating"] > 0]
            if cur:
                data["rating_season_start"] = cur[-1]  # earliest race of current season
        # Jockey change vs LAST start (authoritative: entries[0] = most recent actual start).
        # Only flag a real change, and if the new rider has ridden THIS horse before,
        # report the horse's running style under that rider.
        from hkjc_racing_engine.jockey_history import clean_jockey_name
        declared = clean_jockey_name(h_obj.get("jockey"))
        last_j = clean_jockey_name(ents[0].get("jockey"))
        if last_j:
            data["prev_jockey"] = last_j   # 換騎 chip 用（前→今），唔使再搵馬匹頁
        if declared and last_j and declared != last_j:
            prior = [e for e in ents if clean_jockey_name(e.get("jockey")) == declared]
            data["jockey_prior_rides_for"] = declared
            data["jockey_prior_rides"] = len(prior)   # jockey_history.prior_rides_with_horse 讀（唯一標準）
            if prior:
                wins = sum(1 for e in prior if e.get("placing") == 1)
                win_txt = f"，{wins}勝" if wins else ""
                data["jockey_change_note"] = (
                    f"今仗轉用騎師{declared}（曾策此駒{len(prior)}次{win_txt}）")
            else:
                data["jockey_change_note"] = f"今仗轉用騎師{declared}（與此駒首次合作）"


CLASS_RANK_MAP = {
    "一級賽": 0,
    "二級賽": 1,
    "三級賽": 2,
    "第一班": 3,
    "第二班": 4,
    "第三班": 5,
    "第四班": 6,
    "第五班": 7,
    "C1": 3,
    "C2": 4,
    "C3": 5,
    "C4": 6,
    "C5": 7,
}

def _refresh_grade_transparency(horses):
    """Make the per-dimension rows add up to the FINAL raw score.

    The engine builds `grade_transparency.rows` before the orchestrator applies
    the whole-field race_shape cap and SIP boosts, so the dashboard strip used
    to explain a score the horse no longer had. After both steps: refresh every
    row's raw score / contribution from the final matrix and list the non-matrix
    adjustments, so baseline + Σ impact + Σ adjustments == ability_score_raw.

    Impact is measured against the dimension's TYPICAL horse (its display
    centre, i.e. the raw score that prints as 60), not raw 60 (Kelvin
    2026-10-11): 級數優勢 raw 63 prints 58.5 (below typical) but scored
    +0.6 against raw 60, so the dashboard drew a red bar next to a plus sign.
    baseline = 60 + Σ weight·(centre − 60) is the typical horse's raw score.
    """
    for horse in horses.values():
        auto = horse.get("python_auto") if isinstance(horse, dict) else None
        if not isinstance(auto, dict):
            continue
        transparency = auto.get("grade_transparency")
        matrix = auto.get("matrix_scores") or {}
        if not isinstance(transparency, dict) or not isinstance(transparency.get("rows"), list):
            continue
        baseline = 60.0
        for row in transparency["rows"]:
            key = row.get("key")
            if key not in matrix:
                continue
            raw = float(matrix[key])
            weight = float(row.get("weight") or 0.0)
            centred = key in CENTRED_MATRIX_WEIGHTS
            row["score_raw"] = round(raw, 2)
            row["score"] = round(float(to_dimension_display(key, raw)), 2)
            if "band" in row:  # 分數有改（例如外隊馬換分）就要跟住改判定，唔然 dashboard 沿用舊 ➖
                row["band"] = score_band(row["score"])
            row["contribution"] = round(weight * (raw - 60.0) if centred else raw * weight, 2)
            centre = float(MATRIX_DISPLAY_CENTRES.get(key, 60.0))
            row["impact"] = round(weight * (raw - centre), 4)
            baseline += weight * (centre - 60.0)
        adjustments = []
        boost = sum(float(flag.get("boost", 0) or 0) for flag in auto.get("sip_flags") or [])
        if boost:
            adjustments.append({"key": "sip_boost", "label": "shadow／SIP 調整", "raw": round(boost, 2)})
        overlay = sum(float((item or {}).get("applied_delta", 0.0) or 0.0) for item in (auto.get("overlays") or {}).values())
        if overlay:
            adjustments.append({"key": "overlays", "label": "情境修正", "raw": round(overlay, 2)})
        market = float(auto.get("market_history_delta", 0.0) or 0.0)
        if market:
            adjustments.append({"key": "market_history", "label": "上仗市場熱度", "raw": round(market, 2)})
        dstyle = float(auto.get("draw_style_delta", 0.0) or 0.0)
        if dstyle:
            adjustments.append({"key": "draw_style", "label": "檔位×跑法修正", "raw": round(dstyle, 2)})
        incident = float(auto.get("incident_history_delta", 0.0) or 0.0)
        if incident:
            adjustments.append({"key": "incident_history", "label": "上仗事件報告", "raw": round(incident, 2)})
        dmove = float(auto.get("distance_move_delta", 0.0) or 0.0)
        if dmove:
            adjustments.append({"key": "distance_move", "label": "大幅增程", "raw": round(dmove, 2)})
        smove = float(auto.get("surface_move_delta", 0.0) or 0.0)
        if smove:
            adjustments.append({"key": "surface_move", "label": "轉場", "raw": round(smove, 2)})
        vdist = float(auto.get("same_distance_venue_delta", 0.0) or 0.0)
        if vdist:
            adjustments.append({"key": "same_distance_venue", "label": "同程上名場地", "raw": round(vdist, 2)})
        hage = float(auto.get("horse_age_delta", 0.0) or 0.0)
        if hage:
            adjustments.append({"key": "horse_age", "label": "馬齡", "raw": round(hage, 2)})
        exc = float(auto.get("excuse_streak_delta", 0.0) or 0.0)
        if exc:
            adjustments.append({"key": "excuse_streak", "label": "連續兩仗有藉口", "raw": round(exc, 2)})
        thin = float(auto.get("thin_evidence_delta", 0.0) or 0.0)
        if thin:
            adjustments.append({"key": "thin_evidence", "label": "薄證據收窄", "raw": round(thin, 2)})
        pfig = float(auto.get("performance_figure_delta", 0.0) or 0.0)
        if pfig:
            adjustments.append({"key": "performance_figure", "label": "表現數字（取代段速）", "raw": round(pfig, 2)})
        dtr = float(auto.get("debut_trainer_delta", 0.0) or 0.0)
        if dtr:
            switched = (auto.get("foreign_live") or {}).get("switched_from_debut")
            adjustments.append({"key": "debut_trainer",
                                "label": "初出馬練馬師（全場置中：其他初出馬嘅影響）" if switched else "初出馬練馬師初出紀錄",
                                "raw": round(dtr, 2)})
        tt = float(auto.get("trial_score_delta", 0.0) or 0.0)
        if tt:
            adjustments.append({"key": "trial_score", "label": "試閘名次＋時間", "raw": round(tt, 2)})
        sfg = float(auto.get("straight_figure_delta", 0.0) or 0.0)
        if sfg:
            adjustments.append({"key": "straight_figure", "label": "直路表現數字（實驗性）", "raw": round(sfg, 2)})
        blend = float(auto.get("model_blend_delta", 0.0) or 0.0)
        if blend:
            adjustments.append({"key": "model_blend", "label": "新模型（試上線）", "raw": round(blend, 2)})
        transparency["adjustments"] = adjustments
        # 報告「評分總覽」嘅總分係引擎階段（後置調整之前）印嘅：補一行點樣去到最終分，唔然頂部同總覽對唔上。
        summary = transparency.get("summary")
        if isinstance(summary, str):
            for row in transparency["rows"]:
                if row.get("retired"):
                    continue
                label = row.get("label")
                if not label:
                    continue
                lines = summary.split("\n")
                for i, line in enumerate(lines):
                    if line.startswith(f"| {label} |"):
                        cells = line.split("|")
                        if len(cells) >= 8:
                            cells[2] = f" {row['score']:.1f} "
                            cells[3] = f" {row['score_raw']:.1f} "
                            weight = float(row.get("weight") or 0.0)
                            centred = row.get("key") in CENTRED_MATRIX_WEIGHTS and ("中心" in cells[4] or (auto.get("foreign_live") or {}).get("switched_from_debut"))
                            cells[4] = f" {weight * 100:.1f}%" + ("（以 60 為中心） " if centred else " ")
                            if weight:
                                cells[5] = f" {row['contribution']:+.2f} " if centred else f" {row['contribution']:.2f} "
                            else:
                                cells[5] = f" {row['contribution']:.2f} "
                            cells[6] = f" {row.get('band', '')} "
                            lines[i] = "|".join(cells)
                        break
                summary = "\n".join(lines)
            final_raw = float(auto["ability_score_raw"])
            display = float(auto["ability_score"])
            grade = auto["grade"]
            summary = re.sub(r"\d+D 維度加權總和（原始總分）= [-\d.]+ 分（原始尺，實測全場分佈 50–77）",
                             f"最終原始分 = {final_raw:.2f} 分", summary)
            summary = re.sub(r"換算顯示尺 = [\d.]+ 分 → 評級 \[[^]]+\]",
                             f"換算顯示尺 = {display:.2f} 分 → 評級 [{grade}]", summary)
            explanation = RacingEngine(horse, {})._grade_threshold_explanation(display, grade)
            summary = re.sub(r"\*\*📊 評級定義：\*\* [^\n]*", lambda _: explanation, summary)
            summary = summary.replace('（上面總覽係初出馬計法，以下面維度同最終分為準）', '（以上為普通馬權重）')
            transparency["summary"] = summary
        if isinstance(summary, str) and adjustments and "→ 後置調整" not in summary:
            final_raw = float(auto.get("ability_score_raw") or 0.0)
            bits = "、".join(f"{a['label']} {a['raw']:+.2f}" for a in adjustments)
            summary += (f"\n**→ 後置調整（唔屬任何維度）：{bits}；最終原始分 {final_raw:.2f} → 顯示尺 "
                        f"{float(auto.get('ability_score') or 0.0):.1f} 分 → 評級 [{auto.get('grade')}]**")
            transparency["summary"] = summary
        transparency["ability_score_raw"] = auto.get("ability_score_raw")
        transparency["impact_baseline"] = round(baseline, 4)


def _apply_sip_enhancements(horses):
    """後置 hook（SIP 已全部剷走）。

    SIP-C（原始分 64–68＋輕磅＋檔位 ≤5 → +1.0）喺 EXP-20261116-03 剷走（Kelvin 2026-11-16「打和就剷走」）：
    佢其實係對檔位嘅粗修正（同一檔位組入面輕／重磅殘差一樣），而家由 draw_style（檔位×跑法＋逐檔曲線）
    正式處理；有 draw_style 嘅模型入面剷 SIP-C：dev Δlog-loss −0.00017（CI 全負）、holdout −0.00011（跨零），打和。
    保留呢個空 function 做 hook：forward shadow arm（interaction_shadow 等）喺呢度之後加 shadow 調整。
    """
    return None

def _field_percentiles(values):
    """Return average within-field percentile ranks for numeric 7D scores."""
    numeric = {key: float(value) for key, value in values.items()}
    ordered = sorted(numeric.values())
    count = len(ordered) or 1
    result = {}
    for key, value in numeric.items():
        first = ordered.index(value) + 1
        last = count - ordered[::-1].index(value)
        result[key] = ((first + last) / 2.0) / count
    return result


def _class_rank(text):
    content = str(text or "").strip()
    if not content:
        return None
    ranks = [rank for token, rank in CLASS_RANK_MAP.items() if token in content]
    return min(ranks) if ranks else None


def _class_bucket(class_text, current_rank):
    target_rank = _class_rank(class_text)
    if target_rank is None or current_rank is None:
        return "unknown"
    if target_rank < current_rank:
        return "higher"
    if target_rank > current_rank:
        return "lower"
    return "same"


def _pretty_class_text(text):
    return "/".join(part for part in str(text or "").split() if part)


def _format_followup_example(item):
    class_text = _pretty_class_text(item["class_text"])
    if item["wins"] <= 1:
        return f"{item['name']}其後於{class_text}再贏"
    return f"{item['name']}其後於{class_text}再贏{item['wins']}場"


def _format_followup_bucket_summary(counts):
    parts = []
    if counts.get("higher"):
        parts.append(f"當中有{counts['higher']}匹其後升上更高班仍能再贏")
    if counts.get("same"):
        parts.append(f"{counts['same']}匹其後於同班再贏")
    if counts.get("lower"):
        parts.append(f"{counts['lower']}匹其後於較低班再贏")
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    return "；".join(parts[:-1]) + "；另有" + parts[-1]


def _unique_materialized_match(logic_path, pattern, label):
    matches = [
        path
        for path in sorted(logic_path.parent.glob(pattern))
        if is_materialized_file(path)
    ]
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise ValueError(f"multiple {label} files match {logic_path.name}: {names}")
    return matches[0] if matches else None


def _facts_path_for_logic(logic_path, race_number):
    if race_number in (None, ""):
        return None
    return _unique_materialized_match(
        logic_path, f"*Race {race_number} Facts.md", "Facts"
    )


def _trackwork_path_for_logic(logic_path, race_number):
    if race_number in (None, ""):
        return None
    return _unique_materialized_match(
        logic_path, f"*Race {race_number} 晨操.md", "trackwork"
    )


def _formguide_path_for_logic(logic_path, race_number):
    if race_number in (None, ""):
        return None
    return _unique_materialized_match(
        logic_path, f"*Race {race_number} 賽績.md", "formguide"
    )


def _attach_past_runs(logic_path, race_context, horses, meeting_date):
    """逐仗負磅／路程／分段時間由賽績檔寫入 `_data`（hkjc_racing_engine.past_runs）。
    冇賽績檔 = 唔寫，段速分照舊（冇負磅換算、冇對標準顯示）。"""
    path = _formguide_path_for_logic(logic_path, race_context.get("race_number"))
    if not path or not path.exists():
        return 0
    return past_runs.attach(path.read_text(encoding="utf-8"), horses, race_context, meeting_date)


def _racecard_path_for_logic(logic_path, race_number):
    if race_number in (None, ""):
        return None
    return _unique_materialized_match(
        logic_path, f"*Race {race_number} 排位表.md", "racecard"
    )


_RAIL_RE = re.compile(r'(?:草地|全天候|泥地)\s*[-–]?\s*[「"]?\s*([ABC](?:\s*\+\s*\d)?)\s*[」"]?\s*賽道')


def _parse_rail(text):
    """今場賽道配置（A/B/C/C+3…）by racecard 文字。顯示用，唔入評分。"""
    m = _RAIL_RE.search(str(text or ""))
    if m:
        return m.group(1).replace(" ", "")
    # 後備：淨「B 賽道」而無草地前綴
    m2 = re.search(r'\b([ABC](?:\s*\+\s*\d)?)\s*賽道', str(text or ""))
    return m2.group(1).replace(" ", "") if m2 else None


# Same pattern as racing_data_health._WITHDRAWN_NAME_RE.
_WITHDRAWN_RUNNER_RE = re.compile(
    r"(?:\s*[（(]\s*(?:退出|退賽|已退出|SCRATCHED|WITHDRAWN)\s*[)）]\s*|\s+(?:退出|退賽|已退出|SCRATCHED|WITHDRAWN)\s*)$",
    re.I,
)


def _is_withdrawn_runner(entry) -> bool:
    return bool(_WITHDRAWN_RUNNER_RE.search(str((entry or {}).get("horse_name") or "")))


def _parse_racecard_meta(text):
    """Read the authoritative race class + each runner's CURRENT official rating
    and the official rating CHANGE since last start (評分+/-) from the racecard
    (排位表.md). The Facts header can mis-label graded races (三級賽/二級賽/一級賽)
    as a default 'C4', so the racecard wins for display. The 評分+/- is the real
    last-race delta (previous rating = current - change) — more reliable than the
    rating_trend tail, which is ordered newest→oldest."""
    race_class = ""
    # 唔可以跨行：新馬／平磅賽嘅「班次:」係空，`\s*` 會食咗換行，捉到下一行
    # 「#### 第二部分：馬匹資料」做班次（報告賽事格局就咁顯示，EXP-20261112-14）。
    cm = re.search(r"^班次:[ \t]*(\S.*)$", text, re.M)
    if cm and cm.group(1).strip():
        race_class = cm.group(1).strip()
    info = {}
    numbered_blocks = list(
        re.finditer(r"^馬號:[ \t]*(?:S\d+|\d+)\b.*?(?=^馬號:[ \t]*(?:S\d+|\d+)\b|\Z)", text, re.M | re.S | re.I)
    )
    blocks = (
        [match.group(0) for match in numbered_blocks]
        if numbered_blocks
        else re.split(r"(?=馬名:\s*)", text)
    )
    for block in blocks:
        nm = re.search(r"馬名:\s*(.+)", block)
        number = re.search(r"^馬號:\s*(\d+)", block, re.M)
        rt = re.search(r"^評分:\s*(\d+)", block, re.M)
        if nm:
            ch = re.search(r"^評分\+/-:\s*(-?\d+)", block, re.M)
            jockey = re.search(r"^騎師:\s*(.+)", block, re.M)
            trainer = re.search(r"^練馬師:\s*(.+)", block, re.M)
            declared_weight = re.search(r"^負磅:\s*(\d+)", block, re.M)
            barrier = re.search(r"^檔位:\s*(\d+)", block, re.M)
            horse_id = re.search(r"^HKJC馬匹ID:\s*(HK_\d{4}_[A-HJ-Z]\d{3})", block, re.M | re.I)
            profile_url = re.search(r"^官方馬匹資料:\s*(\S+)", block, re.M)
            horse_code = re.search(r"^烙號:\s*([A-HJ-Z]\d{3})", block, re.M | re.I)
            international_rating = re.search(r"^國際評分:[ \t]*(\d+)[ \t]*$", block, re.M)
            hk_rating = re.search(r"^評分[（(]港分[）)]:[ \t]*(\d+)[ \t]*$", block, re.M)
            visiting = re.search(r"^訪港類別:[ \t]*([^\r\n]*)", block, re.M)
            import_type = re.search(r"^進口類別:[ \t]*([^\r\n]*)", block, re.M)
            jockey_text = jockey.group(1).strip() if jockey else ""
            claim_match = re.search(r"\(\s*(-\d+)\s*\)\s*$", jockey_text)
            claim = abs(int(claim_match.group(1))) if claim_match else 0
            effective_weight = (
                int(declared_weight.group(1)) - claim
                if declared_weight
                else None
            )
            entry = {
                "horse_name": nm.group(1).strip(),
                "jockey": re.sub(r"\s*\(\s*-\d+\s*\)\s*$", "", jockey_text).strip(),
                "trainer": trainer.group(1).strip() if trainer else None,
                "weight": effective_weight,
                "barrier": int(barrier.group(1)) if barrier else None,
                "jockey_claim": claim,
                "rating": int(rt.group(1)) if rt else None,
                "international_rating": int(international_rating.group(1)) if international_rating else None,
                "hk_rating": int(hk_rating.group(1)) if hk_rating else (int(rt.group(1)) if rt else None),
                "visiting_category": visiting.group(1).strip() if visiting else None,
                "import_category": import_type.group(1).strip() if import_type else None,
                "change": int(ch.group(1)) if ch else None,
                "horse_code": horse_code.group(1).upper() if horse_code else None,
                "hkjc_horse_id": horse_id.group(1).upper() if horse_id else None,
                "horse_profile_url": profile_url.group(1).strip() if profile_url else None,
            }
            info[nm.group(1).strip()] = entry
            if number:
                info[number.group(1)] = entry
    return race_class, info


def _section_for_horse(text, horse_number):
    pattern = re.compile(
        rf"^### 馬號 {re.escape(str(horse_number))} — .*?(?=^### 馬號 \d+ — |\Z)",
        re.M | re.S,
    )
    match = pattern.search(text)
    return match.group(0) if match else ""


def _parse_formline_rows(section_text):
    marker = "🔗 **賽績線:**"
    start = section_text.find(marker)
    if start < 0:
        return []
    lines = section_text[start:].splitlines()
    rows = []
    in_table = False
    race_num = race_date = race_id = my_finish = ""
    for line in lines:
        if line.startswith("| # | 日期 | 賽事 |"):
            in_table = True
            continue
        if not in_table:
            continue
        if not line.startswith("|"):
            break
        if set(line.replace("|", "").strip()) == {"-"}:
            continue
        cols = [part.strip() for part in line.strip().strip("|").split("|")]
        if len(cols) < 8:
            continue
        if cols[0].isdigit():
            race_num, race_date, race_id, my_finish = cols[:4]
        if not race_num:
            continue
        rows.append(
            {
                "race_num": race_num, "date": race_date, "race_id": race_id,
                "my_finish": my_finish, "opponent": cols[4], "opponents": cols[4],
                "class_text": cols[5], "next_class": cols[5],
                "result_text": cols[6], "next_performance": cols[6], "strength": cols[7],
            }
        )
    return rows


def _build_formline_opponent_summary(rows, current_rank):
    winners = []
    for row in rows:
        match = re.search(r"出\s*\d+\s*次:\s*(\d+)\s*勝", row["result_text"])
        if not match:
            continue
        wins = int(match.group(1))
        if wins <= 0:
            continue
        name = re.sub(r"^\s*\[\d+\]\s*", "", row["opponent"])
        name = re.sub(r"\s*\[ID:[^\]]*\]", "", name)
        name = re.sub(r"\s*[（(](?:頭馬|亞軍|季軍)[）)].*$", "", name).strip()
        if not name:
            continue
        bucket = _class_bucket(row["class_text"], current_rank)
        class_rank = _class_rank(row["class_text"])
        candidate = {
            "name": name,
            "wins": wins,
            "bucket": bucket,
            "class_rank": 99 if class_rank is None else class_rank,
            "class_text": row["class_text"],
        }
        winners.append(candidate)
    if not winners:
        return {}

    bucket_order = {"higher": 0, "same": 1, "lower": 2, "unknown": 3}
    items = sorted(
        winners,
        key=lambda item: (bucket_order.get(item["bucket"], 9), -item["wins"], item["class_rank"], item["name"]),
    )
    top_items = items[:2]
    highlight = "、".join(_format_followup_example(item) for item in top_items)
    counts = Counter(item["bucket"] for item in items)
    summary = f"對手後續交代: {highlight}"
    bucket_summary = _format_followup_bucket_summary(counts)
    if bucket_summary:
        summary += f"。整體睇，{bucket_summary}。"
    else:
        summary += "。"
    return {
        "formline_opponent_highlight": highlight,
        "formline_opponent_summary": summary,
        "formline_higher_win_count": counts.get("higher", 0),
        "formline_same_win_count": counts.get("same", 0),
        "formline_lower_win_count": counts.get("lower", 0),
    }


def _clean_anchor_value(value):
    text = str(value or "").strip()
    if text in {"", "N/A", "未知", "?", "？"}:
        return ""
    return text


def _parse_horse_headers(text):
    pattern = re.compile(
        r"^### 馬號\s*(\d+)\s*—\s*(.+?)\s*\|\s*騎師:\s*(.+?)(?:\s*\|\s*練馬師:\s*(.+?))?(?:\s*\|\s*負磅:\s*(\d+))?(?:\s*\|\s*檔位:\s*(\d+))?\s*$",
        re.M,
    )
    anchors = {}
    for match in pattern.finditer(text):
        horse_num = match.group(1).strip()
        entry = anchors.setdefault(horse_num, {})
        for key, group_idx in (
            ("horse_name", 2),
            ("jockey", 3),
            ("trainer", 4),
            ("weight", 5),
            ("barrier", 6),
        ):
            value = _clean_anchor_value(match.group(group_idx))
            if value:
                entry[key] = value
    return anchors


def _load_header_anchor_map(logic_path, race_context):
    race_number = race_context.get("race_number")
    anchors = {}
    # Trackwork is fallback. Facts is the complete pre-race layer and wins.
    for source_path in (
        _trackwork_path_for_logic(logic_path, race_number),
        _facts_path_for_logic(logic_path, race_number),
    ):
        if not source_path or not source_path.exists():
            continue
        parsed = _parse_horse_headers(source_path.read_text(encoding="utf-8"))
        for horse_num, values in parsed.items():
            merged = anchors.setdefault(str(horse_num), {})
            for key, value in values.items():
                if _clean_anchor_value(value):
                    merged[key] = value
    return anchors


def _enrich_horse_headers(horses, anchor_map, *, keep_embedded_combo_prior=False):
    for horse_num, horse_obj in horses.items():
        if not isinstance(horse_obj, dict):
            continue
        anchors = anchor_map.get(str(horse_num), {})
        for field in ("horse_name", "jockey", "trainer", "weight", "barrier"):
            fallback = _clean_anchor_value(anchors.get(field))
            if fallback:
                horse_obj[field] = fallback
        data = horse_obj.setdefault("_data", {})
        if isinstance(data, dict):
            if not keep_embedded_combo_prior:
                data.pop("jockey_trainer_combo_prior", None)
            if _clean_anchor_value(horse_obj.get("jockey")):
                data["jockey_name"] = horse_obj.get("jockey")
            if _clean_anchor_value(horse_obj.get("trainer")):
                data["trainer_name"] = horse_obj.get("trainer")
            if _clean_anchor_value(horse_obj.get("weight")):
                data["weight_carried"] = horse_obj.get("weight")


def _sync_race_shape_display(auto, raw_shape, horse):
    """封頂後 race_shape 原始分變咗：顯示尺、band、判讀分數一齊跟（審計 #9）。判讀文字及矩陣後調整亦重新計。"""
    from hkjc_racing_engine.scoring import matrix_score_tone
    display = to_dimension_display("race_shape", raw_shape)
    if display is None:
        return
    display = round(display, 2)
    if isinstance(auto.get("matrix_scores_display"), dict):
        auto["matrix_scores_display"]["race_shape"] = display
    if isinstance(auto.get("matrix"), dict):
        auto["matrix"]["race_shape"] = score_band(display)
    reasoning = (auto.get("matrix_reasoning") or {}).get("race_shape")
    if isinstance(reasoning, dict):
        reasoning.update(score=display, score_raw=round(float(raw_shape), 2),
                         symbol=score_band(display), tone=matrix_score_tone(display))
        from hkjc_racing_engine.engine_core import RacingEngine
        engine = RacingEngine(horse, {})
        reasoning["text"] = engine._describe_race_shape_matrix(
            display, auto.get("feature_scores") or {}, reasoning.get("evidence"))
        components = reasoning.get("components") or []
        if components:
            from hkjc_racing_engine.scoring import clip_score
            expected = clip_score(sum(clip_score(c["score"]) * c["weight"] for c in components))
            diff = round(float(raw_shape) - expected, 2)
            if abs(diff) >= 0.05:
                reasoning["adjustment"] = f"矩陣後調整：sub分加權後再{diff:+.1f}"
            else:
                reasoning.pop("adjustment", None)


def _cap_shadow_race_shape(candidate, median, cap, base_shape, base_weight):
    """影子套正式封頂：按影子自己嘅 race_shape 同實際權重調整 raw。"""
    matrix = candidate.get("matrix_scores")
    try:
        shape = float(matrix.get("race_shape")) if isinstance(matrix, dict) else float(base_shape)
    except (TypeError, ValueError):
        return
    adjusted = median + max(-cap, min(cap, shape - median))
    if abs(adjusted - shape) <= 1e-9:
        return
    weight = base_weight
    weights = candidate.get("weights")
    if isinstance(weights, dict) and weights.get("race_shape") is not None:
        weight = float(weights["race_shape"])          # weight_refit_t02：佢自己嘅權重
    elif candidate.get("applied") and isinstance(candidate.get("candidate_profile"), dict):
        # distance_suitability_v2：raw = (1−w)·乾淨分 + w·路程分，race_shape 只佔 (1−w)
        weight = base_weight * (1.0 - float(candidate["candidate_profile"].get("weight") or 0.0))
    try:
        raw = round(float(candidate["ability_score_raw"]) + weight * (adjusted - shape), 4)
    except (KeyError, TypeError, ValueError):
        return
    if isinstance(matrix, dict):
        candidate["matrix_scores"] = {**matrix, "race_shape": round(adjusted, 2)}
    candidate["ability_score_raw"] = raw
    candidate["ability_score"] = round(to_display_scale(raw), 2)
    candidate["grade"] = compute_grade(candidate["ability_score"])


def _runner_brands(obj):
    """烙號集合（HKJC馬匹ID 尾四位／horse_code）；冇身份資料 = 空集合。"""
    brands = set()
    data = obj.get("_data") if isinstance(obj.get("_data"), dict) else {}
    trackwork = obj.get("trackwork") if isinstance(obj.get("trackwork"), dict) else {}
    for value in (obj.get("hkjc_horse_id"), obj.get("horse_code"), data.get("horse_code"), trackwork.get("horseid")):
        text = str(value or "").strip().upper()
        if text:
            brands.add(text.rsplit("_", 1)[-1])
    return brands


def _align_runner_headers(logic_path, race_context, horses):
    """Canonicalize runner identity once before any scoring context is derived."""
    original_names = {str(k): v.get("horse_name") for k, v in horses.items() if isinstance(v, dict)}
    _enrich_horse_headers(
        horses,
        _load_header_anchor_map(logic_path, race_context),
    )

    for horse in horses.values():
        if isinstance(horse, dict) and isinstance(horse.get("_data"), dict):
            horse["_data"].pop("racecard_carried_weight", None)
    racecard_path = _racecard_path_for_logic(logic_path, race_context.get("race_number"))
    if racecard_path and racecard_path.exists():
        rc_text = racecard_path.read_text(encoding="utf-8")
        rc_class, rc_info = _parse_racecard_meta(rc_text)
        if rc_class:
            race_context["race_class"] = rc_class
        rail = _parse_rail(rc_text)
        if rail:
            race_context["rail"] = rail
        # A runner scratched after the first build stays on the racecard as
        # 「馬名 (退出)」; Logic correctly drops it. Counting it here failed the
        # whole race (2026-10-11 R4: #3 三軍勇將 scratched 21:33, race unscored).
        official_numbers = {
            key for key, entry in rc_info.items()
            if str(key).isdigit() and not _is_withdrawn_runner(entry)
        }
        logic_numbers = {str(key) for key in horses}
        # Logic 有、排位表冇 = 建 Logic 之後退出（排位表重抽時已經冇咗佢）。
        # 以前成場拒絕評分（舊存檔 7/441 場）；而家照排位表剔走，記低係邊匹。
        # 反過來（排位表有、Logic 冇）冇資料可評，照舊報錯。
        scratched = sorted(logic_numbers - official_numbers, key=_horse_number_sort_key) if official_numbers else []
        for number in scratched:
            horse_key = next(key for key in horses if str(key) == number)
            removed = horses.pop(horse_key)
            race_context.setdefault("scratched_after_logic", []).append(
                {"horse_number": number, "horse_name": (removed or {}).get("horse_name", "")})
        logic_numbers -= set(scratched)
        if official_numbers and official_numbers != logic_numbers:
            raise ValueError(
                "runner set differs between Logic and racecard: "
                f"Logic={sorted(logic_numbers, key=_horse_number_sort_key)}, "
                f"racecard={sorted(official_numbers, key=_horse_number_sort_key)}"
            )
        for horse_num, horse_obj in horses.items():
            if not isinstance(horse_obj, dict):
                continue
            info = rc_info.get(str(horse_num)) or rc_info.get(horse_obj.get("horse_name"))
            if not info:
                continue
            # 後備馬補上同一馬號：Logic 近績／Facts 仲係退出馬嘅，唔准只換 header 照評。
            old_brands, new_brands = _runner_brands(horse_obj), _runner_brands(info)
            if (len(old_brands) > 1 or len(new_brands) > 1
                    or (old_brands and new_brands and old_brands != new_brands)
                    or (not old_brands and original_names.get(str(horse_num))
                        and info.get("horse_name")
                        and original_names[str(horse_num)] != info["horse_name"])):
                raise ValueError(
                    f"runner identity changed for #{horse_num}: Logic={sorted(old_brands)}, "
                    f"racecard={sorted(new_brands)}; rebuild Facts/Logic before rescoring"
                )
            horse_obj["foreign_assessment"] = {
                "international_rating": info.get("international_rating"),
                "hk_rating": info.get("hk_rating"),
                "visiting_category": info.get("visiting_category"),
                "import_category": info.get("import_category"),
                "status": "inputs_only",
            }
            for field in ("horse_name", "jockey", "trainer", "weight", "barrier"):
                if info.get(field) not in (None, ""):
                    horse_obj[field] = info[field]
            if info.get("horse_code") or info.get("hkjc_horse_id"):
                old_brand = _horse_brand(horse_obj)
                new_brand = _horse_brand(info)
                if info.get("hkjc_horse_id") or not old_brand or old_brand != new_brand:
                    for field in ("horse_code", "hkjc_horse_id", "horse_profile_url"):
                        horse_obj.pop(field, None)
            for field in ("horse_code", "hkjc_horse_id", "horse_profile_url"):
                if info.get(field):
                    horse_obj[field] = info[field]
            if info.get("weight") is not None:
                # 排位表負磅 = 讓磅官分配嘅宣佈負磅；`weight` 已扣見習減磅（EXP-20261029-30）。
                horse_obj.setdefault("_data", {})["declared_weight"] = (
                    int(info["weight"]) + int(info.get("jockey_claim") or 0)
                )
                # 今仗實際負磅供段速換算使用。
                horse_obj["_data"]["racecard_carried_weight"] = int(info["weight"])
            if info.get("rating") is not None:
                data = horse_obj.setdefault("_data", {})
                data["current_rating"] = info["rating"]
                if info.get("change") is not None:
                    data["rating_change"] = info["change"]
        # 負磅分讀官方評分（距全場最高評分幾多分），唔再由負磅推返（EXP-20261111-10）。
        # 只計退出之後仲喺場嘅馬。
        ratings = [
            int(horse_obj["_data"]["current_rating"])
            for horse_obj in horses.values()
            if isinstance(horse_obj, dict)
            and (horse_obj.get("_data") or {}).get("current_rating") is not None
        ]
        if ratings:
            top_rating = max(ratings)
            race_context["field_top_rating"] = top_rating
            for horse_obj in horses.values():
                data = horse_obj.get("_data") if isinstance(horse_obj, dict) else None
                if data and data.get("current_rating") is not None:
                    data["rating_gap"] = top_rating - int(data["current_rating"])

    _enrich_horse_headers(horses, {})
    race_context["field_horse_names"] = [
        horse.get("horse_name")
        for horse in horses.values()
        if isinstance(horse, dict) and horse.get("horse_name")
    ]


def _horse_number_sort_key(value):
    text = str(value)
    return (0, int(text)) if text.isdigit() else (1, text)


# 正式運行不信沒有截點證明的舊 Facts；回放只可透過實例參數指定。
TRUST_LEGACY_FORMLINE_FACTS = False


def _load_formline_opponent_summaries(logic_path, race_context, horses, *, trust_legacy=False):
    facts_path = _facts_path_for_logic(logic_path, race_context.get("race_number"))
    if not facts_path or not facts_path.exists():
        return {}
    text = facts_path.read_text(encoding="utf-8")
    current_rank = _class_rank(race_context.get("race_class"))
    summaries = {}
    for horse_num in horses.keys():
        section = _section_for_horse(text, horse_num)
        if not section:
            continue
        cutoff = str(race_context.get("race_date") or "")
        proof = re.search(r"\*\*後續賽績截點（不含）:\*\*\s*(\d{4}-\d{2}-\d{2})", section)
        # 舊 Facts 冇截點標記 → 證明唔到對手後續賽績冇越過今仗，正式運行唔入分。
        # 只限明確指定的回放實例，正式路徑保持 False。
        legacy_ok = not proof and trust_legacy
        if not cutoff or not (legacy_ok or (proof and proof.group(1) == cutoff)):
            continue
        rows = before_cutoff(_parse_formline_rows(section), cutoff)
        if not rows:
            continue
        rows = dedupe_opponents(rows)
        rating, stats = strength_rating(rows)
        summary = _build_formline_opponent_summary(rows, current_rank)
        # Preserve the historical label wording: the scoring signal treats
        # "強組比例" as strong, even when the displayed rating is 中弱.
        ratio_label = "強組比例" if "強組比例" in section else "對手強度分／有效對手數"
        summary.update({"formline_table": rows, "formline_strength": f"{rating} ({ratio_label}: {stats})"})
        summary["formline_cutoff_verified"] = bool(proof and proof.group(1) == cutoff)
        summary.setdefault("formline_opponent_highlight", "")
        summary.setdefault("formline_opponent_summary", "")
        for bucket in ("higher", "same", "lower"):
            summary.setdefault(f"formline_{bucket}_win_count", 0)
        summaries[str(horse_num)] = summary
    return summaries

_SIGNED_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _first_section_min_delta(section_text):
    """Fastest first-section deviation vs HKJC standard over the Facts 全段速剖面 (≤ 6 runs).

    Δ1 < 0 = faster than standard. The table has 12 or 14 columns depending on
    whether any listed run had five sections, so Δ1 is located by header —
    hard-coded column indices read S5 instead of Δ1 on 14-column tables
    (EXP-20261016-51). Fewer than two valid runs → None (no evidence).
    """
    marker = "全段速剖面"
    if marker not in section_text:
        return None
    table = section_text.split(marker, 1)[1].split("🔧", 1)[0]
    column = None
    values = []
    for line in table.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and cells[0] == "#":
            column = cells.index("Δ1") if "Δ1" in cells else None
            continue
        if (column is not None and cells and cells[0].isdigit() and len(cells) > column
                and _SIGNED_NUMBER.fullmatch(cells[column])):
            values.append(float(cells[column]))
    return min(values) if len(values) >= 2 else None


def _same_course_best_times(race_context, horses):
    """{horse_key: 同程最佳時間顯示字串}；冇 horse_code 嘅馬唔計。失敗返回 {}，唔影響評分。"""
    if not isinstance(race_context, dict) or not isinstance(horses, dict):
        return {}
    try:
        import hkjc_same_course_times as same_course

        codes = {}
        for key, horse in horses.items():
            data = horse.get("_data") if isinstance(horse, dict) else None
            code = (horse.get("horse_code") if isinstance(horse, dict) else None) or (
                data.get("horse_code") if isinstance(data, dict) else None)
            if code:
                codes[key] = str(code).strip()
        return same_course.field_best_times(race_context.get("race_date"), same_course.race_cell(race_context), codes)
    except Exception:  # noqa: BLE001 — display only
        return {}


def _load_first_section_deltas(logic_path, race_context, horses):
    """Facts → Logic `_data["first_section_min_delta"]` (EXP-20261016-52/53)."""
    facts_path = _facts_path_for_logic(logic_path, race_context.get("race_number"))
    if not facts_path or not facts_path.exists():
        return {}
    text = facts_path.read_text(encoding="utf-8")
    out = {}
    for horse_num in horses.keys():
        value = _first_section_min_delta(_section_for_horse(text, horse_num))
        if value is not None:
            out[str(horse_num)] = round(value, 2)
    return out


def _load_official_injury_records(logic_path, meeting_date, horses):
    """全日出賽馬匹資料 PDF 嘅官方傷患記錄 → Logic `_data["official_injury_records"]`（2026-10-20）。

    以前 `medical_flags` 只掃賽事短評，兩仗之間嘅手術／受傷永遠睇唔到。顯示一律用；
    計分預設唔用（`scoring.OFFICIAL_INJURY_SCORING`，A/B 見 EXP-20261020-02）。
    """
    if meeting_date is None:
        return {}
    from hkjc_official_injury import injury_records_for_meeting
    by_name = injury_records_for_meeting(Path(logic_path).parent, meeting_date)
    out = {}
    for h_num, horse in horses.items():
        if not isinstance(horse, dict):
            continue
        records = by_name.get(str(horse.get("horse_name") or "").strip())
        if records:
            out[str(h_num)] = records
    return out


def _horse_brand(horse):
    """排位表烙號（`烙號:` 或 `HKJC馬匹ID` 尾四位）；兩者都有但唔一致 = 身份未明 → None。"""
    code = str(horse.get("horse_code") or "").strip().upper()
    hid = re.fullmatch(r"HK_\d{4}_([A-Z]\d{3})", str(horse.get("hkjc_horse_id") or "").strip().upper())
    from_id = hid.group(1) if hid else ""
    if code and from_id and code != from_id:
        return None
    return code or from_id or None


DEFAULT_SHADOW_PROFILES = SHADOW_PROFILES


class HKJCAutoOrchestrator:
    def __init__(self, target_path, scoring_profile="mainline", shadow_profile=None, *, trust_legacy_formline_facts=False):
        self.target_path = Path(target_path)
        self.trust_legacy_formline_facts = trust_legacy_formline_facts
        self.is_meeting = self.target_path.is_dir()
        self.scoring_profile = scoring_profile
        raw_profiles = shadow_profile or ""
        self.shadow_profiles = tuple(
            dict.fromkeys(
                profile.strip()
                for profile in str(raw_profiles).split(",")
                if profile.strip()
            )
        )
        self.shadow_profile = ",".join(self.shadow_profiles)
        self.races = []
        self.log_path = (self.target_path if self.is_meeting else self.target_path.parent) / "racing_run_log.jsonl"
        self.summary_path = (self.target_path if self.is_meeting else self.target_path.parent) / "evaluation_summary.json"

    def run(self):
        print(f"🚀 Starting HKJC Wong Choi Auto scoring on: {self.target_path}")
        if self.validate_engine():
            return 1

        if self.is_meeting:
            logic_files = sorted(
                self.target_path.glob("Race_*_Logic.json"),
                key=_race_file_sort_key,
            )
            if not logic_files:
                print(f"❌ No Race_*_Logic.json files found in {self.target_path}")
                return 1
            self.races = logic_files
        else:
            if not self.target_path.name.endswith("_Logic.json"):
                print(f"❌ Target {self.target_path} is not a Logic JSON file.")
                return 1
            self.races = [self.target_path]
        self._emit_event(
            "run_started",
            target=str(self.target_path),
            scoring_profile=self.scoring_profile,
            shadow_profile=self.shadow_profile,
            shadow_profiles=list(self.shadow_profiles),
            race_count=len(self.races),
            is_meeting=self.is_meeting,
        )

        results = []
        failed = []
        for race_file in self.races:
            try:
                result = self.score_race(race_file)
            except Exception as exc:
                print(f"❌ {race_file.name}: unhandled scoring error: {exc}")
                result = None
            if result:
                results.append(result)
            else:
                failed.append(race_file.name)

        if self.is_meeting and results:
            meeting_csv = self.target_path / "HKJC_Auto_Scoring.csv"
            meeting_csv.write_text(render_meeting_csv(results), encoding="utf-8")
            print(f"📄 Meeting CSV: {meeting_csv}")
            summary = self._write_evaluation_summary(results)
            self._emit_event(
                "evaluation_completed",
                summary_path=str(self.summary_path),
                kpis=summary.get("kpis", {}),
            )

        if failed:
            print("\n❌ HKJC Wong Choi Auto completed with failed races:")
            for name in failed:
                print(f"   - {name}")
            return 1

        print("\n✅ HKJC Wong Choi Auto scoring completed.")
        return 0

    def validate_engine(self):
        if not getattr(self, "_validate_engine_requested", False):
            return []
        errors = []
        errors.extend(validate_engine_scripts(SCRIPT_DIR))
        if errors:
            print("\n❌ Engine validation failed:")
            for error in errors:
                print(f"   - {error}")
            return errors
        print("✅ Engine validation passed.")
        return []

    def score_race(self, race_file):
        print(f"\n📊 Scoring {race_file.name}...")
        if not is_materialized_file(race_file):
            print(f"❌ Logic file is not materialized locally: {race_file}")
            return None
        try:
            with open(race_file, "r", encoding="utf-8") as f:
                logic_data = json.load(f)
        except Exception as e:
            print(f"❌ Failed to load {race_file}: {e}")
            return

        logic_data = self.score_logic_data(race_file, logic_data, event_sink=self._emit_event)
        if logic_data is None:
            return None

        # Build and validate every derived artifact before replacing any
        # last-known-good file.
        try:
            prepared_outputs = prepare_race_outputs(race_file, logic_data)
            _atomic_write_json(race_file, logic_data)
            print(f"   ✅ Updated {race_file.name}")
            md_path, csv_path = write_prepared_race_outputs(prepared_outputs)
            print(f"   📄 Markdown: {md_path.name}")
            print(f"   📄 CSV: {csv_path.name}")
            try:
                from hkjc_racing_engine import joint_lock2
                live = os.environ.get("WC_HKJC_LIVE_CARD") == "1"
                race_date = (logic_data.get("race_analysis") or {}).get("race_date")
                if joint_lock2.ENABLED and live and race_date:
                    marker = SCRIPT_DIR.parents[1] / "hkjc_daily_auto/state/joint_lock2_activation.json"
                    joint_lock2.register_live_activation(race_date, marker, enabled=True, live=True)
            except Exception:
                logging.exception("Unable to register J1 live activation for %s", race_file)
            return logic_data
        except Exception as e:
            print(f"❌ Failed to write outputs for {race_file}: {e}")
            return None

    def score_logic_data(self, race_file, logic_data, *, event_sink=None, _joint_branch=False, _joint_on=False):
        """Run complete production scoring without publishing race outputs.

        Input data is copied; Logic/Markdown/CSV, event logs and meeting results
        are not written here. Existing source readers/enrichment remain active:
        this is NOT an offline/PIT resource sandbox. A research caller must bind
        every source and any enrichment/cache behavior before corpus execution.
        Ordinary score_race supplies its existing event writer explicitly.
        """
        from hkjc_racing_engine import joint_lock2
        input_context = logic_data.get("race_analysis") or {}
        j1_horses = None
        if joint_lock2.ENABLED and not _joint_branch and not _joint_on:
            baseline = self.score_logic_data(race_file, logic_data, event_sink=event_sink, _joint_on=True)
            if baseline is None:
                return None
            try:
                j1_logic = self.score_logic_data(race_file, logic_data, _joint_branch=True)
                if j1_logic is None:
                    raise ValueError("J1 replay failed validation")
                candidate = self.score_logic_data(race_file, logic_data, _joint_on=j1_logic.get("horses") or {})
                if candidate is None:
                    raise ValueError("J1 candidate failed validation")
                return candidate
            except Exception:
                logging.exception("J1 lock2 failed for %s; restoring OFF result", race_file)
                return baseline
        if isinstance(_joint_on, dict):
            j1_horses = _joint_on
        logic_data = deepcopy(logic_data)
        race_context = logic_data.setdefault("race_analysis", {})
        horses = logic_data.get("horses", {})
        if isinstance(race_context, dict):
            _align_runner_headers(race_file, race_context, horses)
            meeting_date = _meeting_date_for_logic(race_file, race_context)
            if meeting_date is not None:
                race_context["race_date"] = meeting_date.isoformat()
            if str(race_context.get("venue") or "").strip() in ("", "Unknown"):
                venue = _meeting_venue_for_logic(race_file)
                if venue:
                    race_context["venue"] = venue
            # 舊 Logic／回放可能寫 HV／HappyValley／ST：入口統一做中文，所有組件同一個認法（審計 #7）。
            if race_context.get("venue"):
                race_context["venue"] = canonical_venue(race_context["venue"])
            _card_profile_history(race_file, horses, meeting_date)
            _attach_upcoming_entries(horses, meeting_date)
            # 段速維度：L400 按負磅換算（入分）＋ 對馬會標準（只顯示）—— EXP-20261112-13
            _attach_past_runs(race_file, race_context, horses, meeting_date)
        # Embedded Logic may come from old Facts with unbounded follow-up data.
        for horse in horses.values():
            if isinstance(horse, dict):
                for data in (horse, horse.get("_data")):
                    if isinstance(data, dict):
                        for key in tuple(data):
                            if key.startswith("formline_"):
                                data.pop(key)
        formline_summaries = _load_formline_opponent_summaries(
            race_file, race_context, horses, trust_legacy=self.trust_legacy_formline_facts)
        for h_num, summary in formline_summaries.items():
            horse_obj = horses.get(h_num)
            if not isinstance(horse_obj, dict):
                continue
            data = horse_obj.setdefault("_data", {})
            if isinstance(data, dict):
                data.update(summary)
        if _facts_path_for_logic(race_file, race_context.get("race_number")) is not None:
            # Facts is authoritative even when it no longer contains enough runs.
            # Logic-only inputs retain their embedded evidence.
            for horse in horses.values():
                data = horse.get("_data") if isinstance(horse, dict) else None
                if isinstance(data, dict):
                    data.pop("first_section_min_delta", None)
        for h_num, value in _load_first_section_deltas(race_file, race_context, horses).items():
            horse_obj = horses.get(h_num)
            if isinstance(horse_obj, dict) and isinstance(horse_obj.setdefault("_data", {}), dict):
                horse_obj["_data"]["first_section_min_delta"] = value
        # 同程最佳時間（對全場）：只顯示，引擎冇任何地方讀（EXP-20261025-08 入分 REJECT）。
        for h_num, text in _same_course_best_times(race_context, horses).items():
            horse_obj = horses.get(h_num)
            if isinstance(horse_obj, dict) and isinstance(horse_obj.setdefault("_data", {}), dict):
                horse_obj["_data"]["same_course_best_time"] = text
        injury_date = meeting_date if isinstance(race_context, dict) else None
        for h_num, records in _load_official_injury_records(race_file, injury_date, horses).items():
            horse_obj = horses.get(h_num)
            if isinstance(horse_obj, dict) and isinstance(horse_obj.setdefault("_data", {}), dict):
                horse_obj["_data"]["official_injury_records"] = records

        # 外隊馬（VIS／零港績 PP）海外往績喺入本地引擎（騎練／近績／段速）前經單一入口嚴格截日期；本地馬完全唔郁。
        foreign_shadow.truncate_foreign_overseas_rows(horses, race_context.get("race_date"))

        for h_num, h_obj in horses.items():
            h_obj.pop("fix_flags", None)
            h_name = h_obj.get("horse_name", "Unknown")
            print(f"   - Scoring Horse {h_num}: {h_name}")

            engine = RacingEngine(h_obj, race_context)
            result = engine.analyze_horse()
            # 情境 overlay：逐匹計（shadow 都計），加分喺全場 robustness 之後先做。
            result["overlays"] = overlay_registry.overlay_record(overlay_registry.evaluate_overlays(engine))
            shadows = self._build_shadow_profiles(engine, result)
            for shadow in shadows:
                result.setdefault("shadow_profiles", {})[shadow["profile"]] = shadow

            try:
                result["guest_jockey"] = guest_jockey.for_race(h_obj.get("jockey"), race_context.get("race_date"))
            except Exception:
                logging.warning("客串騎師標籤失敗，略過馬匹 %s", h_num, exc_info=True)
                result["guest_jockey"] = None
            h_obj["python_auto"] = result
            if event_sink is not None:
                event_sink(
                    "horse_scored",
                    race_file=race_file.name,
                    race_number=race_context.get("race_number"),
                    horse_number=str(h_num),
                    horse_name=h_name,
                    ability_score=result.get("ability_score"),
                    grade=result.get("grade"),
                    shadow_profile=shadows[0]["profile"] if len(shadows) == 1 else "",
                    shadow_profiles=[shadow["profile"] for shadow in shadows],
                    shadow_ability_scores={
                        shadow["profile"]: shadow.get("ability_score")
                        for shadow in shadows
                    },
                )
            # Also update the classic matrix if requested (optional rule)
            # h_obj["matrix"] = result["matrix"]

        _apply_sip_enhancements(horses)
        if _joint_branch:
            joint_lock2.apply_j1(horses, race_file, input_context)
        self._apply_mainline_shape_robustness(horses)
        self._apply_overlays(horses)
        # 上仗賠率（EXP-20261115-07）：overlays 之後、grade／排名之前（同回放 dump 嘅 raw 一致）
        market_history.apply(horses, race_context.get("race_date"))
        # 檔位 × 跑法（EXP-20261116-01）：上仗賠率之後、grade／排名之前
        draw_style.apply(horses, race_context)
        # 上仗事件報告（EXP-20261116-06）：檔位 × 跑法之後、grade／排名之前
        incident_history.apply(horses, race_context.get("race_date"))
        # 大幅增程（EXP-20261117-03 D1）：事件報告之後、grade／排名之前
        distance_move.apply(horses, race_context)
        # 轉場（EXP-20261117-06 K2）：大幅增程之後、grade／排名之前
        surface_move.apply(horses, race_context)
        # 同程上名要同場地（EXP-20261119-01 V2）＋馬齡（A2）：轉場之後、grade／排名之前
        venue_distance.apply(horses, race_context)
        horse_age.apply(horses, race_context)
        # 連續兩仗有藉口（EXP-20261119-06 X1，實驗性上線）：馬齡之後、薄證據收窄之前
        excuse_streak.apply(horses, race_context.get("race_date"))
        # 薄證據長休馬收窄信心（EXP-20261119-05 S3）：2026-12-22 已退回（ENABLED=False），呼叫保留供重開
        thin_evidence.apply(horses, race_context)
        # 表現數字取代段速維度（EXP-20261123-10 SW）：真正最後一個後置組件（回放 base 已含以上全部），grade／排名之前
        performance_figure.apply(horses, race_context)
        # 初出馬練馬師初出上名率（EXP-20261123-13 DT）：表現數字之後、grade／排名之前（回放 base 已含表現數字）
        debut_trainer.apply(horses, race_context)
        # 直路表現數字（EXP-20261123-18 SF，Kelvin 2026-11-24 實驗性上線）：初出馬之後、grade／排名之前
        straight_figure.apply(horses, race_context)
        import copy
        neutral_horses = copy.deepcopy(horses)
        foreign_ok = False
        try:
            foreign_shadow.apply(horses, race_context.get("race_date"), meeting_dir=race_file.parent,
                                 race_distance=race_context.get("distance"))
            from hkjc_racing_engine import foreign_scored
            if foreign_scored.FOREIGN_SCORE_LIVE:
                foreign_scored.apply_live(horses)
            foreign_ok = True
        except Exception as exc:
            if _joint_branch or j1_horses is not None:
                raise
            horses.clear()
            horses.update(neutral_horses)
            logic_data.pop("foreign_scored", None)
            print(f"⚠️ 外隊馬評估分失敗，採用中性分：{type(exc).__name__}: {exc}")
        # 海外往績紙上版（D20，EXP-20261227-06）：只喺複本計，失敗唔影響正式分
        foreign_paper = None
        if foreign_ok and not foreign_scored.FOREIGN_SCORE_LIVE:
            try:
                foreign_paper = foreign_scored.paper(horses, race_context)
            except Exception as exc:
                print(f"⚠️ 外隊馬紙上版失敗，今場唔記錄：{type(exc).__name__}: {exc}")
        # 試閘名次＋時間（EXP-20261223-10）：外隊馬身份定咗之後先計，初出／普通馬比重同研究一樣
        barrier_trial.apply(horses, race_context)
        if foreign_ok:
            neutral_context = dict(race_context)
            barrier_trial.apply(neutral_horses, neutral_context)
        pre_rank_snapshot = copy.deepcopy(logic_data) if foreign_ok else None
        neutral_snapshot = copy.deepcopy(neutral_horses) if foreign_ok else None
        if j1_horses is not None:
            joint_lock2.apply_lock2(horses, j1_horses)
        else:
            # 新模型混合（EXP-20261222-38，試上線）：所有後置調整之後、評分構成／排名之前
            model_blend.apply(logic_data, race_context, race_file.parent)
        _refresh_grade_transparency(horses)
        self._apply_7d_official_ranking(horses)
        # ensure_verdict owns the single deterministic ranking path, including
        # the horse-number exact-tie key.
        ensure_verdict(logic_data)
        self._finalize_shadow_profiles(logic_data)
        # 白話重點（純顯示，排名之後先做）：點解排呢度、要留意乜、邊度冇資料。
        try:
            logic_data.pop("foreign_scored", None)
            if foreign_paper is not None:
                for number, entry in foreign_paper["horses"].items():
                    entry["official_rank"] = horses[number]["python_auto"].get("rank")
                logic_data["foreign_scored"] = foreign_paper
            elif foreign_ok and foreign_scored.FOREIGN_SCORE_LIVE:
                logic_data["foreign_scored"] = foreign_scored.build(logic_data)
        except Exception as exc:
            if _joint_branch or j1_horses is not None:
                raise
            logic_data.pop("foreign_scored", None)
            print(f"⚠️ 外隊馬名次比較失敗：{type(exc).__name__}: {exc}")
        race_summary.attach(logic_data, meeting_dir=race_file.parent)
        logic_data["python_auto_run_contract"] = scoring_run_contract()

        logic_errors = validate_logic_data(logic_data)
        if logic_errors and (_joint_branch or j1_horses is not None):
            raise ValueError("J1 validation failed: " + "; ".join(logic_errors[:3]))
        if logic_errors and foreign_ok and pre_rank_snapshot is not None:
            # 外隊馬新分令驗證唔過（2026-12-13 SHADOW-027 教訓）：退返中性分重做排名，唔令成場失敗。
            print("⚠️ 外隊馬評估分令驗證失敗，退返中性分：" + "; ".join(logic_errors[:3]))
            logic_data.clear()
            logic_data.update(pre_rank_snapshot)
            horses = logic_data.get("horses", {})
            horses.clear()
            horses.update(neutral_snapshot)
            if "python_auto_barrier_trial" in neutral_context:
                logic_data["race_analysis"]["python_auto_barrier_trial"] = neutral_context["python_auto_barrier_trial"]
            logic_data.pop("foreign_scored", None)
            if j1_horses is not None:
                joint_lock2.apply_lock2(horses, j1_horses)
            else:
                model_blend.apply(logic_data, race_context, race_file.parent)
            _refresh_grade_transparency(horses)
            self._apply_7d_official_ranking(horses)
            ensure_verdict(logic_data)
            self._finalize_shadow_profiles(logic_data)
            race_summary.attach(logic_data, meeting_dir=race_file.parent)
            logic_data["python_auto_run_contract"] = scoring_run_contract()
            logic_errors = validate_logic_data(logic_data)
        if logic_errors:
            print("❌ Logic validation failed:")
            for error in logic_errors:
                print(f"   - {error}")
            return None

        logic_data.pop('clean_tabicl_source', None)
        market = market_history._TABLE
        if market and market.get('version') == 2:
            logic_data['clean_tabicl_source'] = {'engine': _scoring_engine_id(), 'market_version': 2,
                                                 'recovered_days': market.get('recovered_days', []),
                                                 'style_recovered_days': (draw_style._TABLE or {}).get('recovered_days', []),
                                                 'market_through': market.get('last_date')}
        return logic_data

    def _emit_event(self, event_type, **payload):
        record = {"event_type": event_type, **payload}
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _write_evaluation_summary(self, results):
        actual = self._load_meeting_results()
        kpis = {"gold": 0, "good": 0, "min_threshold": 0, "single": 0, "champion": 0}
        shadow_profile_stats = {}
        evaluated_races = 0
        for logic_data in results:
            race_number = str((logic_data.get("race_analysis") or {}).get("race_number") or "")
            actual_top3 = actual.get(race_number, [])
            if not actual_top3:
                continue
            evaluated_races += 1
            ranked = sorted(
                (
                    (
                        int(horse_num),
                        horse_data.get("python_auto", {}).get("rank", 999),
                        horse_data.get("python_auto", {}).get("ability_score", 0.0),
                    )
                    for horse_num, horse_data in (logic_data.get("horses") or {}).items()
                ),
                key=lambda item: (item[1], -item[2], item[0]),
            )
            picks = [horse_num for horse_num, _rank, _ability in ranked[:3]]
            actual_top3_set = set(actual_top3)
            hits_in_top3 = sum(1 for horse_num in picks[:3] if horse_num in actual_top3_set)
            top2_hits = sum(1 for horse_num in picks[:2] if horse_num in actual_top3_set)
            if hits_in_top3 == 3:
                kpis["gold"] += 1
            if top2_hits == 2:
                kpis["good"] += 1
            if hits_in_top3 >= 2:
                kpis["min_threshold"] += 1
            if hits_in_top3 >= 1:
                kpis["single"] += 1
            if picks and actual_top3 and picks[0] == actual_top3[0]:
                kpis["champion"] += 1
            for profile_name, verdict in (logic_data.get("python_auto_shadow_verdicts") or {}).items():
                shadow_stats = shadow_profile_stats.setdefault(
                    profile_name,
                    {"gold": 0, "good": 0, "min_threshold": 0, "single": 0, "champion": 0, "races": 0},
                )
                shadow_picks = []
                for item in verdict.get("top4", []):
                    try:
                        shadow_picks.append(int(item.get("horse_number")))
                    except (TypeError, ValueError):
                        continue
                if not shadow_picks:
                    continue
                shadow_stats["races"] += 1
                shadow_hits_in_top3 = sum(1 for horse_num in shadow_picks[:3] if horse_num in actual_top3_set)
                shadow_top2_hits = sum(1 for horse_num in shadow_picks[:2] if horse_num in actual_top3_set)
                if shadow_hits_in_top3 == 3:
                    shadow_stats["gold"] += 1
                if shadow_top2_hits == 2:
                    shadow_stats["good"] += 1
                if shadow_hits_in_top3 >= 2:
                    shadow_stats["min_threshold"] += 1
                if shadow_hits_in_top3 >= 1:
                    shadow_stats["single"] += 1
                if actual_top3 and shadow_picks[0] == actual_top3[0]:
                    shadow_stats["champion"] += 1

        # 賽前跑嗰陣冇賽果，KPI 全部係 0。標明狀態，唔好令人以為成日 0 中；
        # 賽後覆盤會用 eval_metrics 嘅標準標籤覆寫呢個檔（見 unified_reflector_core）。
        summary = {
            "status": "evaluated_against_results" if evaluated_races else "pending_results",
            "scoring_profile": self.scoring_profile,
            "shadow_profile": self.shadow_profile,
            "race_count": len(results),
            "evaluated_race_count": evaluated_races,
            "kpis": kpis,
        }
        if shadow_profile_stats:
            summary["shadow_profiles"] = shadow_profile_stats
        self.summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary

    def _load_meeting_results(self):
        if not self.is_meeting:
            return {}
        result_files = sorted(self.target_path.glob("*全日賽果.json"))
        if not result_files:
            return {}
        try:
            payload = json.loads(result_files[0].read_text(encoding="utf-8"))
        except Exception:
            return {}
        results = {}
        for race_no, race_data in payload.items():
            rows = []
            for row in race_data.get("results", []):
                try:
                    pos = int(row.get("pos"))
                    horse_no = int(row.get("horse_no"))
                except (TypeError, ValueError):
                    continue
                if pos <= 3:
                    rows.append((pos, horse_no))
            rows.sort()
            results[str(race_no)] = [horse_no for _pos, horse_no in rows[:3]]
        return results

    def _build_shadow_profiles(self, engine, result):
        allowed = set(SHADOW_PROFILES)
        shadows = []
        for profile_name in self.shadow_profiles:
            if profile_name not in allowed:
                continue
            shadow = engine.build_shadow_profile(profile_name, base_auto=result)
            if shadow:
                shadows.append(shadow)
        return shadows

    def _finalize_shadow_profiles(self, logic_data):
        allowed = set(SHADOW_PROFILES)
        for profile_name in self.shadow_profiles:
            if profile_name in allowed:
                self._finalize_shadow_profile(logic_data, profile_name)

    def _finalize_shadow_profile(self, logic_data, profile_name):
        horses = logic_data.get("horses", {})
        ranked = []
        for horse_num, horse in horses.items():
            auto = horse.get("python_auto", {})
            shadow = ((auto.get("shadow_profiles") or {}).get(profile_name) or {})
            if not shadow:
                continue
            ranked.append(
                {
                    "horse_number": str(horse_num),
                    "horse_name": horse.get("horse_name", ""),
                    "ability_score": float(shadow.get("ability_score", auto.get("ability_score", 0.0))),
                    "official_ranking_score": float(
                        shadow.get("official_ranking_score", shadow.get("ability_score", auto.get("ability_score", 0.0)))
                    ),
                    "grade": shadow.get("grade", ""),
                    "applied": bool(shadow.get("applied")),
                    "reason": shadow.get("reason", ""),
                }
            )
        if not ranked:
            return
        ranked.sort(
            key=lambda item: (
                -item["official_ranking_score"],
                -item["ability_score"],
                int(item["horse_number"]) if item["horse_number"].isdigit() else 999,
            )
        )
        promoted = []
        for idx, item in enumerate(ranked, start=1):
            horse = horses[item["horse_number"]]
            auto = horse["python_auto"]
            shadow = auto["shadow_profiles"][profile_name]
            base_rank = int(auto.get("rank", 999) or 999)
            shadow["rank"] = idx
            shadow["rank_delta"] = base_rank - idx
            shadow["entered_top4"] = idx <= 4 and base_rank > 4
            item["rank"] = idx
            item["rank_delta"] = shadow["rank_delta"]
            if shadow["entered_top4"] or shadow["rank_delta"] >= 2:
                promoted.append(item)
        logic_data.setdefault("python_auto_shadow_verdicts", {})[profile_name] = {
            "profile": profile_name,
            "ranking": ranked,
            "top4": ranked[:4],
            "promoted": promoted,
        }

    @staticmethod
    def _apply_7d_official_ranking(horses):
        """Make the robust 7D score the sole official ranking signal."""
        autos = {
            str(number): horse.get("python_auto", {})
            for number, horse in horses.items()
            if isinstance(horse.get("python_auto"), dict)
        }
        if not autos:
            return
        ability_rank = _field_percentiles({
            number: float(auto.get("ability_score", 0.0))
            for number, auto in autos.items()
        })
        for number, auto in autos.items():
            auto["ability_percentile"] = round(100.0 * ability_rank[number], 4)
            auto["official_ranking_score"] = round(float(auto.get("ability_score", 0.0)), 6)

        # Counterfactual profiles remain rankable by their own 7D score; no
        # second-stage signal is mixed into either the official or shadow path.
        profile_names = {
            profile
            for auto in autos.values()
            for profile in (auto.get("shadow_profiles") or {})
        }
        for profile in profile_names:
            for number, auto in autos.items():
                shadow = ((auto.get("shadow_profiles") or {}).get(profile) or {})
                if not shadow:
                    continue
                shadow["official_ranking_score"] = round(float(shadow.get("ability_score", 0.0)), 6)

    @staticmethod
    def _apply_overlays(horses):
        """Add each live overlay's raw points (see hkjc_racing_engine.overlays)."""
        for horse in horses.values():
            auto = horse.get("python_auto") or {}
            delta = overlay_registry.applied_total(auto)
            if not delta:
                continue
            ability_raw = round(float(auto.get("ability_score_raw", 60.0)) + delta, 4)
            auto["ability_score_raw"] = ability_raw
            auto["ability_score"] = round(to_display_scale(ability_raw), 2)
            auto["grade"] = compute_grade(auto["ability_score"])

    @staticmethod
    def _apply_mainline_shape_robustness(horses):
        """Winsorize extreme whole-field shape deviations before official ranking."""
        if active_race_shape_robustness_profile() == "legacy_unbounded":
            return
        profile_name = "race_shape_legacy_unbounded"
        eligible = []
        for horse_num, horse in horses.items():
            auto = horse.get("python_auto", {})
            shadow = ((auto.get("shadow_profiles") or {}).get(profile_name) or {})
            matrix = auto.get("matrix_scores") or {}
            try:
                shape = float(matrix.get("race_shape"))
            except (TypeError, ValueError):
                continue
            eligible.append((str(horse_num), auto, shadow, shape))
        if not eligible:
            return
        ordered = sorted(item[3] for item in eligible)
        middle = len(ordered) // 2
        median = (
            ordered[middle]
            if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2.0
        )
        for _horse_num, auto, shadow, shape in eligible:
            cap = RACE_SHAPE_ROBUST_DEVIATION_CAP
            adjusted_shape = median + max(-cap, min(cap, shape - median))
            matrix_scores = dict(auto.get("matrix_scores") or {})
            matrix_scores["race_shape"] = round(adjusted_shape, 2)
            # Debutants are scored on DEBUT_MATRIX_WEIGHTS; using the live weight
            # here inflated their capped score and made the validator refuse the
            # whole race (SCORE-004, 18 archived races, gap = Δweight × cap).
            # Same debut rule as validation.py.
            is_debut = any("debut" in str(code).lower() for code in (auto.get("reason_codes") or []))
            shape_weight = (DEBUT_MATRIX_WEIGHTS if is_debut else MATRIX_WEIGHTS)["race_shape"]
            raw_delta = shape_weight * (adjusted_shape - shape)
            ability_raw = round(float(auto.get("ability_score_raw", 60.0)) + raw_delta, 4)
            ability_score = round(to_display_scale(ability_raw), 2)
            applied = abs(adjusted_shape - shape) > 1e-9
            auto["matrix_scores"] = matrix_scores
            auto["ability_score_raw"] = ability_raw
            auto["ability_score"] = ability_score
            auto["grade"] = compute_grade(ability_score)
            if applied:
                _sync_race_shape_display(auto, matrix_scores["race_shape"], horses[_horse_num])
            auto["race_shape_robustness"] = {
                "profile": "winsor10",
                "applied": applied,
                "meeting_median": round(median, 2),
                "base_race_shape": round(shape, 2),
                "candidate_race_shape": round(adjusted_shape, 2),
                "raw_adjustment": round(raw_delta, 4),
                "cap": cap,
                "evidence_status": "user_accepted_experimental_live",
            }
            # 影子同正式用同一個封頂；只有明確測試「取消封頂」嘅 rollback 對照唔封（審計 #9）。
            for candidate_name, candidate in (auto.get("shadow_profiles") or {}).items():
                if candidate_name != profile_name and isinstance(candidate, dict):
                    _cap_shadow_race_shape(candidate, median, cap, shape, shape_weight)
            for candidate in (auto.get("shadow_profiles") or {}).values():
                try:
                    candidate["ability_delta"] = round(
                        float(candidate.get("ability_score", ability_score)) - ability_score,
                        2,
                    )
                except (TypeError, ValueError):
                    continue
            if shadow:
                shadow["applied"] = applied
                shadow["race_shape_components"] = {
                    "formula": "rollback=unbounded production race-shape",
                    "meeting_median": round(median, 2),
                    "legacy_race_shape": round(shape, 2),
                    "live_race_shape": round(adjusted_shape, 2),
                    "cap": cap,
                    "status": "experimental_live_rollback_comparator",
                }
                shadow["reason"] = (
                    "回退對照：保留未封頂race-shape。"
                    if applied
                    else "回退對照：本駒race-shape在同場中位±10內，兩式相同。"
                )
                shadow["evidence_status"] = "experimental_live_rollback_shadow"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="HKJC Wong Choi Auto Orchestrator")
    parser.add_argument("target", help="Path to Race_X_Logic.json or meeting folder")
    parser.add_argument("--validate-engine", action="store_true", help="Accepted for compatibility; renderer validation runs after writing Markdown")
    parser.add_argument("--scoring-profile", default="mainline", help="Observability label for this scoring run")
    parser.add_argument(
        "--shadow-profile",
        default=",".join(DEFAULT_SHADOW_PROFILES),
        help=(
            "Comma-separated shadow profiles computed without changing mainline ranking "
            "(default: every registered profile in hkjc_racing_engine._shadows.SHADOW_PROFILES)"
        ),
    )
    args = parser.parse_args()

    orchestrator = HKJCAutoOrchestrator(args.target, scoring_profile=args.scoring_profile, shadow_profile=args.shadow_profile)
    orchestrator._validate_engine_requested = args.validate_engine
    raise SystemExit(orchestrator.run())
