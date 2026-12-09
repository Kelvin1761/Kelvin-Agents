#!/usr/bin/env python3
"""
run_prerace_pipeline.py — 一鍵賽前數據準備管線

Usage:
    python3 run_prerace_pipeline.py <meeting_folder>
    python3 run_prerace_pipeline.py 2026-04-22_HappyValley/

Pipeline Steps:
    1. Sync standard times (skip if <30 days old)
    2. Scrape draw stats (always refresh)
    3. For each race: inject Facts.md with --race-num
    4. Generate pipeline_summary.json
"""
import os
os.environ.setdefault('PYTHONUTF8', '1')
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import json
import re
import subprocess
import argparse
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional

from subprocess_pool import bounded_workers, run_labeled_commands


SCRIPT_DIR = Path(__file__).parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from wongchoi_paths import (
    HK_RACING,
    hkjc_draw_stats_read_path,
    is_materialized_file,
)

STANDARD_TIMES_JSON = SCRIPT_DIR / "hkjc_standard_times.json"
_DEFAULT_DRAW_STATS_JSON = SCRIPT_DIR / "hkjc_draw_stats.json"
DRAW_STATS_JSON = _DEFAULT_DRAW_STATS_JSON
STD_TIMES_MAX_AGE_DAYS = 30


def _default_draw_stats_read_path() -> Path:
    """解析預設檔位統計讀取路徑：尊重外部對 DRAW_STATS_JSON 嘅覆寫，否則先讀 runtime cache 再退返 repo seed。"""
    if DRAW_STATS_JSON != _DEFAULT_DRAW_STATS_JSON:
        return DRAW_STATS_JSON
    try:
        return hkjc_draw_stats_read_path(DRAW_STATS_JSON)
    except (OSError, RuntimeError) as exc:
        print(f"   ⚠️ 檔位統計 cache 路徑不可用，改用 repo seed: {exc}")
        return DRAW_STATS_JSON


def run_script(script_name: str, args: list = None, label: str = "") -> dict:
    """Run a Python script and return status."""
    cmd = [sys.executable, str(SCRIPT_DIR / script_name)] + (args or [])
    label = label or script_name
    print(f"\n{'='*60}")
    print(f"🔄 [{label}] {' '.join(cmd)}")
    print(f"{'='*60}")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if result.stdout:
            print(result.stdout)
        if result.stderr:
            print(result.stderr, file=sys.stderr)
        return {
            "script": script_name,
            "status": "OK" if result.returncode == 0 else "FAILED",
            "returncode": result.returncode,
            "error": result.stderr if result.returncode != 0 else None
        }
    except subprocess.TimeoutExpired:
        print(f"  ❌ TIMEOUT after 900s")
        return {"script": script_name, "status": "TIMEOUT", "returncode": -1}
    except Exception as e:
        print(f"  ❌ ERROR: {e}")
        return {"script": script_name, "status": "ERROR", "returncode": -1, "error": str(e)}


def step1_sync_standard_times() -> dict:
    """Sync standard times (skip if recent enough)."""
    if STANDARD_TIMES_JSON.exists():
        try:
            with open(STANDARD_TIMES_JSON, 'r', encoding='utf-8') as f:
                data = json.load(f)
            scraped_at = data.get("meta", {}).get("scraped_at", "")
            if scraped_at:
                scraped_date = datetime.strptime(scraped_at, "%Y-%m-%d %H:%M:%S")
                age = datetime.now() - scraped_date
                if age < timedelta(days=STD_TIMES_MAX_AGE_DAYS):
                    n = len(data.get("standard_times", {}))
                    print(f"\n✅ Standard times up-to-date ({n} entries, {age.days}d old) — skipping")
                    return {"script": "scrape_standard_times.py", "status": "SKIPPED",
                            "reason": f"{age.days}d old < {STD_TIMES_MAX_AGE_DAYS}d threshold"}
        except Exception:
            pass

    return run_script("scrape_standard_times.py", label="Step 1: Standard Times Sync")


def step2_scrape_draw_stats(output: Optional[Path] = None) -> dict:
    """Scrape draw stats (always refresh — data changes per meeting).

    `output` 畀咗就抽落嗰度（本場 meeting folder），唔再寫 repo 入面嗰份全域
    hkjc_draw_stats.json —— 排程 worktree 每抽一次就髒一次，而且全域檔一次只
    服侍到一個賽日。
    Exit code 3 係 scrape_draw_stats.py 講「今次 0 場，舊檔留返」，唔算失敗。
    """
    args = ["--output", str(output)] if output else None
    result = run_script("scrape_draw_stats.py", args=args, label="Step 2: Draw Stats Scrape")
    if result.get("returncode") == 3:
        result["status"] = "NO_DATA_KEPT_PREVIOUS"
        result["error"] = None
        result["reason"] = "檔位頁 0 場（休季／未出檔）；保留上一份檔案"
    return result


def step2c_rebuild_stats() -> dict:
    """Rebuild jockey/trainer comprehensive_stats CSVs so the engine's continuous
    ratings + combo/distance priors reflect every completed meeting up to now.

    賽前重建：只會計到上一個已完成賽日（今場結果未有），對今場評分冇 lookahead，
    正正就係我哋要嘅「rating 貼市」。--write 會自動 backup .bak。跑贏就靠佢，
    出錯只警告唔中斷（沿用現有快照）。"""
    source_root = (
        HK_RACING / "HKJC_Race_Results_Database" / "comprehensive_stats"
    )
    required = (
        source_root / "24_25" / "race_results_24_25.csv",
        source_root / "25_26" / "race_results_25_26.csv",
    )
    unavailable = [path for path in required if not is_materialized_file(path)]
    if unavailable:
        message = (
            "騎練 stats source 未全部 available offline；今次唔 rebuild，"
            "評分會用已 materialize snapshot／tier fallback。缺："
            + ", ".join(path.name for path in unavailable)
        )
        print(f"\n⚠️ {message}")
        return {
            "script": "build_comprehensive_stats.py",
            "status": "SKIPPED_UNMATERIALIZED",
            "reason": message,
        }
    return run_script("build_comprehensive_stats.py", args=["--write"],
                      label="Step 2c: Rebuild Jockey/Trainer Stats")


def check_draw_stats_freshness(meeting_dir: Path, path: Optional[Path] = None) -> dict:
    """Loudly warn if hkjc_draw_stats.json doesn't match THIS meeting.

    Draw stats are per-meeting (racing.hkjc.com 檔位頁). If the scrape returned 0
    races (off-season/未出檔) the previous file is kept — and if that file is from
    another meeting, every 檔位 stat resolves to 「數據不可用」and scoring falls back
    to the position prior. That's exactly the stale-report failure we want surfaced,
    not hidden. Advisory only: never blocks the run, just makes staleness visible.
    """
    try:
        with open(path or _default_draw_stats_read_path(), 'r', encoding='utf-8') as f:
            meta = json.load(f).get("meta", {})
    except Exception:
        print("   ⚠️ 檔位統計檔案缺失/讀取失敗 — 下游將顯示「數據不可用」並 fallback 位置先驗。")
        return {"status": "MISSING"}

    meeting_str = str(meta.get("meeting", ""))
    scraped_at = str(meta.get("scraped_at", ""))
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})_?(\w+)?", meeting_dir.name)
    exp_date = f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else ""
    folder_venue = (m.group(4) or "") if m else ""
    exp_venue = "沙田" if "Sha" in folder_venue else ("跑馬地" if "Happy" in folder_venue else "")

    date_ok = (not exp_date) or (exp_date in meeting_str)
    venue_ok = (not exp_venue) or (exp_venue in meeting_str)
    if date_ok and venue_ok:
        print(f"   ✅ 檔位統計匹配本賽日: {meeting_str} (scraped {scraped_at})")
        return {
            "status": "FRESH",
            "meeting": meeting_str,
            "scraped_at": scraped_at,
            "expected": f"{exp_venue} {exp_date}".strip(),
        }

    print("\n" + "!" * 60)
    print("   ⚠️⚠️  檔位統計不匹配本賽日 — 報告會用到錯/舊賽日數據！")
    print(f"       本賽日 : {(exp_venue + ' ' + exp_date).strip()}  (資料夾 {meeting_dir.name})")
    print(f"       檔位檔 : {meeting_str or '（空）'}  (scraped {scraped_at})")
    print("       → 檔位統計會 resolve 失敗顯示「數據不可用」、評分 fallback 位置先驗。")
    print("       → 請確認本賽日已出檔（今日 scrape 是否 0 場）再重跑，切勿用錯賽日數據出報告。")
    print("!" * 60)
    return {
        "status": "STALE",
        "meeting": meeting_str,
        "scraped_at": scraped_at,
        "expected": f"{exp_venue} {exp_date}".strip(),
    }


MEETING_DRAW_STATS_NAME = "Draw_Stats.json"


def snapshot_draw_stats(
    meeting_dir: Path, freshness: dict, source: Optional[Path] = None
) -> Optional[Path]:
    """Keep this meeting's own copy of the draw table beside its artifacts.

    一份全域 hkjc_draw_stats.json 服侍唔到兩個賽日：下一個賽日一抽，上一個賽日
    就再攞唔返自己嗰張表，重跑舊場次永遠冇檔位判讀。所以匹配得上就即刻影一份
    落 meeting folder，之後 Facts 注入優先讀佢。
    """
    if (freshness or {}).get("status") != "FRESH":
        return None
    try:
        payload = (source or _default_draw_stats_read_path()).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"   ⚠️ 檔位統計影唔到本場副本: {exc}")
        return None
    target = meeting_dir / MEETING_DRAW_STATS_NAME
    try:
        target.write_text(payload, encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"   ⚠️ 檔位統計副本寫唔入 {target.name}: {exc}")
        return None
    print(f"   💾 檔位統計已影一份落本場: {target.name}")
    return target


FETCHED_DRAW_STATS_NAME = "Draw_Stats.fetched.json"


def refresh_meeting_draw_stats(meeting_dir: Path, skip_scrape: bool = False) -> tuple[dict, dict]:
    """抽今日檔位頁落本場，對得上本賽日先變成本場嘅 Draw_Stats.json。

    Best-effort：抽唔到、對唔上都唔會攔 pipeline，只會喺 freshness 講清楚。
    檔位頁只顯示**下一個**賽日；賽日過咗再重跑，頁面已經轉咗去下一場，所以
    對唔上就保留本場之前影低嗰份（如果佢本身係本賽日嘅）。
    """
    fetched = meeting_dir / FETCHED_DRAW_STATS_NAME
    try:
        step2 = {"status": "SKIPPED"} if skip_scrape else step2_scrape_draw_stats(output=fetched)
        freshness = (
            check_draw_stats_freshness(meeting_dir, fetched)
            if fetched.exists()
            else {"status": "NOT_FETCHED"}
        )
        if freshness.get("status") == "FRESH":
            snapshot_draw_stats(meeting_dir, freshness, source=fetched)
            return step2, freshness
        existing = resolve_meeting_draw_stats(meeting_dir)
        if existing:
            kept = check_draw_stats_freshness(meeting_dir, existing)
            if kept.get("status") == "FRESH":
                kept["source"] = "meeting_copy_kept"
                return step2, kept
        return step2, freshness
    finally:
        try:
            fetched.unlink()
        except OSError:
            pass


def resolve_meeting_draw_stats(meeting_dir: Path) -> Optional[Path]:
    """This meeting's own draw table, if a previous run snapshotted one."""
    candidate = meeting_dir / MEETING_DRAW_STATS_NAME
    return candidate if candidate.exists() else None


def step3_inject_facts(meeting_dir: Path, workers: int = 1) -> list:
    """Inject Facts.md for each race in the meeting folder."""
    results = []

    # Find all formguide files
    formguides = sorted(meeting_dir.glob("*Formguide*.txt"))
    if not formguides:
        # Try alternative patterns
        formguides = sorted(meeting_dir.glob("*formguide*.txt"))
    if not formguides:
        formguides = sorted(meeting_dir.glob("*Race*Formguide*"))
    if not formguides:
        formguides = sorted(meeting_dir.glob("*賽績.md"))

    if not formguides:
        print(f"\n⚠️ No formguide files found in {meeting_dir}")
        return results

    print(f"\n📂 Found {len(formguides)} formguide(s) in {meeting_dir.name}")

    meeting_date = ""
    meeting_date_match = re.match(r"(\d{4}-\d{2}-\d{2})", meeting_dir.name)
    if meeting_date_match:
        meeting_date = meeting_date_match.group(1)

    meeting_draw_stats = resolve_meeting_draw_stats(meeting_dir)

    tasks = []
    for fg in formguides:
        # Extract race number from filename
        race_match = re.search(r'Race\s*(\d+)', fg.name, re.IGNORECASE)
        race_num = int(race_match.group(1)) if race_match else 0

        # Determine output path
        out_name = fg.name.replace("Formguide", "Facts").replace("formguide", "Facts").replace("賽績", "Facts")
        if not out_name.endswith(".md"):
            out_name = out_name.rsplit(".", 1)[0] + ".md" if "." in out_name else out_name + ".md"
        out_path = meeting_dir / out_name

        # Build inject command args
        inject_args = [str(fg), "--output", str(out_path)]
        if meeting_draw_stats:
            inject_args.extend(["--draw-stats", str(meeting_draw_stats)])
        if meeting_date:
            inject_args.extend(["--race-date", meeting_date])
        if race_num > 0:
            inject_args.extend(["--race-num", str(race_num)])

        tasks.append({
            "label": f"Step 3: Race {race_num} Facts.md",
            "cmd": [sys.executable, str(SCRIPT_DIR / "inject_hkjc_fact_anchors.py"), *inject_args],
            "meta": {
                "script": "inject_hkjc_fact_anchors.py",
                "race_num": race_num,
                "output": str(out_path),
            },
        })

    task_results = run_labeled_commands(
        tasks,
        cwd=SCRIPT_DIR.parent.parent,
        max_workers=workers,
        timeout=900,
    )
    for result in task_results:
        results.append({
            "script": result.get("script", "inject_hkjc_fact_anchors.py"),
            "status": "OK" if result["returncode"] == 0 else "FAILED",
            "returncode": result["returncode"],
            "error": result.get("stderr") if result["returncode"] != 0 else None,
            "race_num": result.get("race_num"),
            "output": result.get("output"),
        })

    return results


def _standard_times_freshness() -> dict:
    """Age of hkjc_standard_times.json, recorded so staleness is visible in artifacts.

    ⚠️ 刷新標準時間 **會改分**（`inject_hkjc_fact_anchors.get_standard_time` 餵
    `ft_deviations` / `adj_deviations`，再入段速維度），所以呢度只報告唔自動刷 ——
    要刷就當一個獨立、要過 model gate 嘅改動做。
    """
    if not STANDARD_TIMES_JSON.exists():
        return {"status": "MISSING"}
    try:
        with open(STANDARD_TIMES_JSON, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, UnicodeError, ValueError) as exc:
        return {"status": "UNREADABLE", "error": str(exc)}
    scraped_at = str(data.get("meta", {}).get("scraped_at", ""))
    entries = len(data.get("standard_times", {}) or {})
    age_days = None
    try:
        age_days = (datetime.now() - datetime.strptime(scraped_at, "%Y-%m-%d %H:%M:%S")).days
    except ValueError:
        pass
    status = "FRESH"
    if age_days is None:
        status = "UNKNOWN_AGE"
    elif age_days >= STD_TIMES_MAX_AGE_DAYS:
        status = "STALE"
    return {
        "status": status,
        "scraped_at": scraped_at,
        "age_days": age_days,
        "entries": entries,
        "refresh_is_a_scoring_change": True,
    }


def generate_summary(
    meeting_dir: Path,
    step1: dict,
    step2: dict,
    step3: list,
    step2c: dict = None,
    draw_freshness: dict = None,
) -> dict:
    """Generate pipeline_summary.json."""
    summary = {
        "meta": {
            "pipeline": "run_prerace_pipeline.py",
            "meeting_dir": str(meeting_dir),
            "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "steps": {
            "standard_times": step1,
            "draw_stats": step2,
            "jockey_trainer_stats": step2c or {"status": "SKIPPED"},
            "facts_injection": step3,
        },
        # 逐個賽日嘅新舊判決寫落 artifact。之前呢個判決只 print 出 stdout，
        # 而排程只留 control-plane JSON，所以由 2026-06 起「檔位統計不匹配本賽日」
        # 嗌咗三個月、三個 launchd log 一行都冇。報警要睇實物，唔好睇 log。
        "freshness": {
            "draw_stats": draw_freshness or {"status": "UNKNOWN"},
            "standard_times": _standard_times_freshness(),
        },
        "stats": {
            "total_races": len(step3),
            "successful": sum(1 for r in step3 if r.get("status") == "OK"),
            "failed": sum(1 for r in step3 if r.get("status") != "OK"),
        },
        "data_files": {
            "standard_times": str(STANDARD_TIMES_JSON),
            "draw_stats": str(resolve_meeting_draw_stats(meeting_dir) or _default_draw_stats_read_path()),
        }
    }

    summary_path = meeting_dir / "pipeline_summary.json"
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    return summary


def main():
    parser = argparse.ArgumentParser(description="HKJC Pre-Race Data Pipeline")
    parser.add_argument("meeting_dir", help="Path to meeting directory (e.g. 2026-04-22_HappyValley/)")
    parser.add_argument("--skip-std-times", action="store_true", help="Skip standard times sync")
    parser.add_argument("--skip-draw", action="store_true", help="Skip draw stats scrape")
    parser.add_argument("--skip-stats", action="store_true", help="Skip jockey/trainer stats rebuild")
    parser.add_argument("--skip-inject", action="store_true", help="Skip Facts.md injection")
    parser.add_argument("--inject-workers", type=int, default=1, help="Race-level Facts injection workers")
    args = parser.parse_args()

    meeting_dir = Path(args.meeting_dir).resolve()
    if not meeting_dir.exists():
        print(f"❌ Directory not found: {meeting_dir}")
        sys.exit(1)

    print(f"🏇 HKJC Pre-Race Pipeline — {meeting_dir.name}")
    print(f"   Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"   Scripts: {SCRIPT_DIR}")

    # Step 1: Standard Times
    step1 = {"status": "SKIPPED"} if args.skip_std_times else step1_sync_standard_times()

    # Step 2 + 2b: 抽檔位頁落本場，驗證係咪本賽日；對得上先寫 Draw_Stats.json
    step2, draw_freshness = refresh_meeting_draw_stats(meeting_dir, skip_scrape=args.skip_draw)

    # Step 2c: rebuild jockey/trainer stats so ratings/priors are current
    step2c = {"status": "SKIPPED"} if args.skip_stats else step2c_rebuild_stats()

    # Step 3: Facts Injection
    inject_workers = bounded_workers(args.inject_workers)
    step3 = [] if args.skip_inject else step3_inject_facts(meeting_dir, workers=inject_workers)

    # Generate summary
    summary = generate_summary(
        meeting_dir, step1, step2, step3, step2c, draw_freshness=draw_freshness
    )

    # Final report
    print(f"\n{'='*60}")
    print(f"✅ PIPELINE COMPLETE")
    print(f"{'='*60}")
    print(f"   Standard Times: {step1.get('status', 'N/A')}")
    print(f"   Draw Stats: {step2.get('status', 'N/A')} | 匹配本賽日: {draw_freshness.get('status', 'N/A')}")
    print(f"   Jockey/Trainer Stats: {step2c.get('status', 'N/A')}")
    print(f"   Facts Injection: {summary['stats']['successful']}/{summary['stats']['total_races']} OK")
    if summary['stats']['failed'] > 0:
        print(f"   ⚠️ {summary['stats']['failed']} race(s) failed!")
    print(f"   Summary: {meeting_dir / 'pipeline_summary.json'}")
    if summary['stats']['total_races'] == 0 or summary['stats']['failed'] > 0:
        print("❌ Facts injection incomplete；停止 Logic/scoring，等下一次完整重跑。")
        sys.exit(1)


if __name__ == "__main__":
    main()
