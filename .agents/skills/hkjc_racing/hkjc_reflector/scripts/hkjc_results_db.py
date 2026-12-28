#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
import sys as _sys; _sys.path.insert(0, str(ROOT))
from wongchoi_paths import HK_RACING, HORSE_RACE_ANALYSIS
for _extra in (ROOT / ".agents/skills/shared_racing", ROOT / ".agents/skills/hkjc_racing/hkjc_daily_auto"):
    if str(_extra) not in _sys.path:
        _sys.path.append(str(_extra))
from eval_metrics import complete_top_three  # noqa: E402
from hkjc_result_position import result_position  # noqa: E402
from pit_sources import strict_venue_key, venue_key  # noqa: E402

LEGACY_ANALYSIS_DB = HORSE_RACE_ANALYSIS
HK_RACING_ANALYSIS_DB = HK_RACING
CANONICAL_RESULTS_DB = HK_RACING_ANALYSIS_DB / "HKJC_Race_Results_Database"
LEGACY_RESULTS_DB = LEGACY_ANALYSIS_DB / "HKJC_Race_Results_Database"


def _first_existing_path(candidates: list[Path], default: Path) -> Path:
    for path in candidates:
        if path.exists():
            return path
    return default


def get_results_database_root() -> Path:
    return _first_existing_path(
        [CANONICAL_RESULTS_DB, LEGACY_RESULTS_DB],
        CANONICAL_RESULTS_DB,
    )


def get_analysis_archive_root() -> Path:
    return _first_existing_path(
        [HK_RACING_ANALYSIS_DB, LEGACY_ANALYSIS_DB],
        HK_RACING_ANALYSIS_DB,
    )


SEASON_DIR_RE = re.compile(r"^hkjc results (\d{4}) (\d{2})$")
# HK racing runs September -> mid-July; nothing is scheduled in August, so any
# month from August onward belongs to the season that is about to start.
SEASON_START_MONTH = 8


def season_folder_name(value) -> str:
    """`date(2026, 9, 6)` -> `hkjc results 2026 27`.

    The season roots used to be a hardcoded pair (`2024 25`, `2025 26`), so the
    2026/27 season opening on 2026-09-06 would have been invisible to every
    consumer of this module -- results written, never found, and silently
    excluded from the comprehensive stats the live priors read.
    """
    if isinstance(value, str):
        value = date.fromisoformat(value[:10])
    start = value.year if value.month >= SEASON_START_MONTH else value.year - 1
    return f"hkjc results {start} {(start + 1) % 100:02d}"


def get_season_results_roots() -> list[Path]:
    """Every season folder that exists, oldest first."""
    root = get_results_database_root()
    if not root.exists():
        return []
    return sorted(
        (path for path in root.iterdir()
         if path.is_dir() and SEASON_DIR_RE.match(path.name)),
        key=lambda path: path.name,
    )


def get_comprehensive_stats_root() -> Path:
    root = get_results_database_root()
    candidates = [
        root / "comprehensive_stats",
        root / "comprehensive_stats" / "Full",
    ]
    for path in candidates:
        if path.exists():
            return path if path.name == "comprehensive_stats" else path.parent
    return root / "comprehensive_stats"


def get_season_csvs() -> list[Path]:
    root = get_results_database_root()
    return [
        root / "comprehensive_stats" / "24_25" / "race_results_24_25.csv",
        root / "comprehensive_stats" / "25_26" / "race_results_25_26.csv",
    ]


def get_full_results_csv() -> Path:
    root = get_results_database_root()
    return root / "comprehensive_stats" / "Full" / "race_results_Full.csv"


def get_combo_priors_csv() -> Path:
    root = get_results_database_root()
    return root / "comprehensive_stats" / "Full" / "general_pre_race_priors" / "jockey_trainer_combo_priors.csv"


def build_results_index(results_roots: list[Path] | None = None) -> dict[str, Path]:
    roots = results_roots if results_roots is not None else get_season_results_roots()
    index: dict[str, Path] = {}
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("full_day_results.json"):
            date_dir = path.parent.name
            index.setdefault(date_dir, path)
    return index


def find_meeting_results_file(meeting_dir: Path, results_roots: list[Path] | None = None) -> Path | None:
    local_candidates = sorted(meeting_dir.glob("*全日賽果.json"))
    if local_candidates:
        return local_candidates[0]

    date = meeting_dir.name[:10]
    return build_results_index(results_roots).get(date)


def ensure_results_database_dirs() -> dict[str, Path]:
    root = get_results_database_root()
    season_24 = root / "hkjc results 2024 25"
    season_25 = root / "hkjc results 2025 26"
    stats = root / "comprehensive_stats"
    for path in (root, season_24, season_25, stats):
        path.mkdir(parents=True, exist_ok=True)
    return {
        "root": root,
        "season_24_25": season_24,
        "season_25_26": season_25,
        "stats": stats,
    }


def load_full_day_results(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


MEETING_RESULTS_GLOB = "*全日賽果.json"
CANONICAL_RESULTS_NAME = "full_day_results.json"
SUPERSEDED_DIR = "_superseded"


def valid_races(payload: dict) -> set[str]:
    """逐場判有效：非 provisional、頭三名次完整（平頭、退出、`---` 照現有口徑）。一場唔齊只係嗰場唔算。"""
    valid = set()
    for key, race in (payload or {}).items():
        if not isinstance(race, dict) or race.get("provisional") or not isinstance(race.get("results"), list):
            continue
        rows = [{"horse_no": row.get("horse_no"), "placing": result_position(row.get("pos")) or 99,
                 "pos_text": str(row.get("pos") or "")} for row in race["results"] if isinstance(row, dict)]
        if complete_top_three(rows):
            valid.add(str(key))
    return valid


def results_output_path(target: Path, day: str, venue: str) -> Path:
    target = Path(target)
    if target.match(MEETING_RESULTS_GLOB):
        name = {"沙田": "ShaTin", "跑馬地": "HappyValley"}.get(strict_venue_key(venue))
        if not name:
            raise ValueError(f"未知賽事場地：{venue}")
        return target.parent / f"{day}_{name}_全日賽果.json"
    return target


def install_results(target: Path, payload: dict, *, day=None, venue=None) -> bool:
    """同一賽日只得一份正式賽果檔（`target`，同名同位）；回 True = 寫咗。

    已有檔：只補佢未有效嘅場次（原件有效場次、原件有而今次冇嘅場次全部照留）；
    冇新增有效場次就唔郁。有就原子取代，舊檔移入 `_superseded/`，副檔名唔係 .json，所有讀者都掃唔到。"""
    if payload == {}:
        return False
    target = Path(target)
    folder = target.parent
    existing = sorted(folder.glob(MEETING_RESULTS_GLOB if target.match(MEETING_RESULTS_GLOB) else target.name))
    if len(existing) > 1:
        raise ValueError(f"同一賽日有多份賽果檔，唔知用邊份：{[p.name for p in existing]}")
    old_path = existing[0] if existing else None
    try:
        old = load_full_day_results(old_path) if old_path else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        old = {}
    if not isinstance(old, dict):
        old = {}
    day = day or target.parent.name[:10]
    venue = venue or venue_key(target.parent.name)
    venue = strict_venue_key(venue)
    if venue not in {"沙田", "跑馬地"}:
        raise ValueError(f"未知賽事場地：{venue}")
    target = results_output_path(target, day, venue)
    for document in (old, payload):
        if not isinstance(document, dict):
            raise ValueError("賽果頂層必須係 object")
        for key, race in document.items():
            if (not isinstance(race, dict) or race.get("racedate") != day
                    or strict_venue_key(race.get("venue")) != venue
                    or str(race.get("race_no")) != str(key)):
                raise ValueError(f"賽果身份不符：{key}")
            race["venue"] = {"沙田": "ShaTin", "跑馬地": "HappyValley"}[venue]
    have, fresh = valid_races(old), valid_races(payload)
    def positions(race):
        return {str(row['horse_no']).strip(): result_position(row.get('pos')) or str(row.get('pos') or '').strip().casefold()
                for row in race['results'] if isinstance(row, dict) and row.get('horse_no') and row.get('pos')}
    old_by_key = {str(k): v for k, v in old.items()}
    new_by_key = {str(k): v for k, v in payload.items()}
    for key in have & fresh:
        previous, current = positions(old_by_key[key]), positions(new_by_key[key])
        if any(previous[n] != current[n] for n in previous.keys() & current.keys()):
            raise ValueError(f"R{key} 賽果名次衝突，保留原件")
    added = {key: race for key, race in payload.items() if str(key) in fresh and str(key) not in have}
    for key in have & fresh:
        previous, current = positions(old_by_key[key]), positions(new_by_key[key])
        def numbers(race):
            return {str(row['horse_no']).strip() for row in race['results']
                    if isinstance(row, dict) and row.get('horse_no')}
        if (numbers(old_by_key[key]) < numbers(new_by_key[key])
                and all(current.get(n) == pos for n, pos in previous.items())):
            added[key] = new_by_key[key]
    if not added:
        if not have:
            raise ValueError("冇有效賽果場次可安裝")
        return False
    merged = dict(sorted({**{k: v for k, v in old.items() if str(k) in have}, **added}.items(), key=lambda kv: (len(str(kv[0])), str(kv[0]))))
    folder.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, suffix=".tmp", delete=False)
    temp = Path(handle.name)
    try:
        with handle:
            json.dump(merged, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        if old_path:
            keep = folder / SUPERSEDED_DIR
            keep.mkdir(exist_ok=True)
            os.link(old_path, keep / f"{old_path.name}.{datetime.now():%Y%m%dT%H%M%S%f}.superseded")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    if old_path and not old_path.samefile(target):
        old_path.unlink()
    return True


def sync_meeting_results(meeting_dir: Path) -> dict:
    """Copy one meeting's extracted results into the canonical results database.

    The reflector already writes `<date>_<venue>_全日賽果.json` into the meeting
    folder for every meeting that runs, but nothing in the daily automation ever
    copied it into `HKJC_Race_Results_Database`: the only writer in the repo was
    a one-off migration script. Measured 2026-09-04: five meetings had results on
    disk and no database entry, including the most recent one (2026-07-12), and
    `comprehensive_stats` -- which `live_priors` reads for HKJC scoring -- had not
    been rebuilt since 2026-07-14.
    """
    meeting_dir = Path(meeting_dir)
    sources = sorted(meeting_dir.glob(MEETING_RESULTS_GLOB))
    if not sources:
        return {"status": "no_results", "meeting": meeting_dir.name, "copied": 0}
    source = sources[0]
    meeting_date = source.name[:10]
    try:
        date.fromisoformat(meeting_date)
    except ValueError:
        return {"status": "unparsable_date", "meeting": meeting_dir.name, "copied": 0}
    target_dir = get_results_database_root() / season_folder_name(meeting_date) / meeting_date
    # Only the canonical name. Writing the dated name as well left two identical
    # copies per day, and any `*/*.json` reader counted every race twice
    # (EXP-20261110-07: 350 races, 2026-05 onward). 本地補抓更齊就同一規則取代資料庫檔。
    copied = int(install_results(target_dir / CANONICAL_RESULTS_NAME, load_full_day_results(source), day=meeting_date, venue=venue_key(meeting_dir.name)))
    return {"status": "ok" if copied else "already_present",
            "meeting": meeting_dir.name, "date": meeting_date,
            "season": season_folder_name(meeting_date),
            "target": str(target_dir), "copied": copied}
