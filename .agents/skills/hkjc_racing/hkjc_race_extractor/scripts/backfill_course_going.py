"""補返賽果檔缺咗嘅 `course`（賽道）同 `going`（場地狀況）（Kelvin 2026-11-29「修埋佢」，EXP-20261127-80 揭出）。

`fast_extract_results.py` 2026-10-10（d2f581d91）先開始寫呢兩欄；之前寫好嘅
`HKJC_Race_Results_Database/hkjc results */<日>/full_day_results.json`（2024-09 → 2026-10-07）從來冇補，
所以凡係只睇 `course` 判全天候嘅 code（`performance_figure`、研究腳本）都將嗰段時間 168+ 場全天候當咗草地。

兩欄其實一直寫喺 `sectional_times` 表頭，所以只係用寫入端**同一個** `race_conditions` 解析返出嚟
（一樣嘢一個標準）。只補缺咗或者係空嘅欄，已有嘅值唔郁；可以重跑。

用法：
  python3 backfill_course_going.py --dry-run            # 先睇會補幾多
  python3 backfill_course_going.py --backup-dir <外置碟路徑>   # 補之前將改動嘅檔抄一份
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fast_extract_results import race_conditions  # noqa: E402


def _header_text(race: dict) -> str:
    return " ".join(str(cell) for row in race.get("sectional_times") or [] if isinstance(row, list) for cell in row)


def fill_race(race: dict) -> dict:
    """回傳今場補咗咩（冇就 {}）；直接改 race。"""
    going, course = race_conditions(_header_text(race))
    added = {}
    for key, value in (("course", course), ("going", going)):
        if value and not race.get(key):
            race[key] = value
            added[key] = value
    return added


def fill_file(path: Path, *, dry_run: bool = False, backup_dir: Path | None = None, root: Path | None = None) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {"races": 0, "filled": 0, "awt": 0}
    filled = awt = 0
    for race in payload.values():
        if not isinstance(race, dict):
            continue
        added = fill_race(race)
        filled += bool(added)
        awt += "全天候" in str(added.get("course") or "")
    if filled and not dry_run:
        if backup_dir is not None:
            target = backup_dir / path.relative_to(root or path.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copy2(path, target)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return {"races": len(payload), "filled": filled, "awt": awt}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, help="HKJC_Race_Results_Database（預設跟 wongchoi_paths）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--backup-dir", type=Path)
    args = ap.parse_args(argv)
    root = args.root
    if root is None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
        from wongchoi_paths import HK_RACING
        root = Path(HK_RACING) / "HKJC_Race_Results_Database"
    if args.backup_dir and not args.dry_run and not args.backup_dir.parent.exists():
        print(f"備份位置唔存在（外置碟有冇掛載？）：{args.backup_dir}", file=sys.stderr)
        return 2
    total = {"files": 0, "races": 0, "filled": 0, "awt": 0}
    for path in sorted(root.glob("hkjc results */*/full_day_results.json")):
        r = fill_file(path, dry_run=args.dry_run, backup_dir=args.backup_dir, root=root)
        total["files"] += bool(r["filled"])
        for k in ("races", "filled", "awt"):
            total[k] += r[k]
    print(json.dumps({**total, "dry_run": args.dry_run}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
