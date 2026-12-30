#!/usr/bin/env python3
"""AU / HKJC dev-only replay pack, Colab job builder, fetcher, and 1e-9 comparator.

Dev/holdout boundaries come directly from the repo's authoritative evaluators:
- AU: clean corpus (>= 2026-08-05) partitioned by `au_eval.date_partitions()`
  (final 15% of unique dates are holdout and never uploaded).
- HKJC: contract dev seasons (`hkjc_replay_compare_v5.WIN["dev"]`,
  2020-09-01..2024-07-31; holdout 2024/25+ and forward holdout 2026-10-11+
  are never uploaded).

Subcommands:
  pack       Build a dev-only corpus pack with per-file holdout verification.
  build-job  Create a self-contained Colab job folder + runnable CLI command.
  fetch      Download a Colab replay artifact via `colab download` and verify dev-only.
  compare    Verify 1e-9 row-by-row parity on dev dates and/or report dev-only ruler.
  run        End-to-end: pack -> build-job --run -> optional dev parity & ruler check.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import fnmatch
import gzip
import hashlib
import json
import math
import os
import tempfile
import uuid
import re
import shlex
import shutil
import stat
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
AU_AUTO_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
HKJC_REFLECTOR_SCRIPTS = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing"
SHARED_RACING_SCRIPTS = SHARED_RACING / "scripts"

for _p in (SCRIPT_DIR, REPO_ROOT, SHARED_RACING, SHARED_RACING_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import colab_job  # noqa: E402

AU_CLEAN_SINCE = "2026-08-05"
AU_MIN_LOADED_RUNNERS = 4
HKJC_DEFAULT_REPLAY_ROOT = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all")
HKJC_DEFAULT_HORSES_ARCHIVE = Path(
    "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/horses.jsonl.gz"
)
HKJC_HOLDOUT_START = "2024-08-01"
HKJC_FORWARD_HOLDOUT_START = "2026-10-11"
DEFAULT_TOLERANCE = 1e-9

_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
_DMY_SLASH_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_EXTRA_DATE_KEYS = frozenset({"first_seen", "as_of", "target_date", "run_date", "racedate"})

AU_MEETING_FILE_PATTERNS = (
    "Race_*_Logic.json",
    "*Formguide*.md",
    "*Racecard*.md",
    "*Facts*.md",
    "Meeting_Summary.md",
    "_Meeting_Intelligence_Package.md",
)

HKJC_MEETING_FILE_PATTERNS = (
    "Race_*_Logic.json",
    "*全日賽果.json",
    "*排位表.md",
    "*賽績.md",
    "*Facts.md",
)

AU_REPO_BUNDLE = (
    "wongchoi_paths.py",
    ".agents/skills/shared_racing/eval_metrics.py",
    ".agents/skills/shared_racing/model_evaluation_decision.py",
    ".agents/skills/shared_racing/scripts/corpus_paths.py",
    ".agents/skills/shared_racing/scripts/corpus_exclusions.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_dump_engine_leaves.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_archive_calibrator.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_auto_orchestrator.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_result_identity.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_eval.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_logloss_ruler.py",
    ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine",
    ".agents/skills/au_racing/au_wong_choi_auto/resources/AU_Jockey_Trainer_Combo_Stats.csv",
    ".agents/skills/au_racing/au_wong_choi_auto/resources/AU_Jockey_Ratings.csv",
    ".agents/skills/au_racing/au_wong_choi_auto/resources/AU_Trainer_Ratings.csv",
    ".agents/skills/au_racing/au_wong_choi_auto/resources/au_track_geometry.json",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_caulfield.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_doomben.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_eagle_farm.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_flemington.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_moonee_valley.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_provincial.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_randwick.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_rosehill.md",
    ".agents/skills/au_racing/au_horse_analyst/resources/04b_track_warwick_farm.md",
)

HKJC_REPO_BUNDLE = (
    "wongchoi_paths.py",
    ".agents/scripts/build_comprehensive_stats.py",
    ".agents/scripts/hkjc_formline_dedupe.py",
    ".agents/scripts/hkjc_frozen_enrichment.py",
    ".agents/scripts/hkjc_enrichment_cache.py",
    ".agents/scripts/scrape_hkjc_horse_profile.py",
    ".agents/skills/shared_racing/scripts/corpus_exclusions.py",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_result_position.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_foreign_identity.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_same_course_times.py",
    ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts/extract_trackwork.py",
    ".agents/scripts/hkjc_standard_times.json",
    ".agents/scripts/hkjc_reference_sectionals.json",
    ".agents/skills/shared_racing/eval_metrics.py",
    ".agents/skills/shared_racing/model_evaluation_decision.py",
    ".agents/skills/shared_racing/scripts/corpus_paths.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/engine_fingerprint.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_eval_harness.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_replay_eval.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_replay_pit.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_replay_profile.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/pit_backtest.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/pit_sources.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/rescore_backtest.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_official_injury.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/resources",
)


class HoldoutLeakError(ValueError):
    """Raised whenever any holdout date, file, or row enters a dev replay pack or dump."""


def _import_au_eval():
    if str(AU_AUTO_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(AU_AUTO_SCRIPTS))
    import au_eval  # noqa: PLC0415

    return au_eval


def _import_au_logloss_ruler():
    if str(AU_AUTO_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(AU_AUTO_SCRIPTS))
    import au_logloss_ruler  # noqa: PLC0415

    return au_logloss_ruler


def _import_market_ruler():
    if str(SHARED_RACING_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_RACING_SCRIPTS))
    import market_ruler  # noqa: PLC0415

    return market_ruler


def _import_hkjc_v5():
    if str(HKJC_REFLECTOR_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(HKJC_REFLECTOR_SCRIPTS))
    import hkjc_replay_compare_v5  # noqa: PLC0415

    return hkjc_replay_compare_v5


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_iso_day(value: Any) -> dt.date | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    dmy = _DMY_SLASH_RE.match(text)
    if dmy:
        try:
            return dt.date(int(dmy.group(3)), int(dmy.group(2)), int(dmy.group(1)))
        except ValueError:
            return None
    return colab_job._parse_date(text)


def _is_blocked_path(path: Path) -> bool:
    low = str(path).lower()
    return any(term in low for term in colab_job.BLOCKED)


# ---------------------------------------------------------------- partitions

def au_dev_partition(
    au_root: Path | str | None = None,
    *,
    from_dump: Path | str | None = None,
    clean_since: str = AU_CLEAN_SINCE,
) -> dict[str, Any]:
    """Compute AU dev/holdout split strictly via `au_eval.date_partitions()`.

    Never hand-codes cutoff dates or reimplements the 15% holdout calculation.
    """
    au_eval = _import_au_eval()
    if from_dump is not None:
        raw_races = json.loads(Path(from_dump).read_text(encoding="utf-8"))["races"]
        clean_races = [
            {"date": str(r.get("date") or ""), "meeting": r.get("meeting", ""), "race": r.get("race")}
            for r in raw_races
            if isinstance(r, dict) and str(r.get("date") or "") >= clean_since
        ]
    else:
        if str(AU_AUTO_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(AU_AUTO_SCRIPTS))
        import wongchoi_paths  # noqa: PLC0415
        import corpus_paths  # noqa: PLC0415
        import au_archive_calibrator as cal  # noqa: PLC0415

        root = Path(au_root) if au_root is not None else Path(wongchoi_paths.AU_RACING)
        results_csv = wongchoi_paths.au_historical_results_csv(root)
        if not results_csv.is_file():
            raise FileNotFoundError(f"AU historical results CSV missing: {results_csv}")
        results = cal.load_historical_results(results_csv)
        clean_races = []
        for meeting_dir in sorted(corpus_paths.meeting_dirs(root)):
            day = cal.detect_meeting_date(meeting_dir)
            if not day or day < clean_since:
                continue
            logic_files = sorted(
                meeting_dir.glob("Race_*_Logic.json"),
                key=lambda p: cal.parse_int(p.stem.split("_")[1], 999),
            )
            if not logic_files:
                continue
            sample = json.loads(logic_files[0].read_text(encoding="utf-8"))
            track = cal.detect_meeting_track(meeting_dir, sample)
            if not track:
                continue
            for logic_path in logic_files:
                logic = json.loads(logic_path.read_text(encoding="utf-8"))
                race_analysis = logic.get("race_analysis") or {}
                race_no = (
                    cal.parse_int(race_analysis.get("race_number"))
                    or cal.parse_int(logic_path.stem.split("_")[1])
                )
                rows = cal.choose_track_rows(results.get((day, race_no), []), track)
                if not rows:
                    continue
                lookup = {cal.normalize_horse_name(r["horse_slug"]): r for r in rows}
                matched = sum(
                    1
                    for horse in (logic.get("horses") or {}).values()
                    if isinstance(horse, dict)
                    and cal.normalize_horse_name(cal.get_true_horse_name(horse)) in lookup
                )
                if matched >= AU_MIN_LOADED_RUNNERS:
                    clean_races.append({"date": day, "meeting": meeting_dir.name, "race": race_no})

    clean_races.sort(key=lambda r: (r["date"], str(r.get("meeting", "")), int(r.get("race") or 0)))
    unique_dates = sorted({r["date"] for r in clean_races if r.get("date")})
    if len(unique_dates) < 2:
        raise ValueError(
            f"Need at least 2 unique AU clean dates (>= {clean_since}) to partition dev/holdout; "
            f"found {len(unique_dates)}"
        )
    dev_idx, holdout_idx = au_eval.date_partitions(clean_races)
    dev_dates = sorted({clean_races[i]["date"] for i in dev_idx})
    holdout_dates = sorted({clean_races[i]["date"] for i in holdout_idx})
    if not dev_dates or not holdout_dates:
        raise ValueError("date_partitions() returned an empty dev or holdout partition")
    if set(dev_dates) & set(holdout_dates):
        raise HoldoutLeakError("dev and holdout date sets overlap")
    if max(dev_dates) >= min(holdout_dates):
        raise HoldoutLeakError(
            f"AU dev_end ({max(dev_dates)}) is not strictly before holdout_start ({min(holdout_dates)})"
        )
    return {
        "platform": "au",
        "clean_since": clean_since,
        "dev_dates": dev_dates,
        "holdout_dates": holdout_dates,
        "dev_start": dev_dates[0],
        "dev_end": dev_dates[-1],
        "holdout_start": holdout_dates[0],
        "total_clean_races": len(clean_races),
        "dev_races": len(dev_idx),
        "holdout_races": len(holdout_idx),
    }


def hkjc_dev_partition(meeting_root: Path | str | None = None) -> dict[str, Any]:
    """Return HKJC dev/holdout partition from `hkjc_replay_compare_v5.WIN`."""
    v5 = _import_hkjc_v5()
    dev_start, dev_end = v5.WIN["dev"]
    holdout_lo, holdout_hi = v5.WIN["holdout"]
    holdout_start = HKJC_HOLDOUT_START
    if not (dev_end < holdout_start <= holdout_lo < HKJC_FORWARD_HOLDOUT_START):
        raise HoldoutLeakError("HKJC contract window ordering invariant failed")

    dev_dates: list[str] = []
    if meeting_root is not None:
        if str(HKJC_REFLECTOR_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(HKJC_REFLECTOR_SCRIPTS))
        import hkjc_eval_harness  # noqa: PLC0415

        meetings = hkjc_eval_harness.discover_meetings(
            Path(meeting_root), since=dev_start, until=dev_end
        )
        dev_dates = sorted(
            {
                m.group(1)
                for md in meetings
                if (m := hkjc_eval_harness.MEETING_RE.match(md.name))
            }
        )
    return {
        "platform": "hkjc",
        "dev_dates": dev_dates,
        "dev_start": dev_start,
        "dev_end": dev_end,
        "holdout_start": holdout_start,
        "holdout_window": [holdout_lo, holdout_hi],
        "forward_holdout_start": HKJC_FORWARD_HOLDOUT_START,
    }


# ---------------------------------------------------------------- per-file holdout gate

def _check_date_obj(value: Any, cutoff: dt.date, where: str) -> None:
    parsed = _parse_iso_day(value)
    if parsed is not None and parsed >= cutoff:
        raise HoldoutLeakError(f"Holdout date leaked (>= {cutoff.isoformat()}): {where}={value!r}")


def _scan_json_value(value: Any, cutoff: dt.date, where: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_str = str(key)
            # Check YYYY-MM-DD|... keys (e.g. pit_sections.json variant map)
            if len(key_str) >= 10 and _ISO_DATE_RE.match(key_str[:10]):
                _check_date_obj(key_str[:10], cutoff, f"{where}.key({key_str})")
            if key_str == "standards" and isinstance(item, dict):
                cutoff_year = cutoff.year
                for season_key in item:
                    if str(season_key).isdigit() and int(season_key) >= cutoff_year:
                        raise HoldoutLeakError(
                            f"Holdout season leaked (>= {cutoff_year}): {where}.standards[{season_key!r}]"
                        )
            is_date = colab_job.is_date_key(key_str) or key_str.lower() in _EXTRA_DATE_KEYS
            if is_date:
                if isinstance(item, (dict, list)):
                    _scan_json_value(item, cutoff, f"{where}.{key_str}")
                else:
                    _check_date_obj(item, cutoff, f"{where}.{key_str}")
            else:
                _scan_json_value(item, cutoff, f"{where}.{key_str}")
    elif isinstance(value, list):
        # Tuple/list rows starting with an ISO date string: [date, ...] (e.g. trainer residual / people prize)
        if value and isinstance(value[0], str) and _ISO_DATE_RE.fullmatch(value[0].strip()):
            _check_date_obj(value[0], cutoff, f"{where}[0]")
        for idx, elem in enumerate(value):
            if isinstance(elem, (dict, list)):
                _scan_json_value(elem, cutoff, f"{where}[{idx}]")
            else:
                _check_date_obj(elem, cutoff, f"{where}[{idx}]")
    else:
        _check_date_obj(value, cutoff, where)


def verify_file_no_holdout(path: Path, holdout_start: str) -> None:
    """Verify one file contains no holdout date (>= holdout_start) in name or content."""
    cutoff = dt.date.fromisoformat(holdout_start)
    if path.is_symlink():
        raise HoldoutLeakError(f"Symlink rejected in dev pack: {path}")
    if _is_blocked_path(path):
        raise HoldoutLeakError(f"Blocked path rejected in dev pack: {path}")
    for m in _ISO_DATE_RE.finditer(path.name):
        _check_date_obj(m.group(1), cutoff, f"filename:{path}")

    name_lower = path.name.lower()
    if name_lower.endswith(".csv"):
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            date_cols = [
                col
                for col in (reader.fieldnames or [])
                if col is not None and (colab_job.is_date_key(col) or col.lower() in _EXTRA_DATE_KEYS)
            ]
            for row_idx, row in enumerate(reader, start=2):
                for col in date_cols:
                    _check_date_obj(row.get(col), cutoff, f"{path}:{row_idx}:{col}")
    elif name_lower.endswith(".jsonl.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                if line.strip():
                    _scan_json_value(json.loads(line), cutoff, f"{path}:{line_no}")
    elif name_lower.endswith(".json.gz"):
        payload = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        _scan_json_value(payload, cutoff, str(path))
    elif name_lower.endswith(".jsonl"):
        with path.open("r", encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                if line.strip():
                    _scan_json_value(json.loads(line), cutoff, f"{path}:{line_no}")
    elif name_lower.endswith(".json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        _scan_json_value(payload, cutoff, str(path))


def verify_pack_no_holdout(
    corpus_root: Path,
    holdout_start: str,
    *,
    meeting_parent: Path | None = None,
    allowed_meeting_dates: set[str] | None = None,
) -> int:
    """Walk every directory and file in `corpus_root`; abort with HoldoutLeakError on any leak."""
    cutoff = dt.date.fromisoformat(holdout_start)
    root = Path(corpus_root)
    if not root.is_dir():
        raise ValueError(f"Pack corpus directory missing: {root}")
    checked = 0
    for item in sorted(root.rglob("*")):
        if item.is_symlink():
            raise HoldoutLeakError(f"Symlink rejected in dev pack: {item}")
        if _is_blocked_path(item):
            raise HoldoutLeakError(f"Blocked path rejected in dev pack: {item}")
        if item.is_dir():
            for m in _ISO_DATE_RE.finditer(item.name):
                _check_date_obj(m.group(1), cutoff, f"dir:{item}")
                if (
                    meeting_parent is not None
                    and allowed_meeting_dates is not None
                    and item.parent.resolve() == meeting_parent.resolve()
                    and m.group(1) not in allowed_meeting_dates
                ):
                    raise HoldoutLeakError(
                        f"Meeting directory date not in allowed dev set: {item.name}"
                    )
            continue
        verify_file_no_holdout(item, holdout_start)
        checked += 1
    return checked


# ---------------------------------------------------------------- AU dependency filters

def _filter_au_results_csv(src: Path, dest: Path, holdout_start: str) -> dict[str, int]:
    kept = dropped = 0
    with src.open("r", encoding="utf-8-sig", newline="") as fin, dest.open(
        "w", encoding="utf-8", newline=""
    ) as fout:
        reader = csv.DictReader(fin)
        if not reader.fieldnames:
            raise ValueError(f"Empty CSV header: {src}")
        writer = csv.DictWriter(fout, fieldnames=reader.fieldnames)
        writer.writeheader()
        for row in reader:
            day = str(row.get("Date") or "").strip()[:10]
            if not day or day >= holdout_start:
                dropped += 1
                continue
            writer.writerow(row)
            kept += 1
    return {"kept": kept, "dropped": dropped}


def _resolve_active_trainer_residual(au_root: Path) -> Path | None:
    if str(AU_AUTO_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(AU_AUTO_SCRIPTS))
    from au_racing_engine.people_overlays import TABLE_NAME, pointer_path
    from au_residual_versions import load_pointer, version_file

    live = au_root / TABLE_NAME
    ptr = pointer_path(live)
    try:
        ptr.lstat()  # A dangling pointer is present and must fail verification.
    except FileNotFoundError:
        return live if live.is_file() else None
    try:
        meta = load_pointer(live)
        if not isinstance(meta, dict):
            raise ValueError("unreadable or invalid pointer JSON")
        target = version_file(live, meta["file"])
        if not target.is_file():
            raise ValueError(f"version file missing: {target}")
        if _sha256(target) != meta["sha256"]:
            raise ValueError(f"sha256 mismatch for {target}")
        return target
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"Invalid active trainer residual pointer {ptr}: {exc}") from exc


def _filter_au_trainer_residual(
    src: Path, dest: Path, holdout_start: str, dev_end: str
) -> dict[str, int]:
    payload = json.loads(src.read_text(encoding="utf-8"))
    trainers_in = payload.get("trainers") or {}
    trainers_out: dict[str, list] = {}
    kept = dropped = 0
    max_day = ""
    for name, entries in trainers_in.items():
        filtered = []
        for entry in entries or []:
            day = str(entry[0])[:10] if entry else ""
            if day and day < holdout_start:
                filtered.append(entry)
                kept += 1
                if day > max_day:
                    max_day = day
            else:
                dropped += 1
        if filtered:
            trainers_out[name] = filtered
    out = dict(payload)
    out["trainers"] = trainers_out
    out["as_of"] = max_day or dev_end
    out["built_at"] = f"{dev_end}T00:00:00+00:00"
    dest.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {"kept": kept, "dropped": dropped, "trainers": len(trainers_out)}


def _filter_au_people_prize(
    src: Path, dest: Path, holdout_start: str, dev_end: str
) -> dict[str, int]:
    payload = json.loads(src.read_text(encoding="utf-8"))
    people_in = payload.get("people") or {}
    people_out: dict[str, list] = {}
    kept = dropped = 0
    for key, entries in people_in.items():
        filtered = []
        for entry in entries or []:
            day = str(entry[0])[:10] if entry else ""
            if day and day < holdout_start:
                filtered.append(entry)
                kept += 1
            else:
                dropped += 1
        if filtered:
            people_out[key] = filtered
    out = dict(payload)
    out["people"] = people_out
    out["built_at"] = f"{dev_end}T00:00:00+00:00"
    dest.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {"kept": kept, "dropped": dropped, "people": len(people_out)}


def _filter_au_speed_reference(
    src: Path, dest: Path, holdout_start: str, dev_end: str
) -> dict[str, Any]:
    payload = json.loads(src.read_text(encoding="utf-8"))
    rows_in = payload.get("rows") or []
    rows_out = [
        r
        for r in rows_in
        if isinstance(r, dict)
        and (day := str(r.get("date") or "")[:10])
        and day < holdout_start
    ]
    out = dict(payload)
    out["rows"] = rows_out
    out["generated_at"] = f"{dev_end}T00:00:00+00:00"
    dest.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {
        "kept": len(rows_out),
        "dropped": len(rows_in) - len(rows_out),
        "source_sha256": _sha256(src),
        "packed_sha256": _sha256(dest),
    }


def _filter_au_sb_fulltime_events(
    src: Path, dest: Path, holdout_start: str, dev_end: str
) -> dict[str, Any]:
    payload = json.loads(gzip.decompress(src.read_bytes()).decode("utf-8"))
    events_in = payload.get("events") or []
    events_out = []
    dropped = 0
    for ev in events_in:
        day = str(ev.get("date") or "")[:10]
        if not day or day >= holdout_start:
            dropped += 1
            continue
        cleaned = dict(ev)
        # `first_seen` is never read at scoring time; remove if >= holdout_start so zero holdout dates remain.
        if str(cleaned.get("first_seen") or "")[:10] >= holdout_start:
            cleaned.pop("first_seen", None)
        events_out.append(cleaned)
    out = dict(payload)
    out["events"] = events_out
    out["generated_at"] = f"{dev_end}T00:00:00+00:00"
    dest.write_bytes(gzip.compress(json.dumps(out, ensure_ascii=False).encode("utf-8")))
    return {
        "kept": len(events_out),
        "dropped": dropped,
        "source_sha256": _sha256(src),
        "packed_sha256": _sha256(dest),
    }


def _filter_au_time_evidence_bundle(
    src: Path, dest: Path, holdout_start: str, dev_end: str, *, is_latest: bool = False
) -> dict[str, int]:
    raw_bytes = gzip.decompress(src.read_bytes()) if src.suffix == ".gz" else src.read_bytes()
    obj = json.loads(raw_bytes.decode("utf-8"))
    events_in = obj.get("events") or []
    captured_day = str(obj.get("captured_at") or "")[:10]
    if is_latest and captured_day >= holdout_start:
        # On local disk, latest.json captured on/after holdout_start returns `not_available_at_prediction`
        # for every dev race (target <= dev_end < captured_sydney_date). Preserving that exact behavior
        # while storing UTC timestamp `dev_endT23:59:59+00:00` (= dev_end+1 in Australia/Sydney) keeps
        # zero holdout dates in the file AND preserves 1e-9 parity with local dumps.
        events_out = []
        dropped = len(events_in)
        captured_at = f"{dev_end}T23:59:59+00:00"
    else:
        events_out = [e for e in events_in if str(e.get("date") or "")[:10] < holdout_start]
        dropped = len(events_in) - len(events_out)
        captured_at = obj.get("captured_at") or f"{dev_end}T00:00:00+00:00"
        if str(captured_at)[:10] >= holdout_start:
            captured_at = f"{dev_end}T23:59:59+00:00"
    out = dict(obj)
    out["events"] = events_out
    out["captured_at"] = captured_at
    canonical = json.dumps(events_out, separators=(",", ":"), sort_keys=True).encode("utf-8")
    out["events_sha256"] = hashlib.sha256(canonical).hexdigest()
    encoded = json.dumps(out, ensure_ascii=False).encode("utf-8")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(gzip.compress(encoded) if dest.suffix == ".gz" else encoded)
    return {"kept": len(events_out), "dropped": dropped}


_SCRAPE_META_DATE_KEYS = frozenset(
    {"first_seen", "scraped_at", "fetched_at", "captured_at", "generated_at", "built_at", "as_of"}
)


def _strip_post_holdout_meta(obj: dict[str, Any], holdout_start: str) -> dict[str, Any]:
    cleaned = dict(obj)
    for key in list(cleaned.keys()):
        if key.lower() in _SCRAPE_META_DATE_KEYS:
            parsed = _parse_iso_day(cleaned.get(key))
            if parsed is not None and parsed.isoformat() >= holdout_start:
                cleaned.pop(key, None)
    return cleaned


def _pf_day(value: Any) -> dt.date | None:
    # PF can be replayed only when the day itself is explicit and valid.
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        return None
    return _parse_iso_day(value)


def _filter_au_pf_backfill(
    src: Path, dest: Path, holdout_start: str, dev_end: str = ""
) -> dict[str, Any]:
    payload = json.loads(src.read_text(encoding="utf-8"))
    cutoff = _pf_day(holdout_start)
    last = _pf_day(dev_end) if dev_end else None
    if cutoff is None or (dev_end and (last is None or last >= cutoff)):
        raise ValueError("invalid PF dev window")
    meetings_in = payload.get("meetings") or {}
    meetings_out = {}
    dropped = 0
    runs_kept = 0
    runs_dropped = 0
    for mname, mdata in meetings_in.items():
        labels = _ISO_DATE_RE.findall(str(mname))
        target = _pf_day(mdata.get("target_date")) if isinstance(mdata, dict) else None
        if (target is None or labels != [target.isoformat()] or target >= cutoff
                or (last is not None and target > last)):
            dropped += 1
            continue
        races_out = {}
        for rno, rdata in (mdata.get("races") or {}).items():
            if not isinstance(rdata, dict):
                continue
            horses_out = {}
            for hno, entry in rdata.items():
                if not isinstance(entry, dict):
                    continue
                runs = []
                for run in entry.get("runs") or []:
                    rday = _pf_day(run.get("run_date")) if isinstance(run, dict) else None
                    if rday is not None and rday < target:
                        runs.append(_strip_post_holdout_meta(run, holdout_start))
                        runs_kept += 1
                    else:
                        runs_dropped += 1
                horses_out[hno] = {**_strip_post_holdout_meta(entry, holdout_start), "runs": runs}
            races_out[rno] = horses_out
        meetings_out[mname] = {**_strip_post_holdout_meta(mdata, holdout_start), "races": races_out}
    out = _strip_post_holdout_meta(payload, holdout_start)
    if dev_end:
        for ts_key in ("generated_at", "built_at"):
            if ts_key in payload and str(payload.get(ts_key) or "")[:10] >= holdout_start:
                out[ts_key] = f"{dev_end}T00:00:00+00:00"
        if "as_of" in payload and str(payload.get("as_of") or "")[:10] >= holdout_start:
            out["as_of"] = dev_end
    out["meetings"] = meetings_out
    dest.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {
        "kept_meetings": len(meetings_out),
        "dropped_meetings": dropped,
        "kept_runs": runs_kept,
        "dropped_runs": runs_dropped,
        "source_sha256": _sha256(src),
        "packed_sha256": _sha256(dest),
    }


def _copy_meeting_files(src_dir: Path, dest_dir: Path, patterns: tuple[str, ...]) -> list[str]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied: set[str] = set()
    lower_patterns = [p.lower() for p in patterns]
    for src in sorted(src_dir.iterdir(), key=lambda p: p.name):
        # Match patterns case-insensitively so macOS APFS files with variant casing
        # are not silently omitted when packing for case-sensitive Linux/Colab.
        name_lower = src.name.lower()
        if not any(fnmatch.fnmatchcase(name_lower, pat) for pat in lower_patterns):
            continue
        # Check the transferred path, not the local data-root ancestors:
        # a normal source under ~/WongChoiData would otherwise be rejected.
        if not src.is_file() or src.is_symlink() or _is_blocked_path(Path(src_dir.name) / src.name):
            continue
        if src.name in copied:
            continue
        shutil.copy2(src, dest_dir / src.name)
        copied.add(src.name)
    return sorted(copied)


def pack_au(
    out_dir: Path | str,
    *,
    data_root: Path | str | None = None,
    from_dump: Path | str | None = None,
    time_evidence_dir: Path | str | None = None,
    include_pf_backfill: bool = True,
) -> dict[str, Any]:
    """Pack AU dev-only corpus + historical dependencies for `au_dump_engine_leaves.py`."""
    if str(AU_AUTO_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(AU_AUTO_SCRIPTS))
    import corpus_paths  # noqa: PLC0415
    import wongchoi_paths  # noqa: PLC0415
    import au_archive_calibrator as cal  # noqa: PLC0415
    from au_racing_engine.data_prep import PF_BACKFILL_FILENAMES  # noqa: PLC0415

    au_root = Path(data_root) if data_root is not None else Path(wongchoi_paths.AU_RACING)
    tr_src = _resolve_active_trainer_residual(au_root)
    part = au_dev_partition(au_root, from_dump=from_dump)
    dev_dates_set = set(part["dev_dates"])
    holdout_start = part["holdout_start"]
    dev_end = part["dev_end"]

    out_path = Path(out_dir).expanduser().resolve()
    corpus_root = out_path / "corpus"
    # Folder intentionally named `au_dev_racing` (not `AU_Racing`) so `corpus_paths.meeting_dirs`
    # on Colab scans only the packed dev meetings without importing `shared_wong_choi.corpus_catalog`.
    au_dest = corpus_root / "au_dev_racing"
    if corpus_root.exists():
        shutil.rmtree(corpus_root)
    au_dest.mkdir(parents=True, exist_ok=True)

    referenced_time_bundles: set[str] = set()
    packed_meetings = 0
    packed_meeting_files = 0
    for meeting_dir in sorted(corpus_paths.meeting_dirs(au_root)):
        day = cal.detect_meeting_date(meeting_dir)
        if day not in dev_dates_set:
            continue
        files = _copy_meeting_files(meeting_dir, au_dest / meeting_dir.name, AU_MEETING_FILE_PATTERNS)
        if not any(name.startswith("Race_") and name.endswith("_Logic.json") for name in files):
            shutil.rmtree(au_dest / meeting_dir.name, ignore_errors=True)
            continue
        packed_meetings += 1
        packed_meeting_files += len(files)
        for logic_file in (au_dest / meeting_dir.name).glob("Race_*_Logic.json"):
            try:
                logic = json.loads(logic_file.read_text(encoding="utf-8"))
                fts_audit = (logic.get("race_analysis") or {}).get("full_time_speed") or {}
                bname = str(fts_audit.get("bundle_file") or "").strip()
                if bname and Path(bname).name == bname:
                    referenced_time_bundles.add(bname)
            except (OSError, ValueError):
                continue

    if not packed_meetings:
        raise ValueError(f"AU dev pack contains no meetings from {au_root}; check corpus paths and file filters")

    deps: dict[str, Any] = {}
    has_gz_dependency = False

    # 1. AU_Historical_Raw_Race_Results.csv (required)
    results_src = wongchoi_paths.au_historical_results_csv(au_root)
    deps["AU_Historical_Raw_Race_Results.csv"] = _filter_au_results_csv(
        results_src, au_dest / "AU_Historical_Raw_Race_Results.csv", holdout_start
    )

    # 2. AU_Trainer_Residual.json (optional, resolves active pointer if present)
    if tr_src is not None:
        deps["AU_Trainer_Residual.json"] = {
            "source": tr_src.name,
            **_filter_au_trainer_residual(
                tr_src, au_dest / "AU_Trainer_Residual.json", holdout_start, dev_end
            ),
        }

    # 3. AU_People_Prize.json (optional)
    pp_src = au_root / "AU_People_Prize.json"
    if pp_src.is_file():
        deps["AU_People_Prize.json"] = _filter_au_people_prize(
            pp_src, au_dest / "AU_People_Prize.json", holdout_start, dev_end
        )

    # 4. AU_Speed_Reference.json (optional)
    sr_src = au_root / "AU_Speed_Reference.json"
    if sr_src.is_file():
        deps["AU_Speed_Reference.json"] = _filter_au_speed_reference(
            sr_src, au_dest / "AU_Speed_Reference.json", holdout_start, dev_end
        )

    # 5. AU_SB_FullTime_Events.json.gz (optional)
    sb_src = au_root / "AU_SB_FullTime_Events.json.gz"
    if sb_src.is_file():
        deps["AU_SB_FullTime_Events.json.gz"] = _filter_au_sb_fulltime_events(
            sb_src, au_dest / "AU_SB_FullTime_Events.json.gz", holdout_start, dev_end
        )
        has_gz_dependency = True

    # 6. AU_Racing_Time_Evidence (latest.json + any dev-referenced snapshot bundles)
    te_src_dir = (
        Path(time_evidence_dir)
        if time_evidence_dir is not None
        else au_root.parent / "AU_Racing_Time_Evidence"
    )
    te_dest_dir = corpus_root / "AU_Racing_Time_Evidence"
    if te_src_dir.is_dir():
        te_stats: dict[str, Any] = {}
        latest_src = te_src_dir / "latest.json"
        if latest_src.is_file():
            te_stats["latest.json"] = _filter_au_time_evidence_bundle(
                latest_src, te_dest_dir / "latest.json", holdout_start, dev_end, is_latest=True
            )
        for bname in sorted(referenced_time_bundles):
            bsrc = te_src_dir / bname
            if bsrc.is_file():
                te_stats[bname] = _filter_au_time_evidence_bundle(
                    bsrc, te_dest_dir / bname, holdout_start, dev_end, is_latest=False
                )
                if bname.endswith(".gz"):
                    has_gz_dependency = True
        if te_stats:
            deps["AU_Racing_Time_Evidence"] = te_stats

    # 7. PF Historical Backfill cache (optional; pre-2026-07-13 historical data)
    if include_pf_backfill:
        for fname in PF_BACKFILL_FILENAMES:
            pf_src = au_root / fname
            if pf_src.is_file():
                deps[fname] = _filter_au_pf_backfill(
                    pf_src, au_dest / fname, holdout_start, dev_end
                )
                break

    # Final strict per-file holdout gate before sealing manifest
    checked_files = verify_pack_no_holdout(
        corpus_root,
        holdout_start,
        meeting_parent=au_dest,
        allowed_meeting_dates=dev_dates_set,
    )

    dev_dates_path = out_path / "dev_dates.json"
    dev_dates_path.write_text(json.dumps(part["dev_dates"], indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema": "wc-colab-replay-pack/v1",
        "platform": "au",
        "clean_since": part["clean_since"],
        "dev_start": part["dev_start"],
        "dev_end": part["dev_end"],
        "holdout_start": holdout_start,
        "dev_dates_count": len(part["dev_dates"]),
        "holdout_dates_excluded_count": len(part["holdout_dates"]),
        "dev_races_expected": part["dev_races"],
        "packed_meetings": packed_meetings,
        "packed_meeting_files": packed_meeting_files,
        "verified_files": checked_files,
        "has_gz_dependency": has_gz_dependency,
        "dependencies": deps,
        "dev_dates_file": str(dev_dates_path),
        "corpus_dir": str(corpus_root),
    }
    (out_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


# ---------------------------------------------------------------- HKJC dependency filters

def _filter_hkjc_pit_sections(src: Path, dest: Path, holdout_start: str) -> dict[str, int]:
    payload = json.loads(src.read_text(encoding="utf-8"))
    cutoff_year = int(holdout_start[:4])
    standards_in = payload.get("standards") or {}
    standards_out = {
        k: v for k, v in standards_in.items() if str(k).isdigit() and int(k) < cutoff_year
    }
    variant_in = payload.get("variant") or {}
    variant_out = {k: v for k, v in variant_in.items() if str(k)[:10] < holdout_start}
    out = dict(payload)
    # last_date describes the source refresh, not a dev race; omit it from the pack.
    out.pop("last_date", None)
    out["standards"] = standards_out
    out["variant"] = variant_out
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {
        "seasons_kept": len(standards_out),
        "seasons_dropped": len(standards_in) - len(standards_out),
        "variants_kept": len(variant_out),
        "variants_dropped": len(variant_in) - len(variant_out),
    }


# Tables the live HKJC engine scores with (EXP-20261222-02 B1). A missing one silently scores
# as neutral, so the pack must carry all of them or refuse to build.
HKJC_DATED_TABLES = {
    "market_history.json": "horses",
    "incident_history.json": "horses",
    "run_style.json": "horses",
    "win_ratings.json": "horses",
    "debut_trainer.json": "events",
    "barrier_trials.json": "trials",
}


def _filter_hkjc_dated_table(src: Path, dest: Path, body_key: str, holdout_start: str) -> dict[str, int]:
    """Keep only ``[date, ...]`` rows strictly before the holdout; undated rows are refused."""
    payload = json.loads(src.read_text(encoding="utf-8"))
    body = payload.get(body_key)
    kept = dropped = 0

    def keep(rows: list) -> list:
        nonlocal kept, dropped
        out = []
        for row in rows:
            day = _parse_iso_day(row[0]) if isinstance(row, list) and row else None
            if day is None:
                raise ValueError(f"{src.name}: row without a date: {row!r}")
            if day.isoformat() < holdout_start:
                out.append(row)
            else:
                dropped += 1
        kept += len(out)
        return out

    if isinstance(body, dict):
        filtered: Any = {k: rows for k, v in body.items() if (rows := keep(v))}
    elif isinstance(body, list):
        filtered = keep(body)
    else:
        raise ValueError(f"{src.name}: no {body_key!r} table")
    if not kept:
        raise ValueError(f"{src.name}: no rows before {holdout_start}")
    # Only the version and the filtered rows travel; last_date/scraped describe the live refresh.
    out = {k: payload[k] for k in ("version", "schema") if k in payload}
    out[body_key] = filtered
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return {"rows_kept": kept, "rows_dropped": dropped}


def _count_scorable_trial_rows(path: Path) -> int:
    """入咗包嘅試閘表有幾多列夠格計名次分（引擎同一個 _clean，≥11 格）。"""
    auto_scripts = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
    if str(auto_scripts) not in sys.path:
        sys.path.insert(0, str(auto_scripts))
    from hkjc_racing_engine import barrier_trial  # noqa: PLC0415

    trials = json.loads(path.read_text(encoding="utf-8")).get("trials") or {}
    return sum(
        1
        for rows in trials.values()
        for row in rows
        if isinstance(row, list) and len(row) >= 11 and barrier_trial._clean(row)
    )


def _filter_hkjc_horses_archive(src: Path, dest: Path, holdout_start: str) -> dict[str, int]:
    cutoff = dt.date.fromisoformat(holdout_start)
    horses_kept = runs_kept = runs_dropped = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(src, "rt", encoding="utf-8") as fin, gzip.open(
        dest, "wt", encoding="utf-8"
    ) as fout:
        for line in fin:
            if not line.strip():
                continue
            rec = json.loads(line)
            kept_runs = []
            for run in rec.get("runs") or []:
                parsed = _parse_iso_day(run.get("date"))
                if parsed is not None and parsed < cutoff:
                    kept_runs.append(run)
                    runs_kept += 1
                else:
                    runs_dropped += 1
            if kept_runs:
                # snapshot 係抓頁嗰日嘅現況（評分、獎金、位置），遲過 holdout_start，引擎亦唔用：唔准入包。
                kept = {k: v for k, v in rec.items() if k != "snapshot"}
                fout.write(json.dumps({**kept, "runs": kept_runs}, ensure_ascii=False) + "\n")
                horses_kept += 1
    return {"horses_kept": horses_kept, "runs_kept": runs_kept, "runs_dropped": runs_dropped}


def _filter_hkjc_rail_draw_csv(src: Path, dest: Path, holdout_start: str) -> dict[str, int]:
    kept = dropped = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with src.open("r", encoding="utf-8-sig", newline="") as fin, dest.open(
        "w", encoding="utf-8", newline=""
    ) as fout:
        reader = csv.DictReader(fin)
        if not reader.fieldnames:
            raise ValueError(f"Empty CSV header: {src}")
        date_cols = [c for c in reader.fieldnames if colab_job.is_date_key(c)]
        writer = csv.DictWriter(fout, fieldnames=reader.fieldnames)
        writer.writeheader()
        for row in reader:
            day = ""
            for col in date_cols:
                parsed = _parse_iso_day(row.get(col))
                if parsed is not None:
                    day = parsed.isoformat()
                    break
            if not day or day >= holdout_start:
                dropped += 1
                continue
            writer.writerow(row)
            kept += 1
    return {"kept": kept, "dropped": dropped}


def pack_hkjc(
    out_dir: Path | str,
    *,
    meeting_root: Path | str | None = None,
    data_root: Path | str | None = None,
    horses_archive: Path | str | None = None,
    trials_table: Path | str | None = None,
) -> dict[str, Any]:
    """Pack HKJC dev-only corpus (4 dev seasons 2020/21..2023/24) + pre-holdout dependencies.

    trials_table: 完整試閘表，代替正式庫 barrier_trials.json（正式庫 2024-08 前得六格舊格式）。
    """
    if str(HKJC_REFLECTOR_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(HKJC_REFLECTOR_SCRIPTS))
    import wongchoi_paths  # noqa: PLC0415
    import hkjc_eval_harness  # noqa: PLC0415

    mroot = Path(meeting_root) if meeting_root is not None else HKJC_DEFAULT_REPLAY_ROOT
    hk_root = Path(data_root) if data_root is not None else Path(wongchoi_paths.HK_RACING)
    horses_src = Path(horses_archive) if horses_archive is not None else HKJC_DEFAULT_HORSES_ARCHIVE

    part = hkjc_dev_partition(mroot)
    dev_start = part["dev_start"]
    dev_end = part["dev_end"]
    holdout_start = part["holdout_start"]
    dev_dates_set = set(part["dev_dates"])
    if not dev_dates_set:
        raise ValueError(f"No HKJC dev meetings ({dev_start}..{dev_end}) found under {mroot}")

    out_path = Path(out_dir).expanduser().resolve()
    corpus_root = out_path / "corpus"
    replay_dest = corpus_root / "replay"
    hk_dest = corpus_root / "hk_dev_racing"
    if corpus_root.exists():
        shutil.rmtree(corpus_root)
    replay_dest.mkdir(parents=True, exist_ok=True)
    hk_dest.mkdir(parents=True, exist_ok=True)

    packed_meetings = 0
    packed_meeting_files = 0
    for md in hkjc_eval_harness.discover_meetings(mroot, since=dev_start, until=dev_end):
        m = hkjc_eval_harness.MEETING_RE.match(md.name)
        if not m or m.group(1) not in dev_dates_set:
            continue
        files = _copy_meeting_files(md, replay_dest / md.name, HKJC_MEETING_FILE_PATTERNS)
        packed_meetings += 1
        packed_meeting_files += len(files)

    deps: dict[str, Any] = {}
    has_gz_dependency = False

    # 1. _research_old_season_results/*.json (2019/20 burn-in + 2020/21..2023/24 dev)
    old_src_dir = hk_root / "_research_old_season_results"
    old_dest_dir = hk_dest / "_research_old_season_results"
    if old_src_dir.is_dir():
        old_dest_dir.mkdir(parents=True, exist_ok=True)
        kept_old = dropped_old = 0
        for fp in sorted(old_src_dir.glob("*.json")):
            if fp.stem < holdout_start:
                shutil.copy2(fp, old_dest_dir / fp.name)
                kept_old += 1
            else:
                dropped_old += 1
        deps["_research_old_season_results"] = {"kept": kept_old, "dropped": dropped_old}

    # 2. HKJC_Sections/pit_sections.json (filtered to < 2024 season & < 2024-08-01)
    pit_sec_src = hk_root / "HKJC_Sections" / "pit_sections.json"
    if pit_sec_src.is_file():
        deps["HKJC_Sections/pit_sections.json"] = _filter_hkjc_pit_sections(
            pit_sec_src, hk_dest / "HKJC_Sections" / "pit_sections.json", holdout_start
        )

    # 2b. Tables the live engine scores with (required; same cut-off)
    table_src = {n: hk_root / "HKJC_Sections" / n for n in HKJC_DATED_TABLES}
    if trials_table is not None:
        table_src["barrier_trials.json"] = Path(trials_table).expanduser()
    missing = [str(p) if n == "barrier_trials.json" and trials_table is not None else n
               for n, p in table_src.items() if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"HKJC scoring tables missing: {', '.join(missing)}")
    for name, body_key in HKJC_DATED_TABLES.items():
        deps[f"HKJC_Sections/{name}"] = _filter_hkjc_dated_table(
            table_src[name], hk_dest / "HKJC_Sections" / name, body_key, holdout_start
        )
    # 截止日前冇一列夠格 → 回放試閘加減會靜靜變零，唔准打包。
    trials_dest = hk_dest / "HKJC_Sections" / "barrier_trials.json"
    scorable = _count_scorable_trial_rows(trials_dest)
    if not scorable:
        raise ValueError(
            f"試閘表 {table_src['barrier_trials.json']} 喺 {holdout_start} 之前冇一列夠格計試閘分"
            "（全部係六格舊格式，只得時間、冇名次同評語），咁打包出嚟回放嘅試閘加減會全部變零。"
            "請用 --hkjc-trials <完整試閘表路徑> 指定有名次評語嘅完整表再打包。"
        )
    deps["HKJC_Sections/barrier_trials.json"].update(
        source=str(table_src["barrier_trials.json"]), scorable_rows=scorable
    )

    # 3. battlefield.json is display-only and carries live dates, so it never travels.

    # 4. rail_draw_results.csv (optional shadow)
    rail_src = hk_root / "HKJC_Race_Results_Database" / "comprehensive_stats" / "rail_draw_results.csv"
    if rail_src.is_file():
        deps["rail_draw_results.csv"] = _filter_hkjc_rail_draw_csv(
            rail_src,
            hk_dest / "HKJC_Race_Results_Database" / "comprehensive_stats" / "rail_draw_results.csv",
            holdout_start,
        )

    # 5. parsed/horses.jsonl.gz (filtered per-horse runs strictly < 2024-08-01)
    if horses_src.is_file():
        deps["parsed/horses.jsonl.gz"] = _filter_hkjc_horses_archive(
            horses_src, hk_dest / "parsed" / "horses.jsonl.gz", holdout_start
        )
        has_gz_dependency = True

    checked_files = verify_pack_no_holdout(
        corpus_root,
        holdout_start,
        meeting_parent=replay_dest,
        allowed_meeting_dates=dev_dates_set,
    )

    dev_dates_path = out_path / "dev_dates.json"
    dev_dates_path.write_text(json.dumps(part["dev_dates"], indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema": "wc-colab-replay-pack/v1",
        "platform": "hkjc",
        "dev_start": dev_start,
        "dev_end": dev_end,
        "holdout_start": holdout_start,
        "forward_holdout_start": HKJC_FORWARD_HOLDOUT_START,
        "dev_dates_count": len(part["dev_dates"]),
        "packed_meetings": packed_meetings,
        "packed_meeting_files": packed_meeting_files,
        "verified_files": checked_files,
        "has_gz_dependency": has_gz_dependency,
        "dependencies": deps,
        "dev_dates_file": str(dev_dates_path),
        "corpus_dir": str(corpus_root),
    }
    (out_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


# ---------------------------------------------------------------- job builder

def _render_au_remote_runner(
    dev_dates: list[str],
    holdout_start: str,
    remote_output: str,
    extra_env: dict[str, str],
    has_arm: bool,
) -> str:
    return f"""#!/usr/bin/env python3
\"\"\"Self-contained Colab remote runner for AU dev-only replay.\"\"\"
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

DEV_DATES = frozenset({dev_dates!r})
HOLDOUT_START = {holdout_start!r}
REMOTE_OUTPUT = Path({remote_output!r})
EXTRA_ENV = {extra_env!r}
HAS_ARM = {has_arm!r}

CORPUS_ROOT = Path("/content/corpus")
AU_ROOT = CORPUS_ROOT / "au_dev_racing"
REPO_ROOT = Path("/content/repo")
AU_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
SHARED_SCRIPTS = REPO_ROOT / ".agents/skills/shared_racing/scripts"


def main() -> int:
    if not AU_ROOT.is_dir():
        raise FileNotFoundError(f"Unpacked AU dev corpus not found: {{AU_ROOT}}")
    for entry in AU_ROOT.iterdir():
        if entry.is_dir() and re.match(r"^\\d{{4}}-\\d{{2}}-\\d{{2}}", entry.name) and entry.name[:10] >= HOLDOUT_START:
            raise RuntimeError(f"Holdout meeting detected on Colab: {{entry.name}}")

    os.environ.setdefault("TZ", "Australia/Sydney")
    if hasattr(time, "tzset"):
        time.tzset()
    os.environ["WONGCHOI_DATA_ROOT"] = str(CORPUS_ROOT)
    os.environ["WONGCHOI_AU_DATA_ROOT"] = str(AU_ROOT)
    os.environ["WONGCHOI_CONTROL_STATE_ROOT"] = "/content/wc_control"
    optional_env = {{
        "WC_AU_TRAINER_RESIDUAL_TABLE": AU_ROOT / "AU_Trainer_Residual.json",
        "WC_AU_PEOPLE_PRIZE_TABLE": AU_ROOT / "AU_People_Prize.json",
        "WC_AU_SPEED_REFERENCE": AU_ROOT / "AU_Speed_Reference.json",
        "WC_AU_SB_FULLTIME_EVENTS": AU_ROOT / "AU_SB_FullTime_Events.json.gz",
        "WC_AU_TIME_BUNDLE": CORPUS_ROOT / "AU_Racing_Time_Evidence" / "latest.json",
    }}
    for key, target in optional_env.items():
        if target.is_file():
            os.environ[key] = str(target)
    for key, val in EXTRA_ENV.items():
        os.environ[str(key)] = str(val)

    for p in (REPO_ROOT, AU_SCRIPTS, SHARED_SCRIPTS):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    if HAS_ARM:
        arm_path = Path("/content/arm.py")
        spec = importlib.util.spec_from_file_location("colab_replay_arm", arm_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if hasattr(mod, "apply"):
            mod.apply()

    import au_dump_engine_leaves as dumper  # noqa: PLC0415

    REMOTE_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    sys.argv = ["au_dump_engine_leaves.py", "--out", str(REMOTE_OUTPUT)]
    dumper.main()

    payload = json.loads(REMOTE_OUTPUT.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("races"), list) or not payload["races"]:
        REMOTE_OUTPUT.unlink(missing_ok=True)
        raise RuntimeError(f"AU replay produced no races; check corpus paths, results and runner logs: {{AU_ROOT}}")
    bad = [r.get("date") for r in payload.get("races", []) if r.get("date") not in DEV_DATES]
    if bad:
        REMOTE_OUTPUT.unlink(missing_ok=True)
        raise RuntimeError(f"Refusing to emit non-dev dates: {{sorted(set(map(str, bad)))}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def _render_hkjc_remote_runner(
    dev_start: str,
    dev_end: str,
    holdout_start: str,
    remote_output: str,
    extra_env: dict[str, str],
    has_arm: bool,
) -> str:
    return f"""#!/usr/bin/env python3
\"\"\"Self-contained Colab remote runner for HKJC dev-only replay.\"\"\"
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

DEV_START = {dev_start!r}
DEV_END = {dev_end!r}
HOLDOUT_START = {holdout_start!r}
REMOTE_OUTPUT = Path({remote_output!r})
EXTRA_ENV = {extra_env!r}
HAS_ARM = {has_arm!r}

CORPUS_ROOT = Path("/content/corpus")
REPLAY_ROOT = CORPUS_ROOT / "replay"
HK_ROOT = CORPUS_ROOT / "hk_dev_racing"
REPO_ROOT = Path("/content/repo")
HKJC_REFLECTOR = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"
HKJC_AUTO = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
SCRIPTS_DIR = REPO_ROOT / ".agents/scripts"
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing"


def main() -> int:
    if not REPLAY_ROOT.is_dir():
        raise FileNotFoundError(f"Unpacked HKJC dev replay root missing: {{REPLAY_ROOT}}")
    for entry in REPLAY_ROOT.iterdir():
        if entry.is_dir() and re.match(r"^\\d{{4}}-\\d{{2}}-\\d{{2}}", entry.name) and entry.name[:10] >= HOLDOUT_START:
            raise RuntimeError(f"Holdout meeting detected on Colab: {{entry.name}}")
    # 舊回放 Logic 冇 race_date，部分 arm 讀唔到就靜靜唔加分；用場次資料夾日期補（基準實測零變動）
    for path in REPLAY_ROOT.glob("*/*_Logic.json"):
        logic = json.loads(path.read_text(encoding="utf-8"))
        analysis = logic.get("race_analysis")
        if isinstance(analysis, dict) and not analysis.get("race_date"):
            analysis["race_date"] = path.parent.name[:10]
            path.write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")

    os.environ.setdefault("TZ", "Asia/Hong_Kong")
    if hasattr(time, "tzset"):
        time.tzset()
    os.environ["WONGCHOI_DATA_ROOT"] = str(CORPUS_ROOT)
    os.environ["WONGCHOI_HK_DATA_ROOT"] = str(HK_ROOT)
    os.environ["WONGCHOI_CONTROL_STATE_ROOT"] = "/content/wc_control"
    os.environ["WC_DISABLE_POST_SUCCESS_DEPLOY"] = "1"
    for key, val in EXTRA_ENV.items():
        os.environ[str(key)] = str(val)

    for p in (REPO_ROOT, HKJC_REFLECTOR, HKJC_AUTO, SCRIPTS_DIR, SHARED_RACING):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    import hkjc_eval_harness  # noqa: PLC0415
    import hkjc_history_replay_pit as replay_pit  # noqa: PLC0415
    import hkjc_history_replay_profile as replay_profile  # noqa: PLC0415
    import pit_backtest  # noqa: PLC0415

    replay_pit.OLD_DIR = HK_ROOT / "_research_old_season_results"
    _load_dev_rows = lambda: replay_pit.old_season_rows(HOLDOUT_START)  # noqa: E731
    replay_pit.load_all_rows_extended = _load_dev_rows
    pit_backtest.load_all_rows = _load_dev_rows

    horses_gz = HK_ROOT / "parsed" / "horses.jsonl.gz"
    if horses_gz.is_file():
        replay_profile.ARCHIVE = horses_gz
        replay_profile.install()

    REMOTE_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        "run",
        "--meeting-root",
        str(REPLAY_ROOT),
        "--since",
        DEV_START,
        "--until",
        DEV_END,
        "--dump-matrix",
        "--out",
        str(REMOTE_OUTPUT),
    ]
    if HAS_ARM:
        argv.extend(["--arm", "/content/arm.py"])
    rc = hkjc_eval_harness.main(argv)
    if rc:
        return rc

    for line in REMOTE_OUTPUT.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        day = str(row.get("date") or "")
        if not (DEV_START <= day <= DEV_END):
            REMOTE_OUTPUT.unlink(missing_ok=True)
            raise RuntimeError(f"Refusing to emit non-dev HKJC date: {{day!r}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


# Only explicit model switches, with tightly constrained values, can enter the runner.
_ENV_SWITCHES = frozenset({
    'WC_PF_BACKFILL', 'WC_AU_DRAW_LIVE', 'WC_AU_OVERSEAS_RATING_PROXY',
    'WC_AU_SPEED_LIVE', 'WC_AU_FQ_SD_FLOOR_LIVE', 'WC_AU_DEBUT_NEUTRAL',
    'WC_AU_CLASS_SCORE_LIVE', 'WC_AU_S2_LIVE', 'WC_AU_PROVEN_CLASS_LIVE',
    'WC_AU_OLD_HORSE_LIVE', 'WC_AU_TRAINER_RESIDUAL_LIVE',
    'WC_AU_PEOPLE_PRIZE_LIVE', 'WC_AU_PEOPLE_PRIZE_LEAF_LIVE',
})
_ENV_VALUES = {key: frozenset({'0', '1'}) for key in _ENV_SWITCHES}
_ENV_VALUES['WC_HKJC_RACE_SHAPE_ROBUSTNESS'] = frozenset({'winsor10', 'legacy', 'legacy_unbounded', 'off'})


def _validate_extra_env(env):
    result = {}
    for key, value in env.items():
        if key not in _ENV_VALUES or not isinstance(value, str):
            raise ValueError(f'--env key not allowed: {key!r}')
        colab_job.scan_sensitive_text(value)
        if value not in _ENV_VALUES[key]:
            raise ValueError(f'--env value not allowed for {key}')
        result[key] = value
    return result


def _parse_env_pairs(pairs: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in pairs or []:
        key, sep, val = item.partition("=")
        if not sep or not key.strip():
            raise ValueError("Invalid --env pair (expected KEY=VAL)")
        out[key.strip()] = val
    return _validate_extra_env(out)


def build_job(
    pack_dir: Path | str,
    job_dir: Path | str,
    *,
    arm: Path | str | None = None,
    extra_env: dict[str, str] | None = None,
    gpu: str = "none",
    timeout: int = 3600,
    local_output: Path | str | None = None,
    allow_dirty: bool = False,
    dry_run: bool = False,
    run: bool = False,
    runner=None,
    manifest=None,
    freeze_dates=False,
) -> dict[str, Any]:
    """Create a self-contained Colab job folder + runnable command line from a verified dev pack."""
    pack_path = Path(pack_dir).expanduser().resolve()
    manifest_path = pack_path / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Pack manifest missing: {manifest_path}")
    if manifest is None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    platform = manifest["platform"]
    holdout_start = manifest["holdout_start"]
    dev_end = manifest["dev_end"]
    if platform == "hkjc" and (holdout_start != HKJC_HOLDOUT_START or dev_end != "2024-07-31"):
        raise ValueError("HKJC manifest cutoff does not match fixed contract")
    dates_raw = Path(manifest["dev_dates_file"]).read_bytes()
    dev_dates = json.loads(dates_raw)
    corpus_dir = Path(manifest["corpus_dir"])

    # Defense-in-depth: re-verify zero holdout leakage before building the job
    verify_pack_no_holdout(corpus_dir, holdout_start)
    if platform == "hkjc":
        hk = corpus_dir / "hk_dev_racing"
        needed = [hk / "HKJC_Sections" / n for n in (*HKJC_DATED_TABLES, "pit_sections.json")]
        needed.append(hk / "parsed" / "horses.jsonl.gz")
        absent = [p.name for p in needed if not p.is_file()]
        if absent:
            raise FileNotFoundError(f"HKJC pack incomplete, re-pack first: {', '.join(absent)}")

    job_path = Path(job_dir).expanduser().resolve()
    job_path.mkdir(parents=True, exist_ok=True)
    dates_path = Path(manifest["dev_dates_file"])
    if freeze_dates:
        dates_path = job_path / "dev_dates.json"
        dates_path.write_bytes(dates_raw)

    ext = "json" if platform == "au" else "jsonl"
    remote_output = f"/content/{platform}_dev_replay.{ext}"
    out_local = (
        Path(local_output).expanduser().resolve()
        if local_output is not None
        else job_path / f"{platform}_dev_replay.{ext}"
    )

    arm_dest = None
    if arm is not None:
        arm_src = Path(arm).expanduser()
        if arm_src.suffix.lower() != ".py":
            raise ValueError("Arm must be a Python file")
        colab_job.scan_sensitive_file(arm_src)
        arm_dest = job_path / "arm.py"
        colab_job.copy_and_hash(arm_src, arm_dest)
        colab_job.scan_sensitive_file(arm_dest)

    runner_script = job_path / "remote_runner.py"
    env_map = _validate_extra_env(extra_env or {})
    if platform == "au":
        runner_text = _render_au_remote_runner(
            dev_dates, holdout_start, remote_output, env_map, has_arm=arm_dest is not None
        )
        repo_bundle = list(AU_REPO_BUNDLE)
    elif platform == "hkjc":
        runner_text = _render_hkjc_remote_runner(
            manifest["dev_start"],
            dev_end,
            holdout_start,
            remote_output,
            env_map,
            has_arm=arm_dest is not None,
        )
        repo_bundle = list(HKJC_REPO_BUNDLE)
    else:
        raise ValueError(f"Unsupported platform: {platform!r}")
    runner_script.write_text(runner_text, encoding="utf-8")

    title = (
        f"{platform.upper()} dev replay (dev <= {dev_end}; pre-verified no holdout >= {holdout_start})"
    )
    colab_job_argv = [
        "python3",
        str(SCRIPT_DIR / "colab_job.py"),
        "run",
        "--script",
        str(runner_script),
        "--input-dir",
        str(corpus_dir),
        "--split-input-dirs",
    ]
    if arm_dest is not None:
        colab_job_argv.extend(["--input", str(arm_dest)])
    for rel in repo_bundle:
        colab_job_argv.extend(["--repo-bundle", rel])
    colab_job_argv.extend(
        [
            "--holdout-after",
            dev_end,
            "--gpu",
            gpu,
            "--timeout",
            str(timeout),
            "--output",
            f"{remote_output}:{out_local}",
            "--title",
            title,
        ]
    )
    if manifest.get("has_gz_dependency"):
        colab_job_argv.append("--allow-unscanned")
    if platform == "hkjc":
        # Exempt only specified scalar metadata in the static repo files.
        colab_job_argv.append("--hkjc-static-metadata")
    if allow_dirty:
        colab_job_argv.append("--allow-dirty")
    if dry_run:
        colab_job_argv.append("--dry-run")

    colab_job_cmd = shlex.join(colab_job_argv)
    run_sh = job_path / "run_colab.sh"
    run_sh.write_text(
        f"#!/usr/bin/env bash\nset -euo pipefail\ncd {shlex.quote(str(REPO_ROOT))}\nexec {colab_job_cmd}\n",
        encoding="utf-8",
    )
    run_sh.chmod(run_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    fetch_cmd = shlex.join(
        [
            "python3",
            str(SCRIPT_DIR / "colab_replay.py"),
            "fetch",
            "--job-dir",
            str(job_path),
            "--session",
            "<SESSION_ID>",
            "--stop",
        ]
    )
    compare_cmd = shlex.join(
        [
            "python3",
            str(SCRIPT_DIR / "colab_replay.py"),
            "compare",
            "--platform",
            platform,
            "--local",
            "<LOCAL_DUMP>",
            "--remote",
            str(out_local),
            "--dev-dates",
            str(dates_path),
        ]
    )

    spec = {
        "schema": "wc-colab-replay-job/v1",
        "platform": platform,
        "pack_dir": str(pack_path),
        "corpus_dir": str(corpus_dir),
        "job_dir": str(job_path),
        "dev_dates_file": str(dates_path),
        "dev_start": manifest["dev_start"],
        "dev_end": dev_end,
        "holdout_start": holdout_start,
        "remote_runner": str(runner_script),
        "arm": str(arm_dest) if arm_dest is not None else None,
        "repo_bundle": repo_bundle,
        "remote_output": remote_output,
        "local_output": str(out_local),
        "gpu": gpu,
        "timeout": timeout,
        "colab_job_argv": colab_job_argv,
        "colab_job_cmd": colab_job_cmd,
        "run_script": str(run_sh),
        "fetch_cmd": fetch_cmd,
        "compare_cmd": compare_cmd,
    }
    (job_path / "job_spec.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if run:
        ns = argparse.Namespace(
            script=str(runner_script),
            input=[str(arm_dest)] if arm_dest is not None else [],
            input_dir=[str(corpus_dir)],
            split_input_dirs=True,
            repo_bundle=repo_bundle,
            allow_dirty=allow_dirty,
            allow_unscanned=bool(manifest.get("has_gz_dependency")),
            workdir="/content/repo",
            holdout_after=dev_end,
            allow_post_holdout=False,
            hkjc_static_metadata=(platform == "hkjc"),
            output=[f"{remote_output}:{out_local}"],
            gpu=gpu,
            gpu_fallbacks=None,
            no_t4_fallback=False,
            timeout=timeout,
            title=title,
            pip=[],
            dry_run=dry_run,
        )
        rc = colab_job.run_job(ns, runner=runner)
        spec["run_exit_code"] = rc
        if rc != 0:
            raise RuntimeError(f"colab_job.run_job failed with exit code {rc}")
        if not dry_run and out_local.is_file():
            races = _load_dump_races(out_local, platform)
            _assert_dev_only_races(races, set(dev_dates), f"remote output {out_local}")
            spec["output_receipt"] = {
                "path": str(out_local),
                "bytes": out_local.stat().st_size,
                "sha256": _sha256(out_local),
                "races": len(races),
            }
    return spec


# ---------------------------------------------------------------- fetch

def fetch(
    *,
    session: str,
    job_dir: Path | str | None = None,
    remote: str | None = None,
    local_out: Path | str | None = None,
    platform: str | None = None,
    dev_dates_path: Path | str | None = None,
    stop: bool = False,
    timeout: int = 300,
    runner=None,
) -> dict[str, Any]:
    """Download replay output from a Colab session, optionally stop VM, and verify dev-only."""
    call = runner or subprocess.run
    stopped = False
    try:
        spec: dict[str, Any] = {}
        if job_dir is not None:
            spec_path = Path(job_dir).expanduser().resolve() / "job_spec.json"
            if not spec_path.is_file():
                raise FileNotFoundError(f"job_spec.json missing: {spec_path}")
            spec = json.loads(spec_path.read_text(encoding="utf-8"))

        plat = platform or spec.get("platform") or "au"
        remote_path = remote or spec.get("remote_output")
        out_path = Path(local_out or spec.get("local_output") or "").expanduser().resolve()
        dates_file = dev_dates_path or spec.get("dev_dates_file")
        if not remote_path or not str(out_path):
            raise ValueError("fetch requires --job-dir or both --remote and --out")
        if not dates_file:
            raise ValueError("fetch requires --dev-dates or --job-dir with dev_dates_file")
        dev_dates = set(json.loads(Path(dates_file).read_text(encoding="utf-8")))
        if not dev_dates:
            raise ValueError("empty dev_dates list")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        proc = call(
            ["colab", "download", "-s", session, remote_path, str(out_path)],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode:
            raise RuntimeError(f"colab download failed: {(proc.stderr or proc.stdout or '')[-500:]}")
    finally:
        if stop:
            stop_proc = call(
                ["colab", "stop", "-s", session],
                capture_output=True,
                text=True,
                timeout=60,
            )
            stopped = stop_proc.returncode == 0
            if not stopped:
                raise RuntimeError(
                    f"colab stop failed for session {session}: {(stop_proc.stderr or stop_proc.stdout or '')[-300:]}"
                )

    races = _load_dump_races(out_path, plat)
    _assert_dev_only_races(races, dev_dates, f"fetched dump {out_path}")
    if not races:
        raise ValueError(f"fetched {plat} replay contains no dev races: {out_path}; check remote runner logs")
    return {
        "platform": plat,
        "session": session,
        "remote": remote_path,
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "sha256": _sha256(out_path),
        "races": len(races),
        "dates": len({r["date"] for r in races}),
        "stopped": stopped,
    }


# ---------------------------------------------------------------- compare & dev-only ruler

def _parity_races(path: Path | str, platform: str) -> list[dict[str, Any]]:
    """對數用：唔比引擎指紋（I59，只作提示），新舊格式先可以互比。"""
    return [{k: v for k, v in r.items() if k != "engine"} if isinstance(r, dict) else r
            for r in _load_dump_races(path, platform)]


def _load_dump_races(path: Path | str, platform: str = "au") -> list[dict[str, Any]]:
    p = Path(path)
    if platform == "hkjc" or p.suffix.lower() == ".jsonl":
        races = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if "error" not in row:
                races.append(row)
        return races
    payload = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("races"), list):
        raise ValueError(f"Expected JSON object with 'races' list: {p}")
    return payload["races"]


def _assert_dev_only_races(races: list[dict[str, Any]], dev_dates: set[str], label: str) -> None:
    if not dev_dates:
        raise ValueError("empty dev date list")
    bad = [
        r.get("date") if isinstance(r, dict) else None
        for r in races
        if not isinstance(r, dict) or r.get("date") not in dev_dates
    ]
    if bad:
        raise ValueError(
            f"{label} contains a missing or non-dev date: {sorted({str(x) for x in bad})[:5]}"
        )


def _difference(left, right, where="$", tol: float = DEFAULT_TOLERANCE, stats: dict | None = None):
    """Return the first structural or numerical difference (> tol), or None."""
    if isinstance(left, bool) or isinstance(right, bool):
        return None if type(left) is type(right) and left == right else where
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if not math.isfinite(left) or not math.isfinite(right):
            return where
        delta = abs(float(left) - float(right))
        if stats is not None and delta > stats["max_abs_diff"]:
            stats["max_abs_diff"] = delta
        return None if delta <= tol else where
    if type(left) is not type(right):
        return where
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return where
        for key in left:
            diff = _difference(left[key], right[key], f"{where}.{key}", tol=tol, stats=stats)
            if diff:
                return diff
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return where
        for index, (a, b) in enumerate(zip(left, right)):
            diff = _difference(a, b, f"{where}[{index}]", tol=tol, stats=stats)
            if diff:
                return diff
        return None
    return None if left == right else where


def compare(
    local_path: Path | str,
    remote_path: Path | str,
    dev_dates: set[str] | list[str],
    *,
    tol: float = DEFAULT_TOLERANCE,
    platform: str = "au",
) -> dict[str, Any]:
    """Compare ordered dev races row-by-row within `tol` (1e-9); reject any non-dev race in remote.

    `dev_dates` must come from an authoritative corpus split (`au_eval.date_partitions()` or
    `hkjc_replay_compare_v5.WIN["dev"]`). No partition is inferred from the remote output.
    """
    dev_set = set(dev_dates or ())
    if not dev_set:
        raise ValueError("empty dev date list")
    local = _parity_races(local_path, platform)
    remote = _parity_races(remote_path, platform)
    _assert_dev_only_races(remote, dev_set, "remote dump")
    selected = [r for r in local if isinstance(r, dict) and r.get("date") in dev_set]
    if not selected or not remote:
        raise ValueError("no dev races to compare")
    stats = {"max_abs_diff": 0.0}
    diff = _difference(selected, remote, tol=tol, stats=stats)
    if diff:
        raise ValueError(f"dev dump mismatch at {diff}")
    return {
        "platform": platform,
        "window": "dev",
        "races": len(selected),
        "dates": len({r["date"] for r in selected}),
        "tolerance": tol,
        "max_abs_diff": stats["max_abs_diff"],
    }


def _extract_venue(meeting: Any) -> str:
    text = re.sub(r"^\d{4}-\d{2}-\d{2}[\s_]+", "", str(meeting or "").strip())
    text = re.sub(r"\s+Race\s+\d+(?:-\d+)?$", "", text, flags=re.I)
    return text.strip() or "(unknown)"


def _race_identity(race: dict[str, Any]) -> tuple[str, str, int]:
    try:
        rno = int(race.get("race") or 0)
    except (TypeError, ValueError):
        rno = 0
    return (str(race.get("date") or ""), str(race.get("meeting") or ""), rno)


def _collect_diffs(
    left: Any,
    right: Any,
    path: str,
    tol: float,
    diffs: list[tuple[str, Any, Any, float | None]],
    stats: dict[str, float],
) -> None:
    if isinstance(left, bool) or isinstance(right, bool):
        if type(left) is not type(right) or left != right:
            diffs.append((path, left, right, None))
        return
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if not math.isfinite(left) or not math.isfinite(right):
            diffs.append((path, left, right, None))
            return
        delta = abs(float(left) - float(right))
        if delta > stats["max_abs_diff"]:
            stats["max_abs_diff"] = delta
        if delta > tol:
            diffs.append((path, left, right, delta))
        return
    if type(left) is not type(right):
        diffs.append((path, left, right, None))
        return
    if isinstance(left, dict):
        all_keys = list(left.keys()) + [k for k in right.keys() if k not in left]
        for key in all_keys:
            sub = f"{path}.{key}" if path else str(key)
            if key not in left:
                diffs.append((sub, "<missing>", right[key], None))
            elif key not in right:
                diffs.append((sub, left[key], "<missing>", None))
            else:
                _collect_diffs(left[key], right[key], sub, tol, diffs, stats)
        return
    if isinstance(left, list):
        if len(left) != len(right):
            diffs.append((f"{path}.__len__", len(left), len(right), None))
        for idx, (a, b) in enumerate(zip(left, right)):
            _collect_diffs(a, b, f"{path}[{idx}]", tol, diffs, stats)
        return
    if left != right:
        diffs.append((path, left, right, None))


def compare_report(
    local_path: Path | str,
    remote_path: Path | str,
    dev_dates: set[str] | list[str],
    *,
    tol: float = DEFAULT_TOLERANCE,
    platform: str = "au",
    max_samples: int = 5,
) -> dict[str, Any]:
    """Read-only full mismatch audit across all dev races without stopping at the first diff.

    Enforces the same strict dev-only gate on `remote_path` as `compare()`.
    """
    dev_set = set(dev_dates or ())
    if not dev_set:
        raise ValueError("empty dev date list")
    local = _parity_races(local_path, platform)
    remote = _parity_races(remote_path, platform)
    _assert_dev_only_races(remote, dev_set, "remote dump")
    selected = [r for r in local if isinstance(r, dict) and r.get("date") in dev_set]
    if not selected or not remote:
        raise ValueError("no dev races to compare")

    row_key = "horses" if platform == "hkjc" else "rows"
    local_keys = [_race_identity(r) for r in selected]
    remote_keys = [_race_identity(r) for r in remote]
    order_matches = local_keys == remote_keys

    remote_by_key: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for r in remote:
        remote_by_key[_race_identity(r)].append(r)

    paired: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    missing_in_remote: list[dict[str, Any]] = []
    if order_matches:
        for idx, (lr, rr) in enumerate(zip(selected, remote)):
            paired.append((idx, lr, rr))
        extra_in_remote: list[dict[str, Any]] = []
    else:
        seen_counts: dict[tuple[str, str, int], int] = defaultdict(int)
        for idx, lr in enumerate(selected):
            key = _race_identity(lr)
            occ = seen_counts[key]
            seen_counts[key] += 1
            bucket = remote_by_key.get(key) or []
            if occ < len(bucket):
                paired.append((idx, lr, bucket[occ]))
            else:
                missing_in_remote.append(
                    {"race_index": idx, "date": key[0], "meeting": key[1], "race": key[2]}
                )
        extra_in_remote = []
        for key, bucket in remote_by_key.items():
            for extra_r in bucket[seen_counts.get(key, 0) :]:
                extra_in_remote.append(
                    {"date": key[0], "meeting": key[1], "race": key[2], "field": extra_r.get("field")}
                )

    stats = {"max_abs_diff": 0.0}
    total_rows = 0
    mismatched_rows = 0
    mismatched_races = 0
    total_races_by_date: dict[str, int] = defaultdict(int)
    total_races_by_venue: dict[str, int] = defaultdict(int)

    field_acc: dict[str, dict[str, Any]] = {}
    date_acc: dict[str, dict[str, Any]] = {}
    venue_acc: dict[str, dict[str, Any]] = {}

    def record_field_diff(
        field_name: str,
        race_idx: int,
        day: str,
        meeting: str,
        venue: str,
        race_no: Any,
        row_idx: int | None,
        horse_n: Any,
        horse_name: Any,
        lval: Any,
        rval: Any,
        abs_diff: float | None,
    ) -> None:
        fa = field_acc.get(field_name)
        if fa is None:
            fa = {
                "races": set(),
                "rows": 0,
                "numeric_deltas": [],
                "non_numeric_diffs": 0,
                "first_race_index": race_idx,
                "first_date": day,
                "last_date": day,
                "first_meeting": meeting,
                "samples": [],
            }
            field_acc[field_name] = fa
        fa["races"].add(race_idx)
        fa["rows"] += 1
        if day < fa["first_date"]:
            fa["first_date"] = day
        if day > fa["last_date"]:
            fa["last_date"] = day
        if abs_diff is not None:
            fa["numeric_deltas"].append(abs_diff)
        else:
            fa["non_numeric_diffs"] += 1
        if len(fa["samples"]) < max_samples:
            signed_delta = (
                round(float(rval) - float(lval), 9)
                if abs_diff is not None
                and isinstance(lval, (int, float))
                and isinstance(rval, (int, float))
                else None
            )
            fa["samples"].append(
                {
                    "race_index": race_idx,
                    "date": day,
                    "meeting": meeting,
                    "race": race_no,
                    "row_index": row_idx,
                    "horse_n": horse_n,
                    "horse_name": horse_name,
                    "local": lval,
                    "remote": rval,
                    "delta": signed_delta,
                    "abs_diff": abs_diff,
                }
            )

        for bucket_map, bucket_key in ((date_acc, day), (venue_acc, venue)):
            ba = bucket_map.get(bucket_key)
            if ba is None:
                ba = {
                    "races": set(),
                    "rows": set(),
                    "max_abs_diff": 0.0,
                    "fields": defaultdict(int),
                }
                bucket_map[bucket_key] = ba
            ba["races"].add(race_idx)
            if row_idx is not None:
                ba["rows"].add((race_idx, row_idx))
            if abs_diff is not None and abs_diff > ba["max_abs_diff"]:
                ba["max_abs_diff"] = abs_diff
            ba["fields"][field_name] += 1

    for race_idx, l_race, r_race in paired:
        day = str(l_race.get("date") or "")
        meeting = str(l_race.get("meeting") or "")
        venue = _extract_venue(meeting)
        race_no = l_race.get("race")
        total_races_by_date[day] += 1
        total_races_by_venue[venue] += 1
        race_had_diff = False

        # Compare race-level metadata (excluding runner list)
        l_meta = {k: v for k, v in l_race.items() if k != row_key}
        r_meta = {k: v for k, v in r_race.items() if k != row_key}
        meta_diffs: list[tuple[str, Any, Any, float | None]] = []
        _collect_diffs(l_meta, r_meta, "race", tol, meta_diffs, stats)
        for fname, lv, rv, ad in meta_diffs:
            race_had_diff = True
            record_field_diff(fname, race_idx, day, meeting, venue, race_no, None, None, None, lv, rv, ad)

        l_rows = l_race.get(row_key)
        r_rows = r_race.get(row_key)
        if isinstance(l_rows, list) and isinstance(r_rows, list):
            total_rows += len(l_rows)
            if len(l_rows) == len(r_rows):
                row_pairs = [(i, lr, rr) for i, (lr, rr) in enumerate(zip(l_rows, r_rows))]
            else:
                race_had_diff = True
                record_field_diff(
                    f"{row_key}.__len__",
                    race_idx,
                    day,
                    meeting,
                    venue,
                    race_no,
                    None,
                    None,
                    None,
                    len(l_rows),
                    len(r_rows),
                    None,
                )
                r_by_n = {
                    r.get("n"): r for r in r_rows if isinstance(r, dict) and r.get("n") is not None
                }
                row_pairs = [
                    (i, lr, r_by_n[lr.get("n")])
                    for i, lr in enumerate(l_rows)
                    if isinstance(lr, dict) and lr.get("n") in r_by_n
                ]
            for row_idx, l_row, r_row in row_pairs:
                row_diffs: list[tuple[str, Any, Any, float | None]] = []
                _collect_diffs(l_row, r_row, "", tol, row_diffs, stats)
                if row_diffs:
                    race_had_diff = True
                    mismatched_rows += 1
                    horse_n = l_row.get("n") if isinstance(l_row, dict) else None
                    horse_name = l_row.get("name") if isinstance(l_row, dict) else None
                    for fname, lv, rv, ad in row_diffs:
                        record_field_diff(
                            fname,
                            race_idx,
                            day,
                            meeting,
                            venue,
                            race_no,
                            row_idx,
                            horse_n,
                            horse_name,
                            lv,
                            rv,
                            ad,
                        )
        else:
            row_diffs = []
            _collect_diffs(l_rows, r_rows, row_key, tol, row_diffs, stats)
            for fname, lv, rv, ad in row_diffs:
                race_had_diff = True
                record_field_diff(fname, race_idx, day, meeting, venue, race_no, None, None, None, lv, rv, ad)

        if race_had_diff:
            mismatched_races += 1

    by_field: dict[str, dict[str, Any]] = {}
    for fname, fa in sorted(
        field_acc.items(), key=lambda kv: (-len(kv[1]["races"]), -kv[1]["rows"], kv[0])
    ):
        deltas = fa["numeric_deltas"]
        entry: dict[str, Any] = {
            "races": len(fa["races"]),
            "rows": fa["rows"],
            "numeric_diffs": len(deltas),
            "non_numeric_diffs": fa["non_numeric_diffs"],
            "first_race_index": fa["first_race_index"],
            "first_date": fa["first_date"],
            "last_date": fa["last_date"],
            "first_meeting": fa["first_meeting"],
            "samples": fa["samples"],
        }
        if deltas:
            entry["min_abs_diff"] = min(deltas)
            entry["median_abs_diff"] = statistics.median(deltas)
            entry["mean_abs_diff"] = sum(deltas) / len(deltas)
            entry["max_abs_diff"] = max(deltas)
        by_field[fname] = entry

    by_date = [
        {
            "date": day,
            "mismatched_races": len(ba["races"]),
            "total_races": total_races_by_date[day],
            "mismatched_rows": len(ba["rows"]),
            "max_abs_diff": ba["max_abs_diff"],
            "fields": dict(sorted(ba["fields"].items(), key=lambda kv: (-kv[1], kv[0]))),
        }
        for day, ba in sorted(date_acc.items())
    ]

    by_venue = [
        {
            "venue": venue,
            "mismatched_races": len(ba["races"]),
            "total_races": total_races_by_venue[venue],
            "mismatched_rows": len(ba["rows"]),
            "max_abs_diff": ba["max_abs_diff"],
            "fields": dict(sorted(ba["fields"].items(), key=lambda kv: (-kv[1], kv[0]))),
        }
        for venue, ba in sorted(
            venue_acc.items(), key=lambda kv: (-len(kv[1]["races"]), -len(kv[1]["rows"]), kv[0])
        )
    ]

    all_dates = sorted({str(r.get("date") or "") for r in selected if r.get("date")})
    hints: list[str] = []
    pf_info = by_field.get("features.pace_figure_score")
    orig_info = by_field.get("pf_original")
    if pf_info and not orig_info:
        pf_max = pf_info.get("max_abs_diff")
        if pf_max is not None and pf_max <= 1e-5:
            hints.append(
                "features.pace_figure_score differs while pf_original matches identically and max_abs_diff <= 1e-5: "
                "consistent with cross-platform BLAS/LAPACK (np.linalg.solve) float64 drift flipping sb_full_time round(z, 6)."
            )
        else:
            hints.append(
                "features.pace_figure_score differs while pf_original matches identically: "
                "S2 (sb_full_time / AU_SB_FullTime_Events.json.gz) divergence, not L600. "
                "Check whether AU_SB_FullTime_Events.json.gz was rebuilt between local dump and pack."
            )
    elif pf_info and orig_info:
        hints.append(
            "Both features.pace_figure_score and pf_original differ: "
            "L600 input divergence (Formguide.md / refresh_pf_own_l600 / WC_PF_BACKFILL)."
        )
    if by_date and all_dates:
        first_bad_date = by_date[0]["date"]
        tail_dates = [d for d in all_dates if d >= first_bad_date]
        if first_bad_date > all_dates[0] and len(tail_dates) >= 3:
            tail_ratio = len(by_date) / len(tail_dates)
            if tail_ratio >= 0.8:
                hints.append(
                    f"Mismatches begin sharply on {first_bad_date} and affect {len(by_date)}/{len(tail_dates)} "
                    f"subsequent dev dates: consistent with a table rebuild adding an event dated just before {first_bad_date}."
                )

    ok = (
        order_matches
        and not missing_in_remote
        and not extra_in_remote
        and mismatched_races == 0
    )
    return {
        "ok": ok,
        "platform": platform,
        "window": "dev",
        "races": len(selected),
        "remote_races": len(remote),
        "dates": len(all_dates),
        "tolerance": tol,
        "max_abs_diff": stats["max_abs_diff"],
        "order_matches": order_matches,
        "missing_in_remote": missing_in_remote[:20],
        "missing_in_remote_count": len(missing_in_remote),
        "extra_in_remote": extra_in_remote[:20],
        "extra_in_remote_count": len(extra_in_remote),
        "matched_races": len(paired) - mismatched_races,
        "mismatched_races": mismatched_races,
        "total_rows": total_rows,
        "mismatched_rows": mismatched_rows,
        "mismatched_dates_count": len(by_date),
        "first_mismatch_date": by_date[0]["date"] if by_date else None,
        "last_mismatch_date": by_date[-1]["date"] if by_date else None,
        "by_field": by_field,
        "by_date": by_date,
        "by_venue": by_venue,
        "diagnosis_hints": hints,
    }


def _resolve_compare_dev_dates(
    platform: str,
    local_path: Path | str,
    dev_dates_path: Path | str | None = None,
) -> tuple[set[str], dict[str, Any]]:
    if dev_dates_path is not None:
        dates = json.loads(Path(dev_dates_path).read_text(encoding="utf-8"))
        if not isinstance(dates, list) or not all(isinstance(d, str) for d in dates):
            raise ValueError("dev dates must be a JSON list of strings")
        unique = sorted(set(dates))
        return set(unique), {
            "source": str(dev_dates_path),
            "dev_start": unique[0] if unique else None,
            "dev_end": unique[-1] if unique else None,
            "dev_dates_count": len(unique),
        }
    if platform == "au":
        part = au_dev_partition(from_dump=local_path)
        return set(part["dev_dates"]), {
            "source": "au_eval.date_partitions(local)",
            "dev_start": part["dev_start"],
            "dev_end": part["dev_end"],
            "holdout_start": part["holdout_start"],
            "dev_dates_count": len(part["dev_dates"]),
            "holdout_dates_excluded_count": len(part["holdout_dates"]),
        }
    if platform == "hkjc":
        part = hkjc_dev_partition()
        lo, hi = part["dev_start"], part["dev_end"]
        local_races = _load_dump_races(local_path, "hkjc")
        unique = sorted({r["date"] for r in local_races if lo <= str(r.get("date") or "") <= hi})
        return set(unique), {
            "source": "hkjc_replay_compare_v5.WIN['dev']",
            "dev_start": lo,
            "dev_end": hi,
            "holdout_start": part["holdout_start"],
            "dev_dates_count": len(unique),
        }
    raise ValueError(f"Unsupported platform: {platform!r}")


def evaluate_dev_ruler(
    base_path: Path | str,
    cand_path: Path | str,
    *,
    platform: str = "au",
    dev_dates: set[str] | list[str] | None = None,
    nnull: int = 200,
) -> dict[str, Any]:
    """Compute strictly dev-only ruler metrics (holdout dates are excluded before evaluation)."""
    if dev_dates is None:
        dev_set, split_meta = _resolve_compare_dev_dates(platform, base_path)
    else:
        dev_set = set(dev_dates)
        unique = sorted(dev_set)
        split_meta = {
            "source": "explicit",
            "dev_start": unique[0] if unique else None,
            "dev_end": unique[-1] if unique else None,
            "dev_dates_count": len(unique),
        }
    if not dev_set:
        raise ValueError("empty dev date list")

    base_all = _load_dump_races(base_path, platform)
    cand_all = _load_dump_races(cand_path, platform)
    base_dev = [r for r in base_all if isinstance(r, dict) and r.get("date") in dev_set]
    cand_dev = [r for r in cand_all if isinstance(r, dict) and r.get("date") in dev_set]
    if not base_dev or not cand_dev:
        raise ValueError("no dev races available for ruler evaluation")

    if platform == "au":
        llr = _import_au_logloss_ruler()
        mr = _import_market_ruler()
        eb = llr.eligible(base_dev)
        ec = llr.eligible(cand_dev)
        logloss_res = llr.evaluate(eb, ec, nnull=nnull, version=llr.CURRENT)
        market_res = mr.evaluate(base_dev, cand_dev, price_key="sp", since=AU_CLEAN_SINCE)
        return {
            "platform": "au",
            "window": "dev",
            "holdout_excluded": True,
            "split": split_meta,
            "dev_races_input": len(base_dev),
            "logloss_ruler": logloss_res,
            "market_ruler_sp": {
                "version": market_res.get("version"),
                "common_races": market_res.get("common_races"),
                "mismatched_races": market_res.get("mismatched_races"),
                "paired": market_res.get("paired"),
                "baseline_gap_to_market": (market_res.get("arms") or {})
                .get("baseline", {})
                .get("gap_to_market"),
                "candidate_gap_to_market": (market_res.get("arms") or {})
                .get("candidate", {})
                .get("gap_to_market"),
            },
        }

    if platform == "hkjc":
        import numpy as np  # noqa: PLC0415

        v5 = _import_hkjc_v5()
        B = {(r["meeting"], r["race"]): r for r in base_dev if "horses" in r}
        C = {(r["meeting"], r["race"]): r for r in cand_dev if "horses" in r}
        keys = sorted(set(B) & set(C))
        lo, hi = v5.WIN["dev"]
        devk = [k for k in sorted(B) if lo <= B[k]["date"] <= hi]
        test = v5.dev_scored_keys(B, keys)
        params = {}
        t2par = {}
        for ts in (2021, 2022, 2023):
            tr = [k for k in devk if v5.season(B[k]["date"]) < ts]
            tr_c = [k for k in tr if k in C]
            if not tr or not tr_c:
                continue
            params[ts] = (v5.fit([B[k] for k in tr]), v5.fit([C[k] for k in tr_c]))
            t2par[ts] = (v5.fit_top2(B, C, tr, False), v5.fit_top2(B, C, tr, True))
        scored_keys = [k for k in test if v5.season(B[k]["date"]) in params]
        if not scored_keys:
            return {
                "platform": "hkjc",
                "window": "dev",
                "holdout_excluded": True,
                "split": split_meta,
                "verdict": "REJECT",
                "reason": "no_scored_races",
                "races": 0,
            }
        rows = []
        for k in scored_keys:
            pb, pc = params[v5.season(B[k]["date"])]
            lb, n = v5.ll(B[k], pb)
            lc, _ = v5.ll(C[k], pc)
            rows.append({"k": k, "date": B[k]["date"], "dl": lc - lb, "n": n})
        days = sorted({r["date"] for r in rows})
        by_day = defaultdict(list)
        for i, r in enumerate(rows):
            by_day[r["date"]].append(i)
        dl = np.array([r["dl"] for r in rows], dtype=float)
        nn = np.array([r["n"] for r in rows], dtype=float)
        rng = np.random.default_rng(0)
        bs_l = np.array(
            [
                dl[ii].sum() / nn[ii].sum()
                for _ in range(v5.BOOTSTRAP)
                for ii in [np.concatenate([by_day[days[j]] for j in rng.integers(0, len(days), len(days))])]
            ]
        )
        d_ll = float(dl.sum() / nn.sum())
        null = []
        for _ in range(nnull):
            tot = 0.0
            for r in rows:
                k = r["k"]
                bh = {h["n"]: h for h in B[k]["horses"]}
                ch = {h["n"]: h for h in C[k]["horses"]}
                hs = [h for h in B[k]["horses"] if h["pos"]]
                dlt = np.array([ch[h["n"]]["raw"] - bh[h["n"]]["raw"] for h in hs])
                raws = np.array([h["raw"] for h in hs]) + rng.permutation(dlt)
                pb, pc = params[v5.season(B[k]["date"])]
                lnull, _ = v5.ll(B[k], pc, raws)
                lb, _ = v5.ll(B[k], pb)
                tot += lnull - lb
            null.append(tot / nn.sum())
        null_arr = np.array(null, dtype=float)
        guard = v5.evaluate_v52_guardrails(
            B, C, keys=scored_keys, top2_beta=lambda k: t2par[v5.season(B[k]["date"])]
        )
        pass1 = bool(np.percentile(bs_l, 97.5) < 0)
        pass3 = bool(len(null_arr) and (null_arr > d_ll).mean() >= 0.95)
        verdict = "PASS" if (pass1 and guard.get("passed") and pass3) else "REJECT"
        return {
            "platform": "hkjc",
            "window": "dev",
            "holdout_excluded": True,
            "split": split_meta,
            "verdict": verdict,
            "races": len(rows),
            "days": len(days),
            "dlogloss": [d_ll, float(np.percentile(bs_l, 2.5)), float(np.percentile(bs_l, 97.5))],
            "beats_null_share": float((null_arr > d_ll).mean()) if len(null_arr) else None,
            "guardrails": guard,
        }

    raise ValueError(f"Unsupported platform: {platform!r}")


# ---------------------------------------------------------------- CLI

def _cmd_pack(args) -> int:
    if args.platform == "au":
        res = pack_au(
            args.out,
            data_root=args.data_root,
            from_dump=args.from_dump,
            time_evidence_dir=args.time_evidence_dir,
            include_pf_backfill=not args.no_pf_backfill,
        )
    else:
        res = pack_hkjc(
            args.out,
            meeting_root=args.meeting_root,
            data_root=args.data_root,
            horses_archive=args.horses_archive,
            trials_table=args.hkjc_trials,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_build_job(args) -> int:
    res = build_job(
        args.pack,
        args.job_dir,
        arm=args.arm,
        extra_env=_parse_env_pairs(args.env),
        gpu=args.gpu,
        timeout=args.timeout,
        local_output=args.out,
        allow_dirty=args.allow_dirty,
        dry_run=args.dry_run,
        run=args.run,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_fetch(args) -> int:
    res = fetch(
        session=args.session,
        job_dir=args.job_dir,
        remote=args.remote,
        local_out=args.out,
        platform=args.platform,
        dev_dates_path=args.dev_dates,
        stop=args.stop,
        timeout=args.timeout,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_compare(args) -> int:
    dev_set, split_meta = _resolve_compare_dev_dates(args.platform, args.local, args.dev_dates)
    out: dict[str, Any] = {"platform": args.platform, "window": "dev", "split": split_meta}
    exit_code = 0
    if args.remote:
        if args.report:
            report = compare_report(
                args.local,
                args.remote,
                dev_set,
                tol=args.tol,
                platform=args.platform,
                max_samples=args.max_samples,
            )
            out["report"] = report
            out["ok"] = report["ok"]
            out.update(
                {
                    "races": report["races"],
                    "dates": report["dates"],
                    "tolerance": report["tolerance"],
                    "max_abs_diff": report["max_abs_diff"],
                }
            )
            if not report["ok"]:
                exit_code = 1
        else:
            parity = compare(args.local, args.remote, dev_set, tol=args.tol, platform=args.platform)
            out["parity"] = parity
            # Keep top-level convenience keys for simple callers expecting compare() keys
            out.update(
                {
                    "races": parity["races"],
                    "dates": parity["dates"],
                    "tolerance": parity["tolerance"],
                    "max_abs_diff": parity["max_abs_diff"],
                }
            )
    if args.cand:
        if args.remote_cand:
            if args.report:
                cand_report = compare_report(
                    args.cand,
                    args.remote_cand,
                    dev_set,
                    tol=args.tol,
                    platform=args.platform,
                    max_samples=args.max_samples,
                )
                out["cand_report"] = cand_report
                if not cand_report["ok"]:
                    exit_code = 1
            else:
                out["cand_parity"] = compare(
                    args.cand, args.remote_cand, dev_set, tol=args.tol, platform=args.platform
                )
        ruler_base = args.remote or args.local
        ruler_cand = args.remote_cand or args.cand
        out["dev_ruler"] = evaluate_dev_ruler(
            ruler_base,
            ruler_cand,
            platform=args.platform,
            dev_dates=dev_set,
            nnull=args.nnull,
        )
    if not args.remote and not args.cand:
        raise ValueError("compare requires --remote and/or --cand")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return exit_code


def _cmd_run(args) -> int:
    work = Path(args.work_dir).expanduser().resolve()
    pack_dir = work / "pack"
    job_dir = work / "job"
    if args.platform == "au":
        pack_res = pack_au(
            pack_dir,
            data_root=args.data_root,
            from_dump=args.local_base,
            time_evidence_dir=args.time_evidence_dir,
            include_pf_backfill=not args.no_pf_backfill,
        )
    else:
        pack_res = pack_hkjc(
            pack_dir,
            meeting_root=args.meeting_root,
            data_root=args.data_root,
            horses_archive=args.horses_archive,
            trials_table=args.hkjc_trials,
        )
    job_res = build_job(
        pack_dir,
        job_dir,
        arm=args.arm,
        extra_env=_parse_env_pairs(args.env),
        gpu=args.gpu,
        timeout=args.timeout,
        local_output=args.out,
        allow_dirty=args.allow_dirty,
        dry_run=args.dry_run,
        run=True,
    )
    summary: dict[str, Any] = {"pack": pack_res, "job": job_res}
    if not args.dry_run and args.local_base:
        dev_dates = set(json.loads(Path(pack_res["dev_dates_file"]).read_text(encoding="utf-8")))
        summary["parity"] = compare(
            args.local_base,
            job_res["local_output"],
            dev_dates,
            tol=args.tol,
            platform=args.platform,
        )
        if args.local_cand:
            summary["dev_ruler"] = evaluate_dev_ruler(
                job_res["local_output"],
                args.local_cand,
                platform=args.platform,
                dev_dates=dev_dates,
                nnull=args.nnull,
            )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _pin_clean_head() -> str:
    """入隊檢查要行十幾分鐘；開頭就固定版本，之後有人 commit 都唔會換 code。"""
    import colab_job
    if colab_job.git(REPO_ROOT, 'status', '--porcelain', '--untracked-files=normal', '--', *HKJC_REPO_BUNDLE):
        raise ValueError('回放 code 有未 commit 改動，請先 commit 或者用 --repo-commit')
    return colab_job.git(REPO_ROOT, 'rev-parse', 'HEAD').decode().strip()


def _cmd_enqueue(args):
    import colab_queue
    manifest = json.loads((Path(args.pack) / 'manifest.json').read_text(encoding='utf-8'))
    if manifest['platform'] == 'au':
        raise ValueError('AU 回放暫時唔准入自動隊列，要另外批')
    commit = args.repo_commit or _pin_clean_head()
    corpus = manifest['corpus_dir']
    expected_members = colab_queue.hashes({'script': __file__, 'input_dir': [corpus]})[1:]
    job_dir = Path(args.job_dir).expanduser().resolve() / uuid.uuid4().hex
    job_dir.mkdir(parents=True, exist_ok=False)
    spec = build_job(args.pack, job_dir, arm=args.arm, extra_env=_parse_env_pairs(args.env),
                     gpu=args.gpu, timeout=args.timeout, manifest=manifest, freeze_dates=True)
    inputs = ([spec['arm']] if spec['arm'] else []) + [spec['dev_dates_file']]
    job = dict(script=spec['remote_runner'], input=inputs,
               input_dir=[spec['corpus_dir']], repo_bundle=spec['repo_bundle'],
               repo_commit=commit, holdout_after=spec['dev_end'],
               hkjc_static_metadata=spec['platform'] == 'hkjc', output=[spec['remote_output']],
               gpu=args.gpu, timeout=args.timeout)
    old = Path.cwd()
    try:
        os.chdir(REPO_ROOT)
        q = colab_queue.Queue()
        ident = q.add(job, args.title, args.priority,
                      (args.timeout + 600) / 3600 * colab_queue.RATES[args.gpu],
                      args.max_attempts, args.id, expected_members=expected_members)
    finally:
        os.chdir(old)
    print(f"已入隊 {ident}；結果位置：{q.root / 'results' / ident / 'attempt-N'}")
    return 0


def _cmd_collect(args):
    import colab_queue
    q = colab_queue.Queue()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', args.id):
        raise ValueError('invalid id')
    path = q.root / 'done' / (args.id + '.json')
    if not path.is_file():
        raise ValueError('任務未完成或不在 done')
    item = json.loads(path.read_text(encoding='utf-8'))
    outputs = item.get('outputs', [])
    if len(outputs) != 1 or not q.outputs_ok(item, {'outputs': outputs}):
        raise ValueError('結果缺失或 sha256 不符')
    job = item['args']
    remote = job['output'][0]
    if remote != '/content/hkjc_dev_replay.jsonl':
        raise ValueError('不支援或不明嘅回放結果')
    # The last direct input is the frozen dev-date list from enqueue.
    dates_file = job['input'][-1]
    expected = q.expected_hashes(item)
    date_entry = next((x for x in expected if x.get('path') == dates_file and 'input_dir' not in x), None)
    raw = Path(dates_file).read_bytes()
    if not date_entry or hashlib.sha256(raw).hexdigest() != date_entry['sha256']:
        raise ValueError('dev dates 缺失或 sha256 不符')
    dates = json.loads(raw)
    if not isinstance(dates, list) or any(not isinstance(d, str) or dt.date.fromisoformat(d) > dt.date.fromisoformat(job['holdout_after']) for d in dates):
        raise ValueError('dev dates 無效')
    dest = Path(args.out).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix='.' + dest.name + '.', dir=str(dest.parent))
    try:
        with os.fdopen(fd, 'wb') as target, Path(outputs[0]['path']).open('rb') as source:
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
        temp = Path(temp_name)
        if _sha256(temp) != outputs[0]['sha256']:
            raise ValueError('結果 sha256 不符')
        rows = []
        errors = []
        with temp.open(encoding='utf-8') as source:
            for number, line in enumerate(source, 1):
                if not line.strip():
                    raise ValueError(f'empty JSONL line {number}')
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f'JSONL line {number} is not an object')
                if 'error' in row:
                    errors.append((number, row))
                rows.append(row)
        if errors:
            raise ValueError(f'queue output has {len(errors)} error rows; first: {errors[0]}')
        if not rows:
            raise ValueError('queue output contains no races')
        _assert_dev_only_races(rows, set(dates), 'queue output')
        # 只得日期嘅列唔算有效回放：要有場次同逐匹有限評分（--dump-matrix 格式），馬號同場唯一。
        # 去重用 (meeting, race)，同下游比較器建字典嘅鍵一樣。
        seen = set()
        for number, row in enumerate(rows, 1):
            horses, meeting, race = row.get('horses'), row.get('meeting'), row.get('race')
            if (not isinstance(meeting, str) or not re.fullmatch(re.escape(str(row.get('date'))) + r'_\w+', meeting)
                    or type(race) is not int or race < 1 or not isinstance(horses, list) or not horses
                    or any(not isinstance(h, dict) or type(h.get('n')) is not int or h['n'] < 1
                           or type(h.get('raw')) not in (int, float) or not math.isfinite(h['raw'])
                           for h in horses)
                    or len({h['n'] for h in horses}) != len(horses)):
                raise ValueError(f'JSONL line {number} has no valid race data')
            if (meeting, race) in seen:
                raise ValueError(f'JSONL line {number} repeats race {(meeting, race)}')
            seen.add((meeting, race))
        os.replace(temp, dest)
    finally:
        Path(temp_name).unlink(missing_ok=True)
    covered = {r['date'] for r in rows}
    print(f'已驗證並收取：{dest}（{len(rows)} 場，{len(covered)}／{len(set(dates))} 個 dev 賽日）')
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_pack = sub.add_parser("pack", help="Pack dev-only corpus with per-file holdout verification")
    p_pack.add_argument("--platform", choices=["au", "hkjc"], required=True)
    p_pack.add_argument("--out", required=True, help="Output directory for dev pack")
    p_pack.add_argument("--data-root", default=None, help="Override AU_RACING or HK_RACING root")
    p_pack.add_argument("--from-dump", default=None, help="AU: derive date_partitions() from dump JSON")
    p_pack.add_argument("--time-evidence-dir", default=None, help="AU: override AU_Racing_Time_Evidence dir")
    p_pack.add_argument("--no-pf-backfill", action="store_true", help="AU: omit PF backfill cache")
    p_pack.add_argument("--meeting-root", default=None, help="HKJC: override replay meeting root")
    p_pack.add_argument("--horses-archive", default=None, help="HKJC: override parsed/horses.jsonl.gz")
    p_pack.add_argument("--hkjc-trials", default=None, help="HKJC: full barrier_trials.json (live one is 6-col before 2024-08)")

    p_job = sub.add_parser("build-job", help="Build self-contained Colab job dir + CLI command")
    p_job.add_argument("--pack", required=True, help="Verified dev pack directory")
    p_job.add_argument("--job-dir", required=True, help="Output self-contained job directory")
    p_job.add_argument("--arm", default=None, help="Optional candidate arm.py with apply()")
    p_job.add_argument("--env", action="append", default=[], help="Extra env KEY=VAL for Colab runner")
    p_job.add_argument("--gpu", choices=["none", "T4", "L4", "A100", "G4"], default="none")
    p_job.add_argument("--timeout", type=int, default=3600)
    p_job.add_argument("--out", default=None, help="Local path for downloaded replay artifact")
    p_job.add_argument("--allow-dirty", action="store_true")
    p_job.add_argument("--dry-run", action="store_true")
    p_job.add_argument("--run", action="store_true", help="Execute immediately via colab_job.py")

    p_enqueue = sub.add_parser('enqueue', help='Queue a verified replay')
    p_enqueue.add_argument('--pack', required=True)
    p_enqueue.add_argument('--job-dir', required=True)
    p_enqueue.add_argument('--arm')
    p_enqueue.add_argument('--env', action='append', default=[])
    p_enqueue.add_argument('--gpu', choices=['none', 'T4', 'L4', 'A100', 'G4'], default='none')
    p_enqueue.add_argument('--timeout', type=int, default=14000)
    p_enqueue.add_argument('--title', required=True)
    p_enqueue.add_argument('--priority', type=int, default=0)
    p_enqueue.add_argument('--max-attempts', type=int, default=2)
    p_enqueue.add_argument('--id')
    p_enqueue.add_argument('--repo-commit')
    p_collect = sub.add_parser('collect', help='Verify and collect a completed queue replay')
    p_collect.add_argument('--id', required=True)
    p_collect.add_argument('--out', required=True)

    p_fetch = sub.add_parser("fetch", help="Download replay artifact from Colab session and verify dev-only")
    p_fetch.add_argument("--session", required=True, help="Colab session id")
    p_fetch.add_argument("--job-dir", default=None, help="Job dir containing job_spec.json")
    p_fetch.add_argument("--remote", default=None, help="Remote /content/... path")
    p_fetch.add_argument("--out", default=None, help="Local destination path")
    p_fetch.add_argument("--platform", choices=["au", "hkjc"], default=None)
    p_fetch.add_argument("--dev-dates", default=None, help="JSON list of allowed dev dates")
    p_fetch.add_argument("--stop", action="store_true", help="Stop Colab session after download")
    p_fetch.add_argument("--timeout", type=int, default=300)

    p_cmp = sub.add_parser("compare", help="Compare dev dumps (1e-9) and/or report dev-only ruler")
    p_cmp.add_argument("--platform", choices=["au", "hkjc"], default="au")
    p_cmp.add_argument("--local", required=True, help="Local baseline dump (.json or .jsonl)")
    p_cmp.add_argument("--remote", default=None, help="Remote Colab dev dump to check 1e-9 parity")
    p_cmp.add_argument("--cand", default=None, help="Candidate dump for dev-only ruler")
    p_cmp.add_argument("--remote-cand", default=None, help="Remote Colab candidate dev dump")
    p_cmp.add_argument("--dev-dates", default=None, help="Optional frozen JSON list of dev dates")
    p_cmp.add_argument("--tol", type=float, default=DEFAULT_TOLERANCE)
    p_cmp.add_argument("--nnull", type=int, default=200)
    p_cmp.add_argument(
        "--report",
        action="store_true",
        help="Collect full per-field/date/venue mismatch statistics instead of raising on first diff",
    )
    p_cmp.add_argument(
        "--max-samples",
        type=int,
        default=5,
        help="Max sample mismatch rows per field in --report output",
    )

    p_run = sub.add_parser("run", help="One-command pack -> build-job --run -> optional dev compare")
    p_run.add_argument("--platform", choices=["au", "hkjc"], required=True)
    p_run.add_argument("--work-dir", required=True, help="Working directory for pack/ and job/")
    p_run.add_argument("--data-root", default=None)
    p_run.add_argument("--time-evidence-dir", default=None)
    p_run.add_argument("--no-pf-backfill", action="store_true")
    p_run.add_argument("--meeting-root", default=None)
    p_run.add_argument("--horses-archive", default=None)
    p_run.add_argument("--hkjc-trials", default=None)
    p_run.add_argument("--arm", default=None)
    p_run.add_argument("--env", action="append", default=[])
    p_run.add_argument("--gpu", choices=["none", "T4", "L4", "A100", "G4"], default="none")
    p_run.add_argument("--timeout", type=int, default=3600)
    p_run.add_argument("--out", default=None)
    p_run.add_argument("--allow-dirty", action="store_true")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--local-base", default=None, help="Local baseline dump for 1e-9 dev parity")
    p_run.add_argument("--local-cand", default=None, help="Local candidate dump for dev-only ruler")
    p_run.add_argument("--tol", type=float, default=DEFAULT_TOLERANCE)
    p_run.add_argument("--nnull", type=int, default=200)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "enqueue": _cmd_enqueue,
        "collect": _cmd_collect,
        "pack": _cmd_pack,
        "build-job": _cmd_build_job,
        "fetch": _cmd_fetch,
        "compare": _cmd_compare,
        "run": _cmd_run,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
