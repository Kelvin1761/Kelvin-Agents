#!/usr/bin/env python3
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import shutil
import re
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parents[4]
EXTRACTOR_DIR = ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_race_extractor" / "scripts"
AUTO_DIR = ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi_auto" / "scripts"
SHARED_SCRIPTS = ROOT / ".agents" / "scripts"
SHARED_HOOK_DIR = ROOT / ".agents" / "skills" / "shared_racing" / "post_success_hooks" / "scripts"
SHARED_RACING_SCRIPTS = ROOT / ".agents" / "skills" / "shared_racing" / "scripts"
COMPLIANCE_SCAN = (
    ROOT
    / ".agents"
    / "skills"
    / "race_compliance_qa"
    / "scripts"
    / "race_compliance_scan.py"
)

sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SHARED_SCRIPTS))
sys.path.insert(0, str(SHARED_HOOK_DIR))
sys.path.insert(0, str(SHARED_RACING_SCRIPTS))

from hkjc_orchestrator_helpers import (
    get_target_dir,
    parse_url_for_details,
    trigger_extractor,
)
from cloudflare_deploy_hook import run_post_success_cloudflare_deploy
from drift_monitor_hook import run_drift_advisory
from racing_data_health import scan_meeting, status_line, write_report
import hkjc_shadow_timing as shadow_timer
from subprocess_pool import bounded_workers
from wongchoi_paths import is_materialized_file


PYTHON = sys.executable
TEMP_ROOT = ROOT / "_temporary_files"
TEMP_FILE_PATTERNS = (
    "racenet_temp_*.html",
    "latest_results.html",
    "temp_results.html",
    "test_results*.html",
    "test_yesterday.html",
    "daemon.log",
    "test_pdf.txt",
    "race",
)


@contextmanager
def _timed_step(name: str):
    started_at = datetime.now(timezone.utc).isoformat()
    start = time.monotonic()
    arm = None
    if os.environ.get('WC_HKJC_SHADOW') == '1':
        arm = 'legacy' if os.environ.get('WC_HKJC_LEGACY_SCRATCH_COUNT') == '1' else 'new'
        shadow_timer.begin(arm, name)
    ok = False
    try:
        yield
        ok = True
    finally:
        if arm:
            shadow_timer.end(arm, name, ok=ok)
        record = {"name": name, "started_at": started_at,
                  "finished_at": datetime.now(timezone.utc).isoformat(),
                  "seconds": max(0.0, time.monotonic() - start)}
        if name == "freeze_stats":
            record["result"] = "complete" if ok else "unavailable"
        print("HKJC_STEP_TIMING=" + json.dumps(record), flush=True)


def _run(cmd: list[str], label: str) -> None:
    print(f"\n{'=' * 72}")
    print(f"🏇 {label}")
    print(" ".join(cmd))
    print(f"{'=' * 72}", flush=True)
    result = subprocess.run(cmd, cwd=ROOT, text=True)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def _resolve_target(input_value: str) -> tuple[Path, str | None]:
    if input_value.startswith("http"):
        venue, formatted_date, resolved_url = parse_url_for_details(input_value)
        target_dir = get_target_dir(venue, formatted_date, auto_create=True)
        if not target_dir:
            raise SystemExit("❌ 無法建立 HKJC meeting folder")
        return Path(target_dir), resolved_url

    target_dir = Path(input_value).resolve()
    if not target_dir.is_dir():
        raise SystemExit(f"❌ Not a valid directory: {target_dir}")
    return target_dir, None


def _maybe_extract(url: str | None, target_dir: Path, skip_extract: bool) -> None:
    if skip_extract or not url:
        return
    trigger_extractor(url, str(target_dir))


def _generate_facts(target_dir: Path, skip_facts: bool, workers: int = 1) -> None:
    if skip_facts:
        return
    # 檔位統計逐個賽日出，一定要重抽：`--skip-draw` 硬寫死咗之後，
    # hkjc_draw_stats.json 由 2026-05-31 一路凍到 2026-09-06，每份 Facts.md
    # 印住另一個賽日、另一條賽道嘅檔位表。空 scrape 唔會覆蓋舊檔（exit 3）。
    #
    # `--skip-std-times` 照留：標準時間入段速分，刷新 = 改分，要當一個獨立
    # 改動去過 model gate。而家喺 pipeline_summary.json 報告佢幾舊。
    cmd = [
        PYTHON,
        str(SHARED_SCRIPTS / "run_prerace_pipeline.py"),
        str(target_dir),
        "--skip-std-times",
        "--inject-workers",
        str(workers),
    ]
    if os.environ.get("WC_HKJC_SHADOW") == "1":
        cmd += ["--skip-draw", "--skip-stats"]
    _run(cmd, "Generate Facts.md")


def _iter_facts_files(target_dir: Path) -> list[tuple[int, Path]]:
    by_race: dict[int, Path] = {}
    for facts_path in target_dir.glob("* Race * Facts.md"):
        match = re.search(r"Race\s+(\d+)", facts_path.name)
        if not match:
            continue
        if not is_materialized_file(facts_path):
            raise SystemExit(
                f"❌ Facts file is not materialized locally: {facts_path}"
            )
        race_number = int(match.group(1))
        if race_number in by_race:
            raise SystemExit(
                "❌ Duplicate Facts files for Race "
                f"{race_number}: {by_race[race_number].name}, {facts_path.name}"
            )
        by_race[race_number] = facts_path
    return sorted(by_race.items())


def _extract_horse_nums(facts_path: Path) -> list[int]:
    text = facts_path.read_text(encoding="utf-8")
    return [int(x) for x in re.findall(r"^### 馬號\s+(\d+)\s+—", text, re.M)]


def _logic_needs_refresh(facts_path: Path, logic_path: Path, horse_nums: list[int]) -> bool:
    if not logic_path.exists():
        return True
    if not is_materialized_file(logic_path):
        return True
    source_paths = [facts_path]
    race_match = re.search(r"Race\s+(\d+)", facts_path.name)
    if race_match:
        race_number = race_match.group(1)
        for suffix in ("晨操.md", "晨操.json", "排位表.md"):
            source_paths.extend(facts_path.parent.glob(f"*Race {race_number} {suffix}"))
    newest_source_mtime = max(
        (
            path.stat().st_mtime_ns
            for path in source_paths
            if is_materialized_file(path)
        ),
        default=0,
    )
    if newest_source_mtime > logic_path.stat().st_mtime_ns:
        return True
    try:
        logic_data = json.loads(logic_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return True
    horses = logic_data.get("horses")
    if not isinstance(horses, dict):
        return True
    expected = {str(num) for num in horse_nums}
    actual = {str(num) for num in horses}
    return expected != actual or any(
        not isinstance(h, dict) or not h.get("hk_starts_source")
        or not isinstance(h.get("_data"), dict) or not h["_data"].get("hk_starts_source")
        for h in horses.values()
    )


def _generate_logic(target_dir: Path, skip_logic: bool, workers: int = 1) -> None:
    if skip_logic:
        return
    facts_files = _iter_facts_files(target_dir)
    if not facts_files:
        raise SystemExit(f"❌ No Facts.md files found in {target_dir}")

    jobs = []
    for race_num, facts_path in facts_files:
        horse_nums = _extract_horse_nums(facts_path)
        if not horse_nums:
            raise SystemExit(f"❌ No horse sections found in {facts_path}")
        logic_path = target_dir / f"Race_{race_num}_Logic.json"
        if not _logic_needs_refresh(facts_path, logic_path, horse_nums):
            print(f"⏭️  Logic up-to-date — Race {race_num}")
            continue
        jobs.append((race_num, facts_path, horse_nums, logic_path))

    race_workers = bounded_workers(workers)
    if not jobs:
        return
    if race_workers == 1 or len(jobs) == 1:
        for job in jobs:
            result = _generate_logic_for_race(*job, stream=True)
            if result["stderr"]:
                print(result["stderr"], file=sys.stderr, end="" if result["stderr"].endswith("\n") else "\n")
            if result["returncode"] != 0:
                raise SystemExit(result["returncode"])
        return

    print(f"⚙️ Building HKJC Logic for {len(jobs)} race(s) with {race_workers} worker(s)")
    with ThreadPoolExecutor(max_workers=race_workers) as executor:
        futures = [executor.submit(_generate_logic_for_race, *job, stream=False) for job in jobs]
        for future in as_completed(futures):
            result = future.result()
            print(result["stdout"], end="" if result["stdout"].endswith("\n") else "\n")
            if result["stderr"]:
                print(result["stderr"], file=sys.stderr, end="" if result["stderr"].endswith("\n") else "\n")
            if result["returncode"] != 0:
                raise SystemExit(result["returncode"])


def _generate_logic_for_race(
    race_num: int,
    facts_path: Path,
    horse_nums: list[int],
    logic_path: Path,
    *,
    stream: bool,
) -> dict[str, object]:
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    with tempfile.TemporaryDirectory(dir=logic_path.parent, prefix=f".race_{race_num}_logic_") as tmp_dir:
        fresh_logic_path = Path(tmp_dir) / logic_path.name
        cmd = [
            PYTHON,
            str(SCRIPT_DIR / "create_hkjc_logic_skeleton.py"),
            str(facts_path),
            str(race_num),
            "--all-horses",
            "--output",
            str(fresh_logic_path),
        ]
        label = f"Build complete Logic JSON — Race {race_num} ({len(horse_nums)} horses)"
        if stream:
            _run(cmd, label)
        else:
            result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
            stdout_parts.append(f"\n{'=' * 72}\n{label}\n{' '.join(cmd)}\n{'=' * 72}\n")
            stdout_parts.append(result.stdout or "")
            stderr_parts.append(result.stderr or "")
            if result.returncode != 0:
                return {
                    "race_num": race_num,
                    "returncode": result.returncode,
                    "stdout": "".join(stdout_parts),
                    "stderr": "".join(stderr_parts),
                }
        try:
            fresh_data = json.loads(fresh_logic_path.read_text(encoding="utf-8"))
            actual = {str(num) for num in (fresh_data.get("horses") or {})}
            expected = {str(num) for num in horse_nums}
            if actual != expected:
                raise ValueError(f"runner mismatch: expected {sorted(expected)}, got {sorted(actual)}")
            os.replace(fresh_logic_path, logic_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return {
                "race_num": race_num,
                "returncode": 1,
                "stdout": "".join(stdout_parts),
                "stderr": "".join(stderr_parts) + f"\nFailed to finalize Race {race_num} Logic: {exc}\n",
            }
    return {
        "race_num": race_num,
        "returncode": 0,
        "stdout": "".join(stdout_parts),
        "stderr": "".join(stderr_parts),
    }


def _run_auto(target_dir: Path, validate_engine: bool) -> None:
    cmd = [
        PYTHON,
        str(AUTO_DIR / "hkjc_auto_orchestrator.py"),
        str(target_dir),
    ]
    if validate_engine:
        cmd.append("--validate-engine")
    _run(cmd, "HKJC Wong Choi Full Python Auto")


def _run_data_health_gate(target_dir: Path) -> dict:
    """Write the daily audit and hard-stop before deploy on alignment errors."""
    report = scan_meeting("hkjc", target_dir)
    write_report(report)
    print(status_line(report))
    if not report["deploy_allowed"]:
        top = "; ".join(
            f"R{item.get('race', '?')} {item['code']}"
            for item in report["issues"]
            if item["severity"] == "error"
        )
        raise SystemExit(f"❌ Data health gate blocked HKJC deploy: {top}")
    return report


def _run_compliance_gate(target_dir: Path) -> None:
    _run(
        [
            PYTHON,
            str(COMPLIANCE_SCAN),
            "--root",
            str(target_dir),
            "--platform",
            "hkjc",
        ],
        "Shared Race Compliance QA",
    )


def _cleanup_temp_artifacts(target_dir: Path | None) -> None:
    removed = 0
    for path in ROOT.glob("_mip_temp_*.html"):
        if path.is_file():
            path.unlink(missing_ok=True)
            removed += 1
    if TEMP_ROOT.exists():
        for pattern in TEMP_FILE_PATTERNS:
            for path in TEMP_ROOT.glob(pattern):
                if path.is_file():
                    path.unlink(missing_ok=True)
                    removed += 1
    if target_dir and target_dir.exists():
        for pattern in ("*.tmp", "*.tmp.*"):
            for path in target_dir.glob(pattern):
                if path.is_file():
                    path.unlink(missing_ok=True)
                    removed += 1
    if removed:
        print(f"🧹 Removed {removed} temporary file(s)")


def _default_race_workers() -> int:
    try:
        return int(os.environ.get("WC_RACE_WORKERS", "3"))
    except ValueError:
        return 3


@_timed_step("freeze_stats")
def _freeze_stats(source: Path, destination: Path) -> None:
    if not source.is_dir():
        raise RuntimeError("missing HKJC statistics")
    copied = 0
    for path in (p for p in source.rglob("*") if p.name == "stats_meta.json" or p.suffix == ".csv"):
        relative = path.relative_to(source)
        if relative.parts[0] == "Full":
            continue
        if path.is_symlink():
            raise RuntimeError("symlinked HKJC statistics")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        if path.suffix == ".csv":
            copied += 1
    if not copied:
        raise RuntimeError("no HKJC statistics to freeze")
    (destination / ".complete").touch()


def main() -> None:
    parser = argparse.ArgumentParser(description="HKJC Wong Choi Full Python Orchestrator")
    parser.add_argument("target", help="HKJC racecard URL or meeting folder")
    parser.add_argument("--auto", action="store_true", help="Accepted for compatibility")
    parser.add_argument("--skip-extract", action="store_true", help="Skip HKJC web extraction")
    parser.add_argument("--skip-facts", action="store_true", help="Skip Facts.md generation")
    parser.add_argument("--skip-logic", action="store_true", help="Skip Race_X_Logic.json regeneration")
    parser.add_argument("--validate-engine", action="store_true", help="Run auto engine validation before scoring")
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary files after completion")
    parser.add_argument("--skip-cloudflare-deploy", action="store_true", help="Skip post-success Cloudflare deploy")
    parser.add_argument("--batch-cloudflare-deploy", action="store_true", help="Queue dashboard deploy for a later batch flush")
    parser.add_argument("--flush-cloudflare-deploy", action="store_true", help="Flush any queued dashboard deploy after this run")
    parser.add_argument("--race-workers", type=int, default=_default_race_workers(), help="Race-level Facts/Logic workers")
    args = parser.parse_args()

    target_dir: Path | None = None
    try:
        target_dir, url = _resolve_target(args.target)
        if not args.skip_extract and url:
            with _timed_step("extract"):
                _maybe_extract(url, target_dir, args.skip_extract)
        race_workers = bounded_workers(args.race_workers)
        print(f"⚙️ Race-level workers: {race_workers}")
        if not args.skip_facts:
            with _timed_step("facts"):
                _generate_facts(target_dir, args.skip_facts, race_workers)
        # Freeze only when explicitly requested by the scheduler. Failure leaves
        # production on its normal source and disables the observational rerun.
        freeze = os.environ.get("WC_HKJC_FREEZE_STATS_TO")
        if freeze:
            try:
                from wongchoi_paths import HK_RACING
                source = HK_RACING / "HKJC_Race_Results_Database" / "comprehensive_stats"
                destination = Path(freeze)
                _freeze_stats(source, destination)
                os.environ["WC_HKJC_STATS_ROOT"] = str(destination)
            except (OSError, RuntimeError) as exc:
                print(f"⚠️ HKJC shadow statistics unavailable: {exc}", flush=True)
        if not args.skip_logic:
            with _timed_step("logic"):
                _generate_logic(target_dir, args.skip_logic, race_workers)
        with _timed_step("auto_scoring"):
            _run_auto(target_dir, args.validate_engine)
        with _timed_step("data_health"):
            _run_data_health_gate(target_dir)
        with _timed_step("compliance"):
            _run_compliance_gate(target_dir)
        with _timed_step("drift_review"):
            run_drift_advisory("hkjc", target_dir)
        run_post_success_cloudflare_deploy(
            source="HKJC Wong Choi",
            allow_hkjc_replacement=True,
            target_dir=target_dir,
            skip=args.skip_cloudflare_deploy,
            batch=args.batch_cloudflare_deploy,
            flush_batch=args.flush_cloudflare_deploy,
            allow_failure=True,
        )
    finally:
        if not args.keep_temp:
            _cleanup_temp_artifacts(target_dir)


if __name__ == "__main__":
    main()
