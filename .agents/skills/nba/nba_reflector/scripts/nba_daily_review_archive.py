#!/usr/bin/env python3
"""Review and archive a completed NBA Wong Choi analysis day.

The next day's scheduled NBA analysis is performed by the NBA orchestrator.
This helper deliberately owns only the post-game side: run the reflector,
confirm that a results-backed training snapshot was produced, then move the
completed folder to the canonical NBA analysis archive.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = SCRIPT_DIR.parents[4]
REFLECTOR = SCRIPT_DIR / "nba_reflector_orchestrator.py"
SETTLEMENT = WORKSPACE_ROOT / "Horse_Racing_Dashboard" / "settle_dashboard_bets.py"

sys.path.insert(0, str(WORKSPACE_ROOT))
from wongchoi_paths import NBA_ANALYSIS  # noqa: E402

sys.path.insert(0, str(SCRIPT_DIR.parents[1] / "nba_daily_auto"))
import nba_no_prediction  # noqa: E402
from nba_reflector_orchestrator import verified_no_combo_reports  # noqa: E402
from verify_props_hits import match_report_to_game  # noqa: E402
from nba_game_void import game_void_reason  # noqa: E402
from nba_results_brief import current_brief_bytes  # noqa: E402

DASHBOARD_BACKEND = WORKSPACE_ROOT / "Horse_Racing_Dashboard" / "backend"
sys.path.insert(0, str(DASHBOARD_BACKEND))
from services.multisport_exporter import export_nba_snapshot  # noqa: E402


def verification_is_complete(path: Path, *, allow_empty: bool = False) -> tuple[bool, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        summary = payload["summary"]
        total = int(summary.get("total_legs") or 0)
        hits = int(summary.get("hits") or 0)
        misses = int(summary.get("misses") or 0)
        voids = int(summary.get("voids") or 0)
        unverified = int(summary.get("unverified") or 0)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return False, f"invalid_verification:{exc}"
    if total <= 0 and not allow_empty:
        return False, "no_verification_legs"
    if unverified:
        return False, f"unverified_legs:{unverified}"
    if hits + misses + voids != total:
        return False, "verification_totals_do_not_balance"
    return True, "complete"


def results_are_final(path: Path, *, report_names=()) -> tuple[bool, str]:
    """A no_prediction day archives on results alone, so they must be final."""
    try:
        raw = current_brief_bytes(path)
        if raw is None:
            return False, "results_index_partial"
        brief = json.loads(raw)
        games = brief["games"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return False, f"results_brief_unreadable:{exc}"
    if brief.get("index_partial"):
        return False, "results_index_partial"
    if brief.get("_version") != "RESULTS_BRIEF_V1" or not games:
        return False, "results_brief_empty_or_unsupported"
    pending = [
        str(game.get("game_id") or "?")
        for game in games
        if not re.fullmatch(r"final(?:/\d*ot|\s+\([^()]+\))?", str(game.get("status") or "").strip(), re.I) and not game_void_reason(game)
    ]
    if pending:
        return False, "games_not_final:" + ",".join(pending)
    missing = [name for name in report_names if match_report_to_game(name, games) is None]
    if missing:
        return False, "games_missing_results:" + ",".join(missing)
    return True, "final"


def is_valid_no_bet(analysis_date: str) -> bool:
    snapshot = export_nba_snapshot(WORKSPACE_ROOT, target_date=analysis_date)
    recommendations = snapshot.get("recommendations") or []
    warnings = {str(value) for value in snapshot.get("warnings") or []}
    return (
        not recommendations
        and snapshot.get("validation_status") == "blocked"
        and bool(warnings)
        and warnings <= {"no_validated_nba_combos"}
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Review and archive one NBA analysis date.")
    parser.add_argument("--date", required=True, help="Australia/Sydney analysis date (YYYY-MM-DD).")
    args = parser.parse_args()

    analysis_date = datetime.strptime(args.date, "%Y-%m-%d").date().isoformat()
    source = WORKSPACE_ROOT / f"{analysis_date} NBA Analysis"
    destination = NBA_ANALYSIS / source.name

    if not _is_live(source):
        return emit("skipped", analysis_date, "No live analysis folder exists.")

    # A date/game written off as no_prediction keeps its results, but its
    # never-frozen reports must not reach the reflector DB or ML evaluation.
    try:
        written_off = nba_no_prediction.scope(source)
        whole_date = nba_no_prediction.covers_date(source)
    except nba_no_prediction.NoPredictionError as exc:
        return emit("review_failed", analysis_date, str(exc))
    command = [sys.executable, str(REFLECTOR), "--date", analysis_date, "--dir", str(source)]
    if whole_date:
        command.append("--no-record")
    elif written_off.game_tags:
        command.extend(["--exclude-games", ",".join(sorted(written_off.game_tags))])

    try:
        subprocess.run(command, cwd=WORKSPACE_ROOT, check=True)
    except subprocess.CalledProcessError as exc:
        return emit("review_failed", analysis_date, f"Reflector exited with code {exc.returncode}.")

    summary_path = source / f"Reflector_Run_Summary_{analysis_date}.json"
    if not summary_path.is_file():
        return emit("archive_skipped", analysis_date, "Reflector summary was not created.")

    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        training_snapshot = Path(str(summary["training_snapshot"]))
        results_path = Path(str(summary["results_path"]))
        verification_path = Path(str(summary["verification_path"]))
        rows_recorded = int(summary.get("rows_recorded") or 0)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return emit("archive_skipped", analysis_date, f"Invalid reflector summary: {exc}")

    if whole_date:
        # Results are the only thing a no_prediction day contributes.
        results_ready, results_reason = results_are_final(results_path)
        if not results_ready:
            return emit(
                "archive_skipped",
                analysis_date,
                f"no_prediction date: results not final ({results_reason}); keeping the live folder in place.",
            )
        return _archive(source, destination, analysis_date, no_prediction="date")

    artifacts_exist = all(
        path.is_file() for path in (training_snapshot, results_path, verification_path)
    )
    valid_no_bet = rows_recorded <= 0 and is_valid_no_bet(analysis_date)
    if valid_no_bet:
        if not verified_no_combo_reports(str(source), written_off.game_tags):
            return emit("archive_skipped", analysis_date, "Zero-combo reports could not be verified.")
        report_names = [p.name for pattern in ("Game_*_Full_Analysis.md", "Game_*_Full_Analysis.txt")
                        for p in source.glob(pattern)]
        results_ready, results_reason = results_are_final(results_path, report_names=report_names)
        if not results_ready:
            return emit("archive_skipped", analysis_date,
                        f"Zero-combo day: results not final ({results_reason}); keeping the live folder.")
    if (rows_recorded <= 0 and not valid_no_bet) or not artifacts_exist:
        return emit(
            "archive_skipped",
            analysis_date,
            "Missing results-backed training artifacts; keeping the live folder in place.",
        )

    report_names = [p.name for pattern in ("Game_*_Full_Analysis.md", "Game_*_Full_Analysis.txt")
                    for p in source.glob(pattern)]
    results_ready, results_reason = results_are_final(results_path, report_names=report_names)
    if not results_ready:
        return emit("archive_skipped", analysis_date,
                    f"Results not final ({results_reason}); keeping the live folder.")

    verification_complete, verification_reason = verification_is_complete(
        verification_path,
        allow_empty=valid_no_bet,
    )
    if not verification_complete:
        return emit(
            "archive_skipped",
            analysis_date,
            f"Verification incomplete ({verification_reason}); keeping the live folder in place.",
        )

    # Only formal combos (verification above) gate the archive.  Observation legs
    # (model_obs / ou_model_obs / sgm_obs ...) can stay unresolvable forever (name
    # aliases, G-League stints), so they are reported, never allowed to block.
    warnings = ledger_pending_warnings(analysis_date, results_path)

    settlement_output = source / f"Dashboard_Settlement_Proposal_{analysis_date}.json"
    try:
        subprocess.run(
            [
                sys.executable,
                str(SETTLEMENT),
                "--nba-dir",
                str(source),
                "--output",
                str(settlement_output),
            ],
            cwd=WORKSPACE_ROOT,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        return emit(
            "settlement_export_failed",
            analysis_date,
            f"Settlement proposal exited with code {exc.returncode}; keeping live folder.",
        )

    return _archive(source, destination, analysis_date, **({"warnings": warnings} if warnings else {}))


def ledger_pending_warnings(analysis_date: str, results_path: Path) -> list[str]:
    try:
        from nba_daily_auto import nba_market_ledger
        preview = nba_market_ledger.settle(analysis_date, results_path, dry_run=True)
    except Exception as exc:  # diagnostics only; never blocks the post-game chain
        return [f"market_ledger_preview_failed:{type(exc).__name__}"]
    pending = int(preview.get("pending") or 0)
    return [f"market_ledger_legs_pending_including_possible_featured:{pending}"] if pending else []


EVIDENCE_DIR = "_prediction_snapshots"


def _is_live(folder: Path) -> bool:
    """淨係剩 `_prediction_snapshots`（同 .DS_Store）**而且嗰日已經有歸檔** = 歸檔留低嘅證據殼，唔係 live。"""
    if not folder.is_dir():
        return False
    names = {c.name for c in folder.iterdir()}
    shell = bool(names & {EVIDENCE_DIR, EVIDENCE_DIR + ".offloaded.json"}) and names <= {
        EVIDENCE_DIR, EVIDENCE_DIR + ".offloaded.json", ".DS_Store"
    }
    return not (shell and any(NBA_ANALYSIS.glob(f"{folder.name}*")))


def _archive(source: Path, destination: Path, analysis_date: str, **extra: object) -> int:
    NBA_ANALYSIS.mkdir(parents=True, exist_ok=True)
    final_destination = destination
    if final_destination.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        final_destination = NBA_ANALYSIS / f"{source.name} rerun {stamp}"
    # 研究證據（evidence/records/prediction）用絕對路徑指住 live 位置嘅 `_prediction_snapshots`
    # 同埋 sha256 封印。成個資料夾搬走 = 之後每次覆核都驗唔到（10-21 起 research-review 日日 failed，
    # EXP-20261125-03）。所以快照**抄**一份去歸檔、原本留低；其他嘢照搬。
    final_destination.mkdir(parents=True)
    for child in sorted(source.iterdir()):
        target = final_destination / child.name
        if child.name == EVIDENCE_DIR:
            shutil.copytree(child, target, copy_function=shutil.copy2)
        elif child.name == EVIDENCE_DIR + ".offloaded.json":
            shutil.copy2(child, target)
        else:
            shutil.move(str(child), str(target))
    if not any(source.iterdir()):
        source.rmdir()
    return emit(
        "archived",
        analysis_date,
        "Review complete and folder archived.",
        archive_path=str(final_destination),
        **extra,
    )


def emit(status: str, analysis_date: str, message: str, **extra: object) -> int:
    print(json.dumps({"status": status, "analysis_date": analysis_date, "message": message, **extra}, ensure_ascii=False))
    return 0 if status in {"skipped", "archived", "archive_skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
