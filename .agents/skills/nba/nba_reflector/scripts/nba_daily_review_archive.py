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
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = SCRIPT_DIR.parents[4]
REFLECTOR = SCRIPT_DIR / "nba_reflector_orchestrator.py"
SETTLEMENT = WORKSPACE_ROOT / "Horse_Racing_Dashboard" / "settle_dashboard_bets.py"

sys.path.insert(0, str(WORKSPACE_ROOT))
from wongchoi_paths import NBA_ANALYSIS  # noqa: E402

sys.path.insert(0, str(SCRIPT_DIR.parents[1] / "nba_daily_auto"))
import nba_no_prediction  # noqa: E402
from nba_reflector_orchestrator import analysis_to_us_date, verified_no_combo_reports  # noqa: E402
from verify_props_hits import match_report_to_game  # noqa: E402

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
    sys.path.insert(0, str(SCRIPT_DIR.parents[1]))
    from nba_postponed_void import read as read_postponed
    from nba_schedule import canonical_game_tag
    postponed = read_postponed(path.parent)
    tags = [canonical_game_tag(Path(name).name.removeprefix("Game_").split("_Full_Analysis")[0])
            for name in report_names]
    try:
        brief = json.loads(path.read_text(encoding="utf-8"))
        games = brief["games"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return False, f"results_brief_unreadable:{exc}"
    if brief.get("_version") != "RESULTS_BRIEF_V1" or not isinstance(games, list):
        return False, "results_brief_empty_or_unsupported"
    all_void = bool(tags) and all(tag in postponed for tag in tags)
    if all_void and any("final" in str(g.get("status") or "").lower() for g in games if isinstance(g, dict)):
        all_void = False
    if all_void:
        expected_date = path.stem.removeprefix("Results_Brief_")
        try:
            valid_entries = all(
                postponed[tag].get("rule") == "48h"
                and postponed[tag].get("void_reason") == "postponed_no_result"
                and datetime.fromisoformat(postponed[tag]["decided_at_utc"].replace("Z", "+00:00"))
                    >= datetime.fromisoformat(postponed[tag]["tip_utc"].replace("Z", "+00:00")) + timedelta(hours=48)
                for tag in tags
            )
        except (KeyError, TypeError, ValueError):
            valid_entries = False
        game_tags = {canonical_game_tag(f"{(g.get('away') or {}).get('team', '')}_{(g.get('home') or {}).get('team', '')}") for g in games if isinstance(g, dict)}
        valid_brief = (brief.get("date") == expected_date and type(brief.get("total_games")) is int
                       and brief["total_games"] == len(games) and game_tags.issubset(set(tags))
                       and all(isinstance(g, dict) and str(g.get("status") or "").strip().lower() == "postponed" for g in games))
        if valid_entries and valid_brief:
            return True, "all_games_postponed_void"
        return False, "invalid_all_void_evidence"
    if not games:
        return False, "results_brief_empty_or_unsupported"
    def game_tag(game):
        return canonical_game_tag(f"{(game.get('away') or {}).get('team', '')}_{(game.get('home') or {}).get('team', '')}")
    pending = [
        str(game.get("game_id") or "?")
        for game in games
        if game_tag(game) not in postponed and "final" not in str(game.get("status") or "").lower()
    ]
    if pending:
        return False, "games_not_final:" + ",".join(pending)
    missing = [name for name in report_names if match_report_to_game(name, games) is None
               and canonical_game_tag(Path(name).name.removeprefix("Game_").split("_Full_Analysis")[0]) not in postponed]
    if missing:
        return False, "games_missing_results:" + ",".join(missing)
    return True, "all_games_postponed_void" if all_void else "final"


def all_reports_postponed(source: Path, report_names) -> bool:
    sys.path.insert(0, str(SCRIPT_DIR.parents[1]))
    from nba_postponed_void import verdict_for
    from nba_schedule import canonical_game_tag
    tags = [canonical_game_tag(Path(name).name.removeprefix('Game_').split('_Full_Analysis')[0])
            for name in report_names]
    return bool(tags) and all(verdict_for(source, tag) for tag in tags)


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

    report_names = [p.name for pattern in ("Game_*_Full_Analysis.md", "Game_*_Full_Analysis.txt")
                    for p in source.glob(pattern)]
    try:
        subprocess.run(command, cwd=WORKSPACE_ROOT, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        results_path = source / f"Results_Brief_{analysis_to_us_date(analysis_date)}.json"
        ready, reason = results_are_final(results_path, report_names=report_names)
        # The extractor uses this exact message for an empty scoreboard or an
        # unreachable ESPN. The durable per-game voids independently cover all reports.
        if "該日期冇 NBA 賽事，或 ESPN 呼叫失敗" not in (exc.stdout or "") or not ready or not all_reports_postponed(source, report_names):
            return emit("review_failed", analysis_date, f"Reflector exited with code {exc.returncode}.")
        if not results_path.exists():
            results_path.write_text(json.dumps({"_version": "RESULTS_BRIEF_V1", "games": []}), encoding="utf-8")
        verification_path = source / f"Props_Verification_{analysis_to_us_date(analysis_date)}.json"
        try:
            subprocess.run([sys.executable, str(SCRIPT_DIR / "verify_props_hits.py"), "--results", str(results_path),
                            "--predictions", str(source), "--output", str(verification_path)],
                           cwd=WORKSPACE_ROOT, check=True, capture_output=True, text=True)
            subprocess.run(command + ["--skip-fetch"], cwd=WORKSPACE_ROOT, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as retry_exc:
            return emit("review_failed", analysis_date, f"All-void reflector retry exited with code {retry_exc.returncode}.")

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
            results_ready, results_reason = results_are_final(results_path, report_names=report_names)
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

    return _archive(source, destination, analysis_date)


EVIDENCE_DIR = "_prediction_snapshots"


def _is_live(folder: Path) -> bool:
    """淨係剩 `_prediction_snapshots`（同 .DS_Store）**而且嗰日已經有歸檔** = 歸檔留低嘅證據殼，唔係 live。"""
    if not folder.is_dir():
        return False
    names = {c.name for c in folder.iterdir()}
    shell = EVIDENCE_DIR in names and names <= {EVIDENCE_DIR, ".DS_Store"}
    return not (shell and any(NBA_ANALYSIS.glob(f"{folder.name}*")))


def _archive(source: Path, destination: Path, analysis_date: str, **extra: str) -> int:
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


def emit(status: str, analysis_date: str, message: str, **extra: str) -> int:
    print(json.dumps({"status": status, "analysis_date": analysis_date, "message": message, **extra}, ensure_ascii=False))
    return 0 if status in {"skipped", "archived", "archive_skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
