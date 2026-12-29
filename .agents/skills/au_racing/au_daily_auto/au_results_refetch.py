#!/usr/bin/env python3
"""半份賽果重抓工具（I409）。預設 dry-run：唔出網、唔寫任何檔，只列每場現況同會做嘅嘢。

點解：賽果檔由賽事頁每匹馬往績第一行砌（`sb_results.py`）；頁抓得早，有啲馬未更新就會半份，
或者成場冇行，被 `review_one_meeting` 當腰斷／棄賽。已歸檔嘅場次排程唔會再重抓。

預設目標（Kelvin I409）：11-27 Sunshine Coast R6、12-09 Launceston R8、12-17 Pinjarra R6；
「誤判棄賽」嗰四場用 `--race` 加（或者先用 `--scan-partial` 列出候選）。

`--apply --out-dir <目錄>`：逐場 force 重抓嗰一場賽事頁（寫 sportsbetform cache，同排程一樣），
再用 `sb_results.py` 將**成個場次**嘅賽果砌去 `<目錄>/<場次名>/Race_Results_Reflector.md`。
**永遠唔改歸檔資料夾**；換唔換正本、重算 ROI 係之後另一步，要人決定。

用法：
    python3 au_results_refetch.py                                   # dry-run 三場預設
    python3 au_results_refetch.py --race "2026-12-01|Kerang|3"      # 加場
    python3 au_results_refetch.py --scan-partial --since 2026-11-01 # 列賽果場數唔夠嘅歸檔場次
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import au_daily_schedule as S  # noqa: E402

DEFAULT_TARGETS = (
    ("2026-11-27", "Sunshine Coast", 6),
    ("2026-12-09", "Launceston", 8),
    ("2026-12-17", "Pinjarra", 6),
)
RESULTS = "Race_Results_Reflector.md"


def parse_target(spec: str) -> tuple[str, str, int]:
    day, venue, race = (part.strip() for part in spec.split("|"))
    date.fromisoformat(day)
    return day, venue, int(race)


def race_rows(folder: Path, race: int) -> int:
    """賽果檔入面呢場列咗幾多匹（包埋未列名次）。冇檔 = 0。"""
    try:
        text = (folder / RESULTS).read_text(encoding="utf-8")
    except OSError:
        return 0
    parts = re.split(r"^## Race (\d+)\s*$", text, flags=re.M)
    for i in range(1, len(parts), 2):
        if int(parts[i]) == race:
            return len(re.findall(r"^[^:\n#][^:\n]*:\s*#(?:\d+|\?)\s", parts[i + 1], re.M))
    return 0


def plan(day: str, venue: str, race: int) -> dict:
    from odds_quality import starter_count
    target = f"{day} {venue} R{race}"
    folder = S.find_meeting_dir(day, venue)
    if folder is None:
        return {"target": target, "error": "搵唔到場次資料夾"}
    key = S.mapping_key_for(folder)
    meta = S.load_mapping().get(key) if key else None
    if not meta:
        return {"target": target, "folder": str(folder), "error": "對應表冇呢個場次"}
    ids, verified = S._race_id_map(meta)
    race_id = ids.get(race)
    if not race_id:
        return {"target": target, "folder": str(folder), "error": f"搵唔到 R{race} 嘅 raceId"}
    from claw_sportsbet_form import BASE
    return {
        "target": target, "folder": str(folder), "archived": folder.parent == S.ARCHIVE_ROOT,
        "key": key, "race": race, "race_id": race_id, "race_id_verified": verified,
        "url": f"{BASE}/{meta['meetingId']}/{race_id}/",
        "results_rows": race_rows(folder, race), "starters": starter_count(folder, race),
    }


def scan_partial(since: str) -> list[dict]:
    """歸檔場次入面，賽果覆蓋場數少過 Racecard 場數嘅（誤判棄賽候選）。只讀。"""
    from au_betting import verified_result_races
    out = []
    try:
        folders = sorted(p for p in S.ARCHIVE_ROOT.iterdir() if p.is_dir() and p.name[:10] >= since)
    except OSError:
        return out
    for folder in folders:
        expected = S.race_numbers(folder)
        try:
            text = (folder / RESULTS).read_text(encoding="utf-8")
        except OSError:
            continue
        found = verified_result_races(folder, text)
        missing = sorted(set(expected) - set(found["races_with_results"]))
        if missing:
            out.append({"meeting": folder.name, "missing_races": missing,
                        "incomplete_races": found["incomplete_races"]})
    return out


def fetched_race_number(url: str) -> int | None:
    """啱啱抓落嚟嗰頁自己寫住第幾場。場次編號冇快取可核時係照次序估，2026-12-12 Toowoomba 就估錯過。"""
    from claw_sportsbet_form import SportsbetFormFetcher, cached_page_race_number
    number = cached_page_race_number(SportsbetFormFetcher(delay=0.0, verbose=False)._cache_path(url))
    return int(number) if number else None


def apply(plans: list[dict], out_dir: Path) -> list[dict]:
    """重抓 + 砌去暫存目錄。唔改歸檔資料夾。"""
    runlog = S.RunLog("results-refetch", S.local_today(), out_dir / "results-refetch-run.json", notify=False)
    done = []
    try:
        for item in plans:
            if "error" in item:
                done.append(item)
                continue
            html = S.fetch_page(runlog, item["url"], force=True, where=f"{item['target']} 賽果重抓")
            if not html:
                done.append({**item, "applied": False, "detail": "重抓失敗"})
                continue
            got = fetched_race_number(item["url"])
            if got != item["race"]:
                done.append({**item, "applied": False, "detail": f"抓到嘅頁係 R{got}，唔係 R{item['race']}；要成個場次一齊抓"})
                continue
            folder = Path(item["folder"])
            stage = out_dir / folder.name
            stage.mkdir(parents=True, exist_ok=True)
            for card in folder.glob("* Race * Racecard.md"):   # verified_result_races 要馬數
                shutil.copy2(card, stage / card.name)
            built = S.build_results_file(runlog, stage, item["key"])
            done.append({**item, "applied": item["race"] in (built.get("races_with_results") or []), "staged": str(stage / RESULTS),
                         "new_rows": race_rows(stage, item["race"]), "build": built})
    finally:
        S.close_browser(runlog)
        runlog.finish("ok")
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="半份賽果重抓（預設 dry-run）")
    ap.add_argument("--race", action="append", default=[], help="「YYYY-MM-DD|馬場|場次」，可重覆，加喺預設之後")
    ap.add_argument("--no-defaults", action="store_true", help="唔包三場預設")
    ap.add_argument("--scan-partial", action="store_true", help="只讀：列賽果場數唔夠嘅歸檔場次")
    ap.add_argument("--since", default="2026-11-01")
    ap.add_argument("--apply", action="store_true", help="真係重抓（要 --out-dir）")
    ap.add_argument("--out-dir", help="--apply 寫去邊（唔准喺 AU 資料根入面）")
    args = ap.parse_args(argv)

    if args.scan_partial:
        print(json.dumps(scan_partial(args.since), ensure_ascii=False, indent=1))
        return 0
    targets = [] if args.no_defaults else list(DEFAULT_TARGETS)
    for spec in args.race:
        try:
            parsed = parse_target(spec)
        except ValueError:
            print(f"❌ --race 格式錯：{spec}（要「YYYY-MM-DD|馬場|場次」）", file=sys.stderr)
            return 2
        if parsed not in targets:
            targets.append(parsed)
    plans = [plan(*target) for target in targets]
    if not args.apply:
        print(json.dumps({"mode": "dry-run", "plans": plans}, ensure_ascii=False, indent=1))
        return 0
    if not args.out_dir:
        print("❌ --apply 一定要 --out-dir", file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir).expanduser().resolve()
    root = Path(S.AU_RACING).resolve()
    if out_dir == root or root in out_dir.parents:
        print(f"❌ --out-dir 唔准喺 AU 資料根入面：{out_dir}", file=sys.stderr)
        return 2
    with S.single_run_lock() as acquired:
        if not acquired:
            print("❌ 另一個 AU run 揸住鎖，今次唔做", file=sys.stderr)
            return 2
        out_dir.mkdir(parents=True, exist_ok=True)
        print(json.dumps({"mode": "apply", "results": apply(plans, out_dir)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
