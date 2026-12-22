#!/usr/bin/env python3
"""Isolated AU dev-only engine replay exporting TabICL features, labels, and summary.

Reuses the production AU scoring stack (`au_racing_engine`, `au_archive_calibrator`,
`au_auto_orchestrator._build_field_summary`, `corpus_exclusions`) matching
`au_dump_engine_leaves.py` and `_ref/remote_runner.py`.

Safety boundaries:
- Strictly dev-only: every meeting date and `dev_dates.json` entry must be < 2026-11-24
  and present in `dev_dates.json`. Any date >= 2026-11-24 raises immediately.
- Current-race market/odds/SP/result keys are stripped from each in-memory Logic copy
  before preprocessing and scoring. Source files are never modified.
- `features.csv.gz` never contains odds, market, SP, or result columns (enforced by check).
- `labels.csv.gz` contains only `(race_id, horse_no, finish_pos, sp)` from the results CSV.
- Streams one meeting at a time into resumable per-meeting shards, single process.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HOLDOUT_START = "2026-11-24"
MIN_LOADED_RUNNERS = 4
MANIFEST_EXPECTED_RACES = 4213

REPO_ROOT = Path(__file__).resolve().parents[4]
AU_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
SHARED_SCRIPTS = REPO_ROOT / ".agents/skills/shared_racing/scripts"

MEETING_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FORBIDDEN_COL_RE = re.compile(
    r"(^|_)(odds|market|price|sp|bsp|result|results|finish|pos|actual|"
    r"dividend|dividends|margin|profit|roi|pnl|verdict|flucs|opening|closing|"
    r"starting)(_|$)"
)
FACTS_MARKET_LINE_RE = re.compile(
    r"(?im)^(?:WinOdds|PlcOdds|Flucs|SP|Starting Price|BetfairOdds|BSP|Market):.*(?:\n|$)"
)

MARKET_RESULT_KEYS = frozenset({
    "win_odds", "place_odds", "odds", "flucs", "sp", "bsp",
    "starting_price", "opening_odds", "closing_odds",
    "win_price", "place_price", "betfair_odds",
    "market_rank", "market_reference", "odds_history",
    "current_market_line", "current_market_first", "current_market_last",
    "current_market_low", "current_market_trend",
    "latest_official_market_trend",
    "official_market_support_count", "official_market_miss_count",
    "result", "results", "actual_pos", "finish_pos", "official_pos",
    "actual_order", "sp_rank", "dividends", "dividend", "margin",
    "profit", "roi", "pnl",
})

LABEL_COLUMNS = ("race_id", "horse_no", "finish_pos", "sp")


def check_forbidden_feature_columns(columns: list[str] | tuple[str, ...]) -> None:
    """Raise ValueError if any feature column looks like market/odds/SP/result data."""
    bad = [c for c in columns if FORBIDDEN_COL_RE.search(c.lower())]
    if bad:
        raise ValueError(f"Forbidden market/result columns in features: {bad}")


def load_dev_dates(pack_dir: Path) -> set[str]:
    """Load and validate frozen dev dates; refuse any date >= HOLDOUT_START."""
    path = pack_dir / "dev_dates.json"
    if not path.is_file():
        raise FileNotFoundError(f"dev_dates.json not found in pack: {path}")
    dates = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(dates, list) or not dates:
        raise ValueError(f"dev_dates.json must be a non-empty list: {path}")
    out: set[str] = set()
    for d in dates:
        ds = str(d).strip()
        if not ISO_DATE_RE.match(ds):
            raise ValueError(f"Invalid ISO date in dev_dates.json: {d!r}")
        if ds >= HOLDOUT_START:
            raise RuntimeError(f"Holdout date detected in dev_dates.json: {ds}")
        out.add(ds)
    return out


def discover_meeting_dirs(au_root: Path, dev_dates: set[str]) -> list[Path]:
    """List unique meeting dirs under `au_root` and `au_root/Archive`, enforcing dev dates."""
    if not au_root.is_dir():
        raise FileNotFoundError(f"AU dev corpus directory not found: {au_root}")
    found: dict[str, Path] = {}
    roots = [au_root]
    archive = au_root / "Archive"
    if archive.is_dir():
        roots.append(archive)
    for base in roots:
        for entry in sorted(base.iterdir()):
            if not entry.is_dir() or not MEETING_NAME_RE.match(entry.name):
                continue
            day = entry.name[:10]
            if day >= HOLDOUT_START:
                raise RuntimeError(f"Holdout meeting detected: {entry.name}")
            if day not in dev_dates:
                raise ValueError(f"Non-dev meeting detected (not in dev_dates.json): {entry.name}")
            found.setdefault(entry.name, entry)
    return [found[k] for k in sorted(found)]


def configure_isolated_env(corpus_root: Path, au_root: Path, control_root: Path) -> None:
    """Point repo path env vars strictly at the pack before importing engine modules."""
    os.environ["WONGCHOI_DATA_ROOT"] = str(corpus_root)
    os.environ["WONGCHOI_AU_DATA_ROOT"] = str(au_root)
    os.environ["WONGCHOI_CONTROL_STATE_ROOT"] = str(control_root)
    optional_env = {
        "WC_AU_TRAINER_RESIDUAL_TABLE": au_root / "AU_Trainer_Residual.json",
        "WC_AU_PEOPLE_PRIZE_TABLE": au_root / "AU_People_Prize.json",
        "WC_AU_SPEED_REFERENCE": au_root / "AU_Speed_Reference.json",
        "WC_AU_SB_FULLTIME_EVENTS": au_root / "AU_SB_FullTime_Events.json.gz",
        "WC_AU_TIME_BUNDLE": corpus_root / "AU_Racing_Time_Evidence" / "latest.json",
    }
    for key, target in optional_env.items():
        if target.is_file():
            os.environ[key] = str(target)
        else:
            os.environ.pop(key, None)


def strip_current_market_and_results(logic: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Return a sanitized deep copy of `logic` and original stored matrix_scores per horse_no.

    Removes today's market/odds/SP/result keys at logic, race_analysis, horse, and
    horse._data levels without stripping strictly-prior historical form-run fields.
    Also strips top-level market lines from `facts_section`.
    """
    import copy

    cleaned = copy.deepcopy(logic)
    stored_matrix: dict[str, dict[str, Any]] = {}

    for k in list(cleaned.keys()):
        if k.lower() in MARKET_RESULT_KEYS or k == "python_auto_verdict":
            cleaned.pop(k, None)

    ra = cleaned.get("race_analysis")
    if isinstance(ra, dict):
        for k in list(ra.keys()):
            if k.lower() in MARKET_RESULT_KEYS:
                ra.pop(k, None)

    horses = cleaned.get("horses")
    if isinstance(horses, dict):
        for hnum, horse in horses.items():
            if not isinstance(horse, dict):
                continue
            pa = horse.pop("python_auto", None)
            if isinstance(pa, dict) and isinstance(pa.get("matrix_scores"), dict):
                stored_matrix[str(hnum)] = dict(pa["matrix_scores"])
            for k in list(horse.keys()):
                if k.lower() in MARKET_RESULT_KEYS:
                    horse.pop(k, None)
            data = horse.get("_data")
            if isinstance(data, dict):
                for k in list(data.keys()):
                    if k.lower() in MARKET_RESULT_KEYS:
                        data.pop(k, None)
                fs = data.get("facts_section")
                if isinstance(fs, str) and fs:
                    data["facts_section"] = FACTS_MARKET_LINE_RE.sub("", fs)

    return cleaned, stored_matrix


def parse_distance_m(value: Any) -> int | None:
    if value is None:
        return None
    m = re.search(r"\d{3,4}", str(value))
    return int(m.group(0)) if m else None


def _num_or_blank(value: Any, ndigits: int = 6) -> float | str:
    if value is None or isinstance(value, bool):
        return ""
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(fv):
        return ""
    return round(fv, ndigits)


def feature_columns(matrix_keys: tuple[str, ...], feature_keys: tuple[str, ...]) -> list[str]:
    cols = [
        "race_id",
        "date",
        "horse_no",
        "horse",
        "ability",
        *[f"m_{k}" for k in matrix_keys],
        *[f"f_{k}" for k in feature_keys],
        "barrier",
        "weight_kg",
        "distance_m",
        "field_size",
    ]
    check_forbidden_feature_columns(cols)
    return cols


def check_results_csv_no_holdout(results_csv: Path) -> int:
    """Verify results CSV has no rows with Date >= HOLDOUT_START; return total row count."""
    count = 0
    with results_csv.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            count += 1
            d = str(row.get("Date") or "").strip()
            if d and d >= HOLDOUT_START:
                raise RuntimeError(f"Holdout date detected in results CSV {results_csv.name}: {d}")
    return count


def _load_exclusions(path: Path | None = None) -> dict[str, dict]:
    if str(SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_SCRIPTS))
    from corpus_exclusions import load_exclusions

    return load_exclusions("au", path=path)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _atomic_write_gzip_csv(path: Path, cols: list[str] | tuple[str, ...], rows: list[dict[str, Any]]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for row in rows:
            w.writerow(row)
    tmp.replace(path)


def _update_matrix_consistency(
    stats: dict[str, dict[str, float]],
    matrix_keys: tuple[str, ...],
    replayed_ms: dict[str, Any],
    stored_ms: dict[str, Any],
    canonicalize_fn,
) -> None:
    if not stored_ms:
        return
    orig = canonicalize_fn(stored_ms)
    for k in matrix_keys:
        rv = replayed_ms.get(k)
        ov = orig.get(k)
        if rv is None or ov is None:
            continue
        try:
            diff = abs(float(rv) - float(ov))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(diff):
            continue
        s = stats.setdefault(k, {"compared": 0, "exact_001": 0, "within_1": 0, "abs_diff_sum": 0.0, "max_abs_diff": 0.0})
        s["compared"] += 1
        if diff <= 0.01:
            s["exact_001"] += 1
        if diff <= 1.0:
            s["within_1"] += 1
        s["abs_diff_sum"] += diff
        if diff > s["max_abs_diff"]:
            s["max_abs_diff"] = diff


def replay_meeting(
    meeting_dir: Path,
    *,
    dev_dates: set[str],
    exclusions: dict[str, dict],
    results: dict,
    feat_cols: list[str],
    matrix_keys: tuple[str, ...],
    feature_keys: tuple[str, ...],
    deps: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Replay one meeting directory into feature rows, label rows, and shard stats."""
    dropped: Counter[str] = Counter()
    matrix_stats: dict[str, dict[str, float]] = {}
    stats: dict[str, Any] = {
        "meeting": meeting_dir.name,
        "date": meeting_dir.name[:10],
        "excluded": False,
        "races_logic_seen": 0,
        "races_kept": 0,
        "races_dropped": 0,
        "runners_kept": 0,
        "unmatched_horses": 0,
        "dropped_reasons": {},
        "matrix_stats": matrix_stats,
        "own_l600_refreshed": 0,
        "prize_backfilled": 0,
        "pf_ok": 0,
        "sp_present": 0,
    }

    if meeting_dir.name in exclusions:
        stats["excluded"] = True
        dropped["excluded_meeting"] += 1
        stats["dropped_reasons"] = dict(dropped)
        return [], [], stats

    parse_int = deps["parse_int"]
    parse_float = deps["parse_float"]
    detect_meeting_date = deps["detect_meeting_date"]
    detect_meeting_track = deps["detect_meeting_track"]
    choose_track_rows = deps["choose_track_rows"]
    get_true_horse_name = deps["get_true_horse_name"]
    normalize_horse_name = deps["normalize_horse_name"]
    canonicalize_matrix_scores = deps["canonicalize_matrix_scores"]
    build_field_summary = deps["build_field_summary"]
    RacingEngine = deps["RacingEngine"]
    backfill_pf_metrics = deps["backfill_pf_metrics"]
    refresh_pf_own_l600 = deps["refresh_pf_own_l600"]
    backfill_prize_column = deps["backfill_prize_column"]
    refresh_career_starts = deps["refresh_career_starts"]
    refresh_form_quality = deps["refresh_form_quality"]
    refresh_trial_runs = deps["refresh_trial_runs"]
    fts_prepare_field = deps["fts_prepare_field"]
    wts_prepare_field = deps["wts_prepare_field"]
    s2_prepare_field = deps["s2_prepare_field"]

    logic_files = sorted(
        meeting_dir.glob("Race_*_Logic.json"),
        key=lambda p: parse_int(p.stem.split("_")[1], 999),
    )
    if not logic_files:
        dropped["no_logic_files"] += 1
        stats["dropped_reasons"] = dict(dropped)
        return [], [], stats

    sample = json.loads(logic_files[0].read_text(encoding="utf-8"))
    date = detect_meeting_date(meeting_dir)
    if date and date >= HOLDOUT_START:
        raise RuntimeError(f"Holdout meeting date detected: {meeting_dir.name} ({date})")
    if not date or date not in dev_dates:
        dropped["missing_or_nondev_date"] += 1
        stats["races_logic_seen"] = len(logic_files)
        stats["races_dropped"] = len(logic_files)
        stats["dropped_reasons"] = dict(dropped)
        return [], [], stats
    track = detect_meeting_track(meeting_dir, sample)
    if not track:
        dropped["missing_track"] += 1
        stats["races_logic_seen"] = len(logic_files)
        stats["races_dropped"] = len(logic_files)
        stats["dropped_reasons"] = dict(dropped)
        return [], [], stats

    feat_rows: list[dict[str, Any]] = []
    label_rows: list[dict[str, Any]] = []

    for logic_path in logic_files:
        stats["races_logic_seen"] += 1
        raw_logic = json.loads(logic_path.read_text(encoding="utf-8"))
        raw_ra_date = str((raw_logic.get("race_analysis") or {}).get("date") or "").strip()
        if raw_ra_date and raw_ra_date >= HOLDOUT_START:
            raise RuntimeError(f"Holdout date inside Logic.json: {logic_path.name} ({raw_ra_date})")

        logic, stored_matrix_map = strip_current_market_and_results(raw_logic)
        race_analysis = logic.setdefault("race_analysis", {})
        race_no = parse_int(race_analysis.get("race_number")) or parse_int(logic_path.stem.split("_")[1])
        if not race_no:
            dropped["race_missing_number"] += 1
            stats["races_dropped"] += 1
            continue

        rows = choose_track_rows(results.get((date, race_no), []), track)
        if not rows:
            dropped["race_no_valid_results"] += 1
            stats["races_dropped"] += 1
            continue

        lookup = {normalize_horse_name(r["horse_slug"]): r for r in rows}
        horses = logic.get("horses") or {}
        if not isinstance(horses, dict) or not horses:
            dropped["race_no_horses"] += 1
            stats["races_dropped"] += 1
            continue

        facts_path = meeting_dir / f"{date[5:]} Race {race_no} Facts.md"
        if backfill_pf_metrics is not None:
            try:
                backfill_pf_metrics(logic, facts_path)
            except Exception:
                pass
        if refresh_pf_own_l600 is not None:
            try:
                stats["own_l600_refreshed"] += int(refresh_pf_own_l600(logic, facts_path) or 0)
            except Exception:
                pass
        try:
            stats["prize_backfilled"] += int(backfill_prize_column(logic, meeting_dir, race_no, date) or 0)
        except Exception:
            pass
        refresh_career_starts(logic)
        refresh_form_quality(logic, facts_path)
        refresh_trial_runs(logic, facts_path)
        fts_prepare_field(logic, facts_path)

        ctx = dict(race_analysis)
        ctx["date"] = date
        ctx["field_summary"] = build_field_summary(horses)
        ctx["field_horse_names"] = [
            h.get("horse_name") for h in horses.values()
            if isinstance(h, dict) and h.get("horse_name")
        ]
        ctx["field_trainers"] = [
            h.get("trainer") for h in horses.values()
            if isinstance(h, dict) and h.get("trainer")
        ]
        ctx["field_jockeys"] = [
            h.get("jockey") for h in horses.values()
            if isinstance(h, dict) and h.get("jockey")
        ]
        ctx["field_speeds"] = wts_prepare_field(logic, meeting_dir, int(race_no), date)
        s2_prepare_field(logic, meeting_dir, int(race_no), date, ctx.get("distance"), ctx.get("going"))

        distance_m = parse_distance_m(ctx.get("distance"))
        field_size = len(horses)
        race_id = f"{date}|{meeting_dir.name}|{race_no}"

        race_feats: list[dict[str, Any]] = []
        race_labels: list[dict[str, Any]] = []
        seen_hnums: set[int] = set()
        race_matrix_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        race_pf_ok = 0

        for hnum, horse in horses.items():
            if not isinstance(horse, dict):
                continue
            horse_name = get_true_horse_name(horse)
            res_row = lookup.get(normalize_horse_name(horse_name))
            if not res_row:
                stats["unmatched_horses"] += 1
                continue
            parsed_hnum = parse_int(hnum)
            if parsed_hnum is None or parsed_hnum in seen_hnums:
                stats["unmatched_horses"] += 1
                continue
            seen_hnums.add(parsed_hnum)

            hd = dict(horse)
            hd.setdefault("horse_number", hnum)
            facts = (hd.get("_data") or {}).get("facts_section", "")
            eng = RacingEngine(
                hd,
                ctx,
                facts_section=facts,
                facts_path=str(meeting_dir / f"{date}_dummy.md"),
            )
            res = eng.analyze_horse()
            fs = res.get("feature_scores") or {}
            ms = res.get("matrix_scores") or {}
            if (res.get("pace_perf_detail") or {}).get("pace", {}).get("state") == "ok":
                race_pf_ok += 1

            frow: dict[str, Any] = {
                "race_id": race_id,
                "date": date,
                "horse_no": parsed_hnum,
                "horse": horse_name,
                "ability": _num_or_blank(res.get("ability_score"), 6),
                "barrier": _num_or_blank(parse_float(hd.get("barrier")), 2),
                "weight_kg": _num_or_blank(parse_float(hd.get("weight")), 2),
                "distance_m": "" if distance_m is None else distance_m,
                "field_size": field_size,
            }
            for k in matrix_keys:
                frow[f"m_{k}"] = _num_or_blank(ms.get(k), 6)
            for k in feature_keys:
                # Preserve legitimate 0.0 scores; keep missing values blank (never `or`).
                frow[f"f_{k}"] = _num_or_blank(fs.get(k), 6)

            pos = int(res_row["pos"])
            sp_val = res_row.get("sp")
            sp_clean: float | str = ""
            if sp_val is not None:
                try:
                    spf = float(sp_val)
                    if math.isfinite(spf) and spf > 1.0:
                        sp_clean = round(spf, 4)
                except (TypeError, ValueError):
                    sp_clean = ""

            race_feats.append(frow)
            race_labels.append({
                "race_id": race_id,
                "horse_no": parsed_hnum,
                "finish_pos": pos,
                "sp": sp_clean,
            })
            orig_ms = stored_matrix_map.get(str(hnum))
            if orig_ms:
                race_matrix_pairs.append((ms, orig_ms))

        if len(race_feats) < MIN_LOADED_RUNNERS:
            dropped["race_matched_runners_lt_4"] += 1
            stats["races_dropped"] += 1
            continue

        positions = [int(r["finish_pos"]) for r in race_labels]
        if 1 not in positions or sum(p <= 3 for p in positions) < 3:
            dropped["race_missing_winner_or_top3_after_match"] += 1
            stats["races_dropped"] += 1
            continue

        order = sorted(range(len(race_feats)), key=lambda i: int(race_feats[i]["horse_no"]))
        for i in order:
            feat_rows.append(race_feats[i])
            label_rows.append(race_labels[i])
            if race_labels[i]["sp"] != "":
                stats["sp_present"] += 1
        for ms, orig_ms in race_matrix_pairs:
            _update_matrix_consistency(matrix_stats, matrix_keys, ms, orig_ms, canonicalize_matrix_scores)

        stats["races_kept"] += 1
        stats["runners_kept"] += len(race_feats)
        stats["pf_ok"] += race_pf_ok

    stats["dropped_reasons"] = dict(dropped)
    return feat_rows, label_rows, stats


def _import_engine_deps():
    for p in (REPO_ROOT, AU_SCRIPTS, SHARED_SCRIPTS):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import au_archive_calibrator as cal
    from au_auto_orchestrator import _build_field_summary
    from au_racing_engine.data_prep import refresh_career_starts
    from au_racing_engine.engine_core import (
        RacingEngine,
        backfill_pf_metrics,
        backfill_prize_column,
        refresh_form_quality,
        refresh_pf_own_l600,
        refresh_trial_runs,
    )
    from au_racing_engine import full_time_speed as _fts
    from au_racing_engine import sb_full_time as _s2
    from au_racing_engine import winning_time_speed as _wts
    from au_racing_engine.matrix_mapper import MATRIX_KEYS, canonicalize_matrix_scores
    from au_racing_engine.scoring import FEATURE_KEYS

    return {
        "cal": cal,
        "parse_int": cal.parse_int,
        "parse_float": cal.parse_float,
        "detect_meeting_date": cal.detect_meeting_date,
        "detect_meeting_track": cal.detect_meeting_track,
        "choose_track_rows": cal.choose_track_rows,
        "get_true_horse_name": cal.get_true_horse_name,
        "normalize_horse_name": cal.normalize_horse_name,
        "canonicalize_matrix_scores": canonicalize_matrix_scores,
        "build_field_summary": _build_field_summary,
        "RacingEngine": RacingEngine,
        "backfill_pf_metrics": backfill_pf_metrics,
        "refresh_pf_own_l600": refresh_pf_own_l600,
        "backfill_prize_column": backfill_prize_column,
        "refresh_career_starts": refresh_career_starts,
        "refresh_form_quality": refresh_form_quality,
        "refresh_trial_runs": refresh_trial_runs,
        "fts_prepare_field": _fts.prepare_field,
        "wts_prepare_field": _wts.prepare_field,
        "s2_prepare_field": _s2.prepare_field,
        "matrix_keys": tuple(MATRIX_KEYS),
        "feature_keys": tuple(FEATURE_KEYS),
    }


def _merge_shards(
    selected_meetings: list[Path],
    shard_dir: Path,
    out_dir: Path,
    feat_cols: list[str],
    matrix_keys: tuple[str, ...],
    *,
    dev_dates: set[str],
    meetings_total: int,
    limit_meetings: int | None,
    results_csv_name: str,
    resumed_count: int,
) -> dict[str, Any]:
    check_forbidden_feature_columns(feat_cols)
    feat_out = out_dir / "features.csv.gz"
    label_out = out_dir / "labels.csv.gz"
    feat_tmp = feat_out.with_suffix(".gz.tmp")
    label_tmp = label_out.with_suffix(".gz.tmp")

    dropped: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    daily_races: Counter[str] = Counter()
    matrix_agg: dict[str, dict[str, float]] = defaultdict(
        lambda: {"compared": 0, "exact_001": 0, "within_1": 0, "abs_diff_sum": 0.0, "max_abs_diff": 0.0}
    )

    races_logic_seen = races_kept = races_dropped = runners_kept = 0
    meetings_excluded = unmatched_horses = pf_ok = sp_present = 0
    own_l600_refreshed = prize_backfilled = 0

    with gzip.open(feat_tmp, "wt", encoding="utf-8", newline="") as ff, \
            gzip.open(label_tmp, "wt", encoding="utf-8", newline="") as lf:
        fw = csv.DictWriter(ff, fieldnames=feat_cols)
        lw = csv.DictWriter(lf, fieldnames=LABEL_COLUMNS)
        fw.writeheader()
        lw.writeheader()

        for meeting in selected_meetings:
            done_path = shard_dir / f"{meeting.name}.done.json"
            shard_feat = shard_dir / f"{meeting.name}.features.csv.gz"
            shard_label = shard_dir / f"{meeting.name}.labels.csv.gz"
            st = json.loads(done_path.read_text(encoding="utf-8"))

            if st.get("excluded"):
                meetings_excluded += 1
            races_logic_seen += int(st.get("races_logic_seen", 0))
            races_kept += int(st.get("races_kept", 0))
            races_dropped += int(st.get("races_dropped", 0))
            runners_kept += int(st.get("runners_kept", 0))
            unmatched_horses += int(st.get("unmatched_horses", 0))
            pf_ok += int(st.get("pf_ok", 0))
            sp_present += int(st.get("sp_present", 0))
            own_l600_refreshed += int(st.get("own_l600_refreshed", 0))
            prize_backfilled += int(st.get("prize_backfilled", 0))
            for k, v in (st.get("dropped_reasons") or {}).items():
                dropped[k] += int(v)
            for k, s in (st.get("matrix_stats") or {}).items():
                a = matrix_agg[k]
                a["compared"] += int(s.get("compared", 0))
                a["exact_001"] += int(s.get("exact_001", 0))
                a["within_1"] += int(s.get("within_1", 0))
                a["abs_diff_sum"] += float(s.get("abs_diff_sum", 0.0))
                a["max_abs_diff"] = max(a["max_abs_diff"], float(s.get("max_abs_diff", 0.0)))

            if int(st.get("runners_kept", 0)) == 0:
                continue

            seen_races_here: set[tuple[str, str]] = set()
            with gzip.open(shard_feat, "rt", encoding="utf-8", newline="") as sf:
                for row in csv.DictReader(sf):
                    fw.writerow(row)
                    for col in feat_cols:
                        if row.get(col) in (None, ""):
                            missing[col] += 1
                    rid = row["race_id"]
                    day = row["date"]
                    if day >= HOLDOUT_START or day not in dev_dates:
                        raise RuntimeError(f"Non-dev date in shard output: {meeting.name} ({day})")
                    seen_races_here.add((day, rid))
            for day, _rid in seen_races_here:
                daily_races[day] += 1

            with gzip.open(shard_label, "rt", encoding="utf-8", newline="") as sl:
                for row in csv.DictReader(sl):
                    lw.writerow(row)

    feat_tmp.replace(feat_out)
    label_tmp.replace(label_out)

    consistency = {}
    for k in matrix_keys:
        a = matrix_agg.get(k)
        if not a or a["compared"] == 0:
            consistency[k] = {"compared": 0, "exact_001_rate": None, "within_1_rate": None,
                              "mean_abs_diff": None, "max_abs_diff": None}
        else:
            n = int(a["compared"])
            consistency[k] = {
                "compared": n,
                "exact_001_rate": round(a["exact_001"] / n, 4),
                "within_1_rate": round(a["within_1"] / n, 4),
                "mean_abs_diff": round(a["abs_diff_sum"] / n, 4),
                "max_abs_diff": round(a["max_abs_diff"], 4),
            }

    denom = max(1, runners_kept)
    summary = {
        "schema": "au-tabicl-replay-summary/v1",
        "holdout_start": HOLDOUT_START,
        "dev_dates_count": len(dev_dates),
        "days_present": len(daily_races),
        "first_date": min(daily_races) if daily_races else None,
        "last_date": max(daily_races) if daily_races else None,
        "limit_meetings": limit_meetings,
        "meetings_total_in_corpus": meetings_total,
        "meetings_selected": len(selected_meetings),
        "meetings_resumed": resumed_count,
        "meetings_excluded": meetings_excluded,
        "races_logic_seen": races_logic_seen,
        "races_kept": races_kept,
        "races_dropped": races_dropped,
        "runners_kept": runners_kept,
        "unmatched_horses": unmatched_horses,
        "sp_coverage_runners": round(sp_present / denom, 4) if runners_kept else 0.0,
        "pace_figure_ok_rate": round(pf_ok / denom, 4) if runners_kept else 0.0,
        "own_l600_refreshed_runners": own_l600_refreshed,
        "prize_backfilled_rows": prize_backfilled,
        "reconciliation": {
            "manifest_expected_races": MANIFEST_EXPECTED_RACES,
            "diff_vs_manifest": races_kept - MANIFEST_EXPECTED_RACES if limit_meetings is None else None,
            "note": (
                "Full replay diff = races_kept - 4213."
                if limit_meetings is None
                else "Partial replay (--limit-meetings set); compare to 4213 only on full run."
            ),
        },
        "dropped_reasons": dict(sorted(dropped.items())),
        "missing_rate": {c: round(missing[c] / denom, 6) if runners_kept else 0.0 for c in feat_cols},
        "matrix_replay_consistency": consistency,
        "feature_columns": feat_cols,
        "label_columns": list(LABEL_COLUMNS),
        "forbidden_check_passed": True,
        "results_csv_name": results_csv_name,
        "daily_races": dict(sorted(daily_races.items())),
        "pit_caveat": (
            "In-memory stripping removes current market/odds/SP/result keys from Logic.json "
            "before engine replay, and au_corpus_exclusions.json meetings are excluded. "
            "This does NOT independently prove the pre-race capture timestamp of historical files."
        ),
    }
    _atomic_write_text(out_dir / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pack", required=True, help="Path to AU dev pack (contains dev_dates.json and corpus/au_dev_racing)")
    ap.add_argument("--out", required=True, help="Output directory for features.csv.gz, labels.csv.gz, summary.json")
    ap.add_argument("--limit-meetings", type=int, default=None, help="Optional cap on number of meetings to replay")
    ap.add_argument("--exclusions", default=None, help="Optional override path to au_corpus_exclusions.json")
    args = ap.parse_args(argv)

    if args.limit_meetings is not None and args.limit_meetings <= 0:
        ap.error("--limit-meetings must be positive")

    pack_dir = Path(args.pack).resolve()
    out_dir = Path(args.out).resolve()
    corpus_root = pack_dir / "corpus"
    au_root = corpus_root / "au_dev_racing"
    shard_dir = out_dir / "_shards"
    control_root = out_dir / "_wc_control"
    out_dir.mkdir(parents=True, exist_ok=True)
    shard_dir.mkdir(parents=True, exist_ok=True)

    dev_dates = load_dev_dates(pack_dir)
    all_meetings = discover_meeting_dirs(au_root, dev_dates)
    if not all_meetings:
        raise RuntimeError(f"No dev meetings found in {au_root}")
    selected_meetings = all_meetings[:args.limit_meetings] if args.limit_meetings else all_meetings

    configure_isolated_env(corpus_root, au_root, control_root)
    deps = _import_engine_deps()
    cal = deps["cal"]
    matrix_keys = deps["matrix_keys"]
    feature_keys = deps["feature_keys"]
    feat_cols = feature_columns(matrix_keys, feature_keys)

    results_csv = Path(cal.HISTORICAL_RESULTS_CSV)
    if not results_csv.is_file():
        raise FileNotFoundError(f"AU historical results CSV not found inside pack: {results_csv}")
    check_results_csv_no_holdout(results_csv)
    results = cal.load_historical_results(results_csv)
    exclusions = _load_exclusions(Path(args.exclusions) if args.exclusions else None)

    resumed = 0
    for idx, meeting in enumerate(selected_meetings, 1):
        done_path = shard_dir / f"{meeting.name}.done.json"
        shard_feat = shard_dir / f"{meeting.name}.features.csv.gz"
        shard_label = shard_dir / f"{meeting.name}.labels.csv.gz"
        if done_path.is_file() and shard_feat.is_file() and shard_label.is_file():
            resumed += 1
            continue
        frows, lrows, stats = replay_meeting(
            meeting,
            dev_dates=dev_dates,
            exclusions=exclusions,
            results=results,
            feat_cols=feat_cols,
            matrix_keys=matrix_keys,
            feature_keys=feature_keys,
            deps=deps,
        )
        _atomic_write_gzip_csv(shard_feat, feat_cols, frows)
        _atomic_write_gzip_csv(shard_label, LABEL_COLUMNS, lrows)
        _atomic_write_text(done_path, json.dumps(stats, ensure_ascii=False))
        if idx % 25 == 0 or idx == len(selected_meetings):
            print(f"[{idx}/{len(selected_meetings)}] {meeting.name}: kept={stats['races_kept']} dropped={stats['races_dropped']}", flush=True)

    summary = _merge_shards(
        selected_meetings,
        shard_dir,
        out_dir,
        feat_cols,
        matrix_keys,
        dev_dates=dev_dates,
        meetings_total=len(all_meetings),
        limit_meetings=args.limit_meetings,
        results_csv_name=results_csv.name,
        resumed_count=resumed,
    )
    print(json.dumps({
        "meetings_selected": summary["meetings_selected"],
        "meetings_resumed": summary["meetings_resumed"],
        "meetings_excluded": summary["meetings_excluded"],
        "races_kept": summary["races_kept"],
        "races_dropped": summary["races_dropped"],
        "runners_kept": summary["runners_kept"],
        "days_present": summary["days_present"],
        "diff_vs_manifest": summary["reconciliation"]["diff_vs_manifest"],
        "dropped_reasons": summary["dropped_reasons"],
    }, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
