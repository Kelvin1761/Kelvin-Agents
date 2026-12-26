#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import os
import tempfile
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
import sys as _sys; _sys.path.insert(0, str(ROOT))
from wongchoi_paths import HK_RACING, HORSE_RACE_ANALYSIS, is_materialized_file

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


def _load_valid_results_dict(path: Path) -> dict:
    if not is_materialized_file(path):
        raise ValueError(f"unreadable or empty official results file: {path}")
    try:
        payload = load_full_day_results(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"corrupt official results file {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"invalid official results payload in {path}: expected JSON object")
    return payload



def build_results_index(results_roots: list[Path] | None = None) -> dict[str, Path]:
    roots = results_roots if results_roots is not None else get_season_results_roots()
    index: dict[str, Path] = {}
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob(CANONICAL_RESULTS_NAME)):
            if not is_materialized_file(path):
                print(f"⚠️ hkjc_results_db: 賽果檔未落地或讀唔到，略過：{path}", file=_sys.stderr)
                continue
            date_dir = path.parent.name
            index.setdefault(date_dir, path)
    return index


def find_meeting_results_file(meeting_dir: Path, results_roots: list[Path] | None = None) -> Path | None:
    meeting_dir = Path(meeting_dir)
    local_candidates = sorted(meeting_dir.glob(MEETING_RESULTS_GLOB))
    if len(local_candidates) > 1:
        names = ", ".join(path.name for path in local_candidates)
        raise ValueError(f"ambiguous official results in {meeting_dir}: {names}")
    if local_candidates:
        candidate = local_candidates[0]
        _load_valid_results_dict(candidate)
        return candidate

    meeting_date = meeting_dir.name[:10]
    indexed = build_results_index(results_roots).get(meeting_date)
    if indexed is not None:
        _load_valid_results_dict(indexed)
    return indexed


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


def _link_new(raw: bytes, target: Path) -> bool:
    """原子寫入新檔；目標已存在回 False，永不覆寫。"""
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
            try:
                os.link(temp, target)
                return True
            except FileExistsError:
                return False
        finally:
            temp.unlink(missing_ok=True)


def copy_results_exclusive(source: Path, target: Path) -> bool:
    """Publish complete bytes without replacing any existing historical file."""
    raw = source.read_bytes()
    if _link_new(raw, target):
        return True
    if target.read_bytes() != raw:
        raise RuntimeError(f'賽果資料庫已有不同歷史檔，拒絕覆寫: {target}')
    return False


def publish_verified(verified, target_dir: Path) -> bool:
    """寫入已驗證原文（唔再由來源重讀）。舊檔唔同：驗證器已確認冇衝突，即係舊檔未齊，
    另存 `full_day_results.補抓N.json`，舊檔原封不動。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    target, n = target_dir / CANONICAL_RESULTS_NAME, 0
    while not _link_new(verified.raw, target):
        if target.read_bytes() == verified.raw:
            return False
        n += 1
        target = target_dir / f"full_day_results.補抓{n}.json"
    return True


def _verifier():
    daily = ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto'
    if str(daily) not in _sys.path:
        _sys.path.insert(0, str(daily))
    import hkjc_verified_results
    return hkjc_verified_results


def sync_meeting_results(meeting_dir: Path, *, overwrite: bool = False) -> dict:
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
    check = _verifier()
    meeting_date, venue = check.folder_request(meeting_dir)
    if not meeting_date:
        return {"status": "unparsable_date", "meeting": meeting_dir.name, "copied": 0}
    # 驗證時連埋資料庫現有版本一齊核對：入庫衝突要喺寫入之前發現
    verified = check.load_verified_results(meeting_date, venue, meeting_dir=meeting_dir,
                                           db_roots=get_season_results_roots())
    if not verified.complete:
        status = "no_results" if verified.reason == check.NO_RESULTS else verified.status
        return {"status": status, "meeting": meeting_dir.name, "copied": 0, "reason": verified.reason}
    target_dir = get_results_database_root() / season_folder_name(meeting_date) / meeting_date
    # Only the canonical name. Writing the dated name as well left two identical
    # copies per day, and any `*/*.json` reader counted every race twice
    # (EXP-20261110-07: 350 races, 2026-05 onward).
    copied = int(publish_verified(verified, target_dir))
    return {"status": "ok" if copied else "already_present",
            "meeting": meeting_dir.name, "date": meeting_date,
            "season": season_folder_name(meeting_date),
            "target": str(target_dir), "copied": copied}
