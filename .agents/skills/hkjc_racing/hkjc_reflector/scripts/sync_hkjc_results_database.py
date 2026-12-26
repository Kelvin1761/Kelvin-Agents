#!/usr/bin/env python3
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from hkjc_results_db import (
    ROOT,
    SEASON_DIR_RE,
    _verifier,
    ensure_results_database_dirs,
    get_analysis_archive_root,
    get_results_database_root,
    copy_results_exclusive,
    publish_verified,
)


def infer_season_bucket(date_text: str) -> str:
    year = int(date_text[:4])
    month = int(date_text[5:7])
    if month >= 9:
        return f"hkjc results {year} {str(year + 1)[-2:]}"
    return f"hkjc results {year - 1} {str(year)[-2:]}"


def sync_meeting_results(meeting_dir: Path, dry_run: bool = False) -> list[tuple[Path, Path]]:
    copied: list[tuple[Path, Path]] = []
    if not meeting_dir.exists():
        return copied
    check = _verifier()
    date_text, venue = check.folder_request(meeting_dir)
    if not date_text:
        return copied
    db_dirs = ensure_results_database_dirs()
    season_dir = db_dirs["root"] / infer_season_bucket(date_text) / date_text
    root = Path(db_dirs["root"])
    roots = [p for p in root.iterdir() if p.is_dir() and SEASON_DIR_RE.match(p.name)] if root.is_dir() else []
    verified = check.load_verified_results(date_text, venue, meeting_dir=meeting_dir, db_roots=roots)
    if not verified.complete:
        if verified.reason == check.NO_RESULTS:
            return copied
        raise RuntimeError(f"HKJC 賽果{'衝突' if verified.status == check.CONFLICT else '未齊'}，唔入庫：{verified.reason}")

    # .json / .md go in under the canonical name only. Also writing the dated
    # name left two identical copies per day, and `*/*.json` readers counted
    # every race twice (EXP-20261110-07: 350 races, 2026-05 onward).
    # JSON 只寫已驗證嗰份原文；其他附件照舊複製。
    copied.append((verified.path, season_dir / "full_day_results.json"))
    if not dry_run:
        publish_verified(verified, season_dir)
    for source in sorted(meeting_dir.glob("*全日賽果.*")):
        suffix = source.suffix.lower()
        if suffix == ".json":
            continue
        if suffix == ".md":
            dest = season_dir / "full_day_results.md"
        else:
            dest = season_dir / source.name.replace("沙田", "ShaTin").replace("跑馬地", "HappyValley")
        copied.append((source, dest))
        if not dry_run:
            season_dir.mkdir(parents=True, exist_ok=True)
            copy_results_exclusive(source, dest)
    return copied


def sync_all_hkjc_meetings(dry_run: bool = False, skipped: list | None = None) -> list[tuple[Path, Path]]:
    archive_root = get_analysis_archive_root()
    copied: list[tuple[Path, Path]] = []
    if not archive_root.exists():
        return copied
    for meeting_dir in sorted(archive_root.iterdir()):
        if not meeting_dir.is_dir():
            continue
        name = meeting_dir.name
        if "ShaTin" not in name and "HappyValley" not in name and "Sha_Tin" not in name:
            continue
        try:
            copied.extend(sync_meeting_results(meeting_dir, dry_run=dry_run))
        except RuntimeError as exc:
            # 一日唔過關唔阻其他日；列出嚟，唔靜靜略過
            if skipped is None:
                raise
            skipped.append((meeting_dir.name, str(exc)))
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync HKJC meeting result files into canonical HKJC race results database")
    parser.add_argument("--meeting-dir", help="Specific HKJC meeting directory to sync")
    parser.add_argument("--dry-run", action="store_true", help="Show planned copies without writing")
    args = parser.parse_args()

    get_results_database_root()
    skipped: list = []
    if args.meeting_dir:
        copies = sync_meeting_results(Path(args.meeting_dir), dry_run=args.dry_run)
    else:
        copies = sync_all_hkjc_meetings(dry_run=args.dry_run, skipped=skipped)

    print(f"HKJC results database root: {ensure_results_database_dirs()['root']}")
    print(f"Copied files: {len(copies)}")
    for src, dst in copies[:20]:
        print(f"- {src} -> {dst}")
    if len(copies) > 20:
        print(f"... and {len(copies) - 20} more")
    for name, reason in skipped:
        print(f"⚠️ 未入庫 {name}: {reason}", file=sys.stderr)
    return 1 if skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
