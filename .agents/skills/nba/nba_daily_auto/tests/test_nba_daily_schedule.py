from __future__ import annotations

import pytest

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo


AUTO_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AUTO_DIR))
import nba_daily_schedule as schedule  # noqa: E402


SYDNEY = ZoneInfo("Australia/Sydney")


class _Log:
    def __init__(self) -> None:
        self.steps = []

    def step(self, name, status, **detail):
        self.steps.append((name, status, detail))


def _complete_analysis(folder: Path, target_date: str, tag: str = "BOS_LAL") -> None:
    (folder / f"Sportsbet_Odds_{tag}.json").write_text(
        json.dumps({"target_analysis_date": target_date, "matchup": "BOS @ LAL"}),
        encoding="utf-8",
    )
    (folder / f"nba_game_data_{tag}.json").write_text("{}\n", encoding="utf-8")
    (folder / f"Game_{tag}_Full_Analysis.md").write_text("A" * 2500, encoding="utf-8")
    (folder / "NBA_All_SGM_Report.txt").write_text("SGM\n", encoding="utf-8")
    (folder / "NBA_Banker_Report.txt").write_text("BANKER\n", encoding="utf-8")
    (folder / "_nba_session_state.md").write_text("PIPELINE_COMPLETE\n", encoding="utf-8")


class NbaDailyScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.control_state = tempfile.TemporaryDirectory()
        self.addCleanup(self.control_state.cleanup)
        environment = mock.patch.dict(
            os.environ,
            {
                "WONGCHOI_CONTROL_STATE_ROOT": self.control_state.name,
                "WC_REQUIRE_EVIDENCE": "0",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)

    def test_evening_targets_tomorrow_and_morning_targets_today(self) -> None:
        evening = datetime(2026, 10, 20, 21, 0, tzinfo=SYDNEY)
        morning = datetime(2026, 10, 21, 6, 30, tzinfo=SYDNEY)
        self.assertEqual(schedule.pregame_target(evening).isoformat(), "2026-10-21")
        self.assertEqual(schedule.pregame_target(morning).isoformat(), "2026-10-21")

    def test_verified_sportsbet_tags_exclude_stale_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21", "BOS_LAL")
            (folder / "Sportsbet_Odds_NYK_MIA.json").write_text(
                json.dumps({"target_analysis_date": "2026-10-20"}), encoding="utf-8"
            )
            self.assertEqual(schedule.sportsbet_tags(folder, "2026-10-21"), ["BOS_LAL"])

    def test_analysis_gate_rejects_fill_and_missing_aggregate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21")
            report = folder / "Game_BOS_LAL_Full_Analysis.md"
            report.write_text("[FILL]" + "A" * 2500, encoding="utf-8")
            (folder / "NBA_Banker_Report.txt").unlink()
            problems = schedule.validate_analysis(folder, "2026-10-21", ["BOS_LAL"])
            self.assertIn("fill_residual:Game_BOS_LAL_Full_Analysis.md", problems)
            self.assertIn("missing_or_empty:NBA_Banker_Report.txt", problems)

    def test_snapshot_copies_artifacts_with_hash_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21")
            snapshot = schedule.create_prediction_snapshot(folder, "2026-10-21", ["BOS_LAL"])
            manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["game_tags"], ["BOS_LAL"])
            self.assertEqual(manifest["target_date"], "2026-10-21")
            self.assertEqual(manifest["season_context"]["season_phase"], "EARLY_REGULAR")
            self.assertEqual(manifest["snapshot_role"], "production")
            self.assertTrue(manifest["append_only"])
            files = {item["name"]: item for item in manifest["files"]}
            self.assertEqual(len(files["Game_BOS_LAL_Full_Analysis.md"]["sha256"]), 64)
            self.assertEqual(manifest["domain"], "nba")
            self.assertEqual(manifest["event_id"], "2026-10-21")
            self.assertEqual(manifest["research_evidence"]["status"], "blocked")
            self.assertEqual(
                (snapshot / "Game_BOS_LAL_Full_Analysis.md").read_text(encoding="utf-8"),
                "A" * 2500,
            )

    def test_offseason_pregame_is_dormant_without_orchestrator(self) -> None:
        log = _Log()
        with mock.patch.object(schedule, "load_espn_schedule", return_value=(set(), True)), mock.patch.object(
            schedule, "load_espn_events", return_value=({}, True)), mock.patch.object(
            schedule, "_run"
        ) as run:
            status = schedule.run_pregame("2026-08-25", log)
        self.assertEqual(status, "dormant")
        run.assert_not_called()

    def test_schedule_outage_is_not_false_dormant(self) -> None:
        log = _Log()
        with mock.patch.object(schedule, "load_espn_schedule", return_value=(set(), False)):
            with self.assertRaises(schedule.TemporaryFailure):
                schedule.run_pregame("2026-08-25", log)

    def test_offseason_with_unexpected_official_games_fails_closed(self) -> None:
        with mock.patch.object(
            schedule, "load_espn_schedule", return_value=({"BOS_LAL"}, True)
        ):
            with self.assertRaisesRegex(
                schedule.TemporaryFailure,
                "official_games_found_during_configured_off_season",
            ):
                schedule.run_pregame("2026-08-26", _Log())

    def test_preseason_runs_shadow_without_deploy_or_betting_card(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-10")
            snapshot = folder / "_prediction_snapshots" / "snapshot-1"
            snapshot.mkdir(parents=True)
            with mock.patch.object(
                schedule, "load_espn_schedule", return_value=({"BOS_LAL"}, True)
            ), mock.patch.object(
                schedule, "live_dir", return_value=folder
            ), mock.patch.object(
                schedule, "latest_snapshot", return_value=snapshot
            ), mock.patch.object(
                schedule, "_deploy"
            ) as deploy, mock.patch.object(
                schedule,
                "notify_once",
                return_value={"ok": True, "status": "sent"},
            ), mock.patch.object(
                schedule, "export_nba_snapshot"
            ) as export:
                status = schedule.run_pregame("2026-10-10", _Log())
            self.assertEqual(status, "shadow_complete")
            deploy.assert_not_called()
            export.assert_not_called()

    def test_warmup_snapshot_never_deploys_or_sends_content_card(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21")
            snapshot = folder / "_prediction_snapshots" / "warmup"
            snapshot.mkdir(parents=True)
            with mock.patch.object(
                schedule, "load_espn_schedule", return_value=({"BOS_LAL"}, True)
            ), mock.patch.object(
                schedule, "live_dir", return_value=folder
            ), mock.patch.object(
                schedule, "latest_snapshot", return_value=snapshot
            ), mock.patch.object(
                schedule, "_deploy"
            ) as deploy, mock.patch.object(
                schedule, "export_nba_snapshot"
            ) as export, mock.patch.object(
                schedule,
                "notify_once",
                return_value={"ok": True, "status": "sent"},
            ):
                status = schedule.run_pregame(
                    "2026-10-21",
                    _Log(),
                    freshness_role=schedule.FreshnessRole.WARMUP,
                )
            self.assertEqual(status, "warmup_complete")
            deploy.assert_not_called()
            export.assert_not_called()

    def test_production_refresh_does_not_reuse_warmup_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21")
            warmup = folder / "_prediction_snapshots" / "warmup"
            warmup.mkdir(parents=True)
            production = folder / "_prediction_snapshots" / "production"
            now = datetime(2026, 10, 21, 0, 30, tzinfo=SYDNEY)

            def latest(_folder, *, role=None):
                return warmup if role is schedule.FreshnessRole.WARMUP else None

            with mock.patch.object(
                schedule, "live_dir", return_value=folder
            ), mock.patch.object(
                schedule, "latest_snapshot", side_effect=latest
            ), mock.patch.object(
                schedule, "refresh_sportsbet_odds"
            ) as refresh, mock.patch.object(
                schedule, "_run_orchestrator_refresh"
            ) as orchestrate, mock.patch.object(
                schedule, "create_prediction_snapshot", return_value=production
            ) as create, mock.patch.object(
                schedule, "_deploy", return_value="ok"
            ), mock.patch.object(
                schedule,
                "notify_once",
                return_value={"ok": True, "status": "sent"},
            ), mock.patch.object(
                schedule, "export_nba_snapshot", return_value={}
            ), mock.patch.object(
                schedule, "nba_betting_message", return_value="card"
            ):
                status = schedule.run_pregame(
                    "2026-10-21",
                    _Log(),
                    freshness_role=schedule.FreshnessRole.PRODUCTION,
                    at=now,
                    schedule_events=({"BOS_LAL": now + timedelta(hours=8)}, True),
                )
            self.assertEqual(status, "complete")
            refresh.assert_called_once()
            orchestrate.assert_called_once()
            self.assertIs(
                create.call_args.kwargs["role"], schedule.FreshnessRole.PRODUCTION
            )

    def test_final_refresh_updates_only_unstarted_games(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21", "BOS_LAL")
            _complete_analysis(folder, "2026-10-21", "NYK_MIA")
            production = folder / "_prediction_snapshots" / "production"
            production.mkdir(parents=True)
            (production / "manifest.json").write_text(
                '{"snapshot_role":"production"}\n', encoding="utf-8"
            )
            final = folder / "_prediction_snapshots" / "final"
            now = datetime(2026, 10, 21, 6, 30, tzinfo=SYDNEY)
            started_before = schedule._artifact_hashes(folder, {"BOS_LAL"})

            def latest(_folder, *, role=None):
                return production if role is schedule.FreshnessRole.PRODUCTION else None

            def rerun(_date, _folder, *, refreshable_tags, schedule_tags, log):
                self.assertEqual(refreshable_tags, {"NYK_MIA"})
                self.assertEqual(schedule_tags, {"BOS_LAL", "NYK_MIA"})
                (folder / "nba_game_data_NYK_MIA.json").write_text(
                    '{"refreshed":true}\n', encoding="utf-8"
                )

            with mock.patch.object(
                schedule, "live_dir", return_value=folder
            ), mock.patch.object(
                schedule, "latest_snapshot", side_effect=latest
            ), mock.patch.object(
                schedule, "refresh_sportsbet_odds"
            ), mock.patch.object(
                schedule, "_run_orchestrator_refresh", side_effect=rerun
            ), mock.patch.object(
                schedule, "create_prediction_snapshot", return_value=final
            ) as create, mock.patch.object(
                schedule, "_deploy", return_value="ok"
            ), mock.patch.object(
                schedule,
                "notify_once",
                return_value={"ok": True, "status": "sent"},
            ), mock.patch.object(
                schedule, "export_nba_snapshot", return_value={}
            ), mock.patch.object(
                schedule, "nba_betting_message", return_value="card"
            ):
                status = schedule.run_pregame(
                    "2026-10-21",
                    _Log(),
                    freshness_role=schedule.FreshnessRole.FINAL_REFRESH,
                    at=now,
                    schedule_events=(
                        {
                            "BOS_LAL": now - timedelta(minutes=1),
                            "NYK_MIA": now + timedelta(hours=2),
                        },
                        True,
                    ),
                )
            self.assertEqual(status, "complete")
            self.assertEqual(
                schedule._artifact_hashes(folder, {"BOS_LAL"}), started_before
            )
            self.assertEqual(create.call_args.kwargs["refreshable_tags"], ["NYK_MIA"])

    def test_final_refresh_without_material_change_keeps_production_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-21")
            production = folder / "_prediction_snapshots" / "production"
            production.mkdir(parents=True)
            (production / "manifest.json").write_text(
                '{"snapshot_role":"production"}\n', encoding="utf-8"
            )
            now = datetime(2026, 10, 21, 6, 30, tzinfo=SYDNEY)

            def latest(_folder, *, role=None):
                return production if role in {schedule.FreshnessRole.PRODUCTION, None} else None

            with mock.patch.object(
                schedule, "live_dir", return_value=folder
            ), mock.patch.object(
                schedule, "latest_snapshot", side_effect=latest
            ), mock.patch.object(
                schedule, "refresh_sportsbet_odds"
            ), mock.patch.object(
                schedule, "_run_orchestrator_refresh"
            ), mock.patch.object(
                schedule, "create_prediction_snapshot"
            ) as create, mock.patch.object(
                schedule, "_deploy"
            ) as deploy, mock.patch.object(
                schedule, "notify_once"
            ) as notify:
                status = schedule.run_pregame(
                    "2026-10-21",
                    _Log(),
                    freshness_role=schedule.FreshnessRole.FINAL_REFRESH,
                    at=now,
                    schedule_events=({"BOS_LAL": now + timedelta(hours=2)}, True),
                )
            self.assertEqual(status, "complete")
            create.assert_not_called()
            deploy.assert_not_called()
            notify.assert_not_called()

    def test_odds_refresh_restores_started_game_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            started = folder / "Sportsbet_Odds_BOS_LAL.json"
            unstarted = folder / "Sportsbet_Odds_NYK_MIA.json"
            started.write_text("old-started", encoding="utf-8")
            unstarted.write_text("old-unstarted", encoding="utf-8")

            def crawl(command, timeout=3600):
                started.write_text("new-started", encoding="utf-8")
                unstarted.write_text("new-unstarted", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

            with mock.patch.object(schedule, "_run", side_effect=crawl):
                schedule.refresh_sportsbet_odds(
                    folder,
                    "2026-10-21",
                    protected_tags={"BOS_LAL"},
                    log=_Log(),
                )
            self.assertEqual(started.read_text(encoding="utf-8"), "old-started")
            self.assertEqual(unstarted.read_text(encoding="utf-8"), "new-unstarted")

    def test_schedule_coverage_gate_rejects_missing_and_unexpected_games(self) -> None:
        problems = schedule.schedule_coverage_problems(
            {"BOS_LAL", "NYK_MIA"}, ["BOS_LAL", "CHI_WAS"]
        )
        self.assertEqual(
            problems,
            ["missing_official_game:NYK_MIA", "unexpected_game:CHI_WAS"],
        )

    def test_last_json_line_ignores_reflector_chatter(self) -> None:
        payload = schedule._last_json_line('progress\n{"status":"archived","analysis_date":"2026-10-21"}\n')
        self.assertEqual(payload["status"], "archived")

    def test_postgame_keeps_live_folder_when_results_are_not_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='{"status":"archive_skipped","message":"results not ready"}\n',
                stderr="",
            )
            with mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "latest_snapshot", return_value=folder / "snapshot"
            ), mock.patch.object(schedule, "_run", return_value=result):
                with self.assertRaises(schedule.TemporaryFailure):
                    schedule.run_postgame("2026-10-21", _Log())
            self.assertTrue(folder.is_dir())

    def test_postgame_skips_empty_failed_pregame_without_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            log = _Log()
            with mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "_run"
            ) as run, mock.patch.object(schedule, "_deploy") as deploy, mock.patch.object(
                schedule, "notify_once"
            ) as notify:
                status = schedule.run_postgame("2026-10-08", log)
            self.assertEqual(status, "dormant")
            self.assertEqual(log.steps[-1], (
                "postgame", "dormant", {"reason": "no_prediction_artifacts"}
            ))
            self.assertTrue(folder.is_dir())
            self.assertEqual(list(folder.iterdir()), [])
            run.assert_not_called()
            deploy.assert_not_called()
            notify.assert_not_called()

    def test_odds_refresh_failure_restores_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            odds = folder / "Sportsbet_Odds_BOS_LAL.json"
            odds.write_bytes(b'{"original":true}')
            extra = folder / "Sportsbet_Odds_NYK_MIA.json"

            def failed_refresh(*args, **kwargs):
                odds.write_bytes(b'{"partial":true}')
                extra.write_bytes(b"{}")
                return subprocess.CompletedProcess(args=[], returncode=75, stdout="no odds", stderr="")

            with mock.patch.object(schedule, "_run", side_effect=failed_refresh):
                with self.assertRaisesRegex(schedule.TemporaryFailure, "sportsbet_refresh_exit_75"):
                    schedule.refresh_sportsbet_odds(
                        folder, "2026-10-08", protected_tags={"BOS_LAL"}, log=_Log()
                    )
            self.assertEqual(odds.read_bytes(), b'{"original":true}')
            self.assertFalse(extra.exists())

    def test_postgame_still_blocks_partial_analysis_without_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "Sportsbet_Odds_BOS_LAL.json").write_text("{}", encoding="utf-8")
            with mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "_run"
            ) as run:
                with self.assertRaisesRegex(
                    schedule.TemporaryFailure, "live_analysis_has_no_prediction_snapshot"
                ):
                    schedule.run_postgame("2026-10-08", _Log())
            run.assert_not_called()

    def test_postgame_still_blocks_complete_analysis_without_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _complete_analysis(folder, "2026-10-08")
            with mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "create_prediction_snapshot"
            ) as create:
                with self.assertRaises(schedule.TemporaryFailure):
                    schedule.run_postgame("2026-10-08", _Log())
            create.assert_not_called()

    def test_startup_continues_pregame_without_empty_folder_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = _Log()
            log.payload = {"warnings": []}
            now = datetime(2026, 10, 9, 9, 0, tzinfo=SYDNEY)
            with mock.patch.object(schedule, "live_dir", return_value=Path(tmp)), mock.patch.object(
                schedule, "now_sydney", return_value=now
            ), mock.patch.object(schedule, "run_pregame", return_value="shadow_complete") as pregame, mock.patch.object(
                schedule, "load_espn_events", return_value=[]
            ), mock.patch.object(schedule, "notify_once") as notify:
                status = schedule.run_startup(log)
            self.assertEqual(status, "shadow_complete")
            self.assertEqual(log.payload["warnings"], [])
            self.assertEqual(pregame.call_args.args[0], "2026-10-09")
            notify.assert_not_called()

    def test_postgame_deploys_only_after_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='{"status":"archived","archive_path":"/archive/day"}\n',
                stderr="",
            )
            log = _Log()
            with mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "latest_snapshot", return_value=folder / "snapshot"
            ), mock.patch.object(schedule, "_run", return_value=result), mock.patch.object(
                schedule, "_deploy", return_value="ok"
            ) as deploy, mock.patch.object(schedule, "notify_once"), mock.patch.object(
                schedule, "record_settlement_for_event"
            ) as writer:
                status = schedule.run_postgame("2026-10-21", log)
            self.assertEqual(status, "archived")
            deploy.assert_called_once()
            writer.assert_not_called()
            self.assertIn("blocked", [state for name, state, _ in log.steps if name == "settlement_evidence"])

    def test_track_only_sgm_postgame_still_refreshes_reliability(self) -> None:
        """reliability_latest.json froze at 2026-11-16: it was only built inside `if SGM_TELEGRAM`."""
        self.assertFalse(schedule.SGM_TELEGRAM)
        order = []
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "live"
            archive = Path(tmp) / "archive"
            folder.mkdir()
            archive.mkdir()
            result = subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout=json.dumps({"status": "archived", "archive_path": str(archive)}) + "\n", stderr="")
            with mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "latest_snapshot", return_value=folder / "snapshot"
            ), mock.patch.object(schedule, "_run", return_value=result), mock.patch.object(
                schedule, "_deploy", side_effect=lambda *args: order.append("deploy") or "ok"
            ), mock.patch.object(schedule, "_record_settlement_evidence"), mock.patch.object(
                schedule, "_record_no_prediction_ledger"
            ), mock.patch.object(schedule, "_settle_market_ledger"), mock.patch.object(
                schedule, "_forward_tracker"
            ), mock.patch.object(schedule, "_record_roi_board", side_effect=lambda *args: order.append("board") or False), mock.patch.object(
                schedule, "_steady_stop_text", return_value="STEADY"
            ), mock.patch.object(schedule, "_featured_postgame_text", return_value="FEATURED"), mock.patch.object(
                schedule, "_reliability_text", return_value="RELIABILITY"
            ) as reliability, mock.patch.object(
                schedule, "notify_once", return_value={"status": "sent"}
            ) as notify:
                self.assertEqual(schedule.run_postgame("2026-11-24", _Log()), "archived")
        self.assertEqual(order, ["board", "deploy"])
        reliability.assert_called_once()
        content = [c.args[1] for c in notify.call_args_list if c.kwargs.get("audience") == "content"]
        self.assertEqual(content, ["FEATURED"])  # the calibration line stays out of the 精選-only push

    def test_postgame_deploy_exception_does_not_block_reporting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, archive = root / "live", root / "archive"
            folder.mkdir()
            archive.mkdir()
            result = subprocess.CompletedProcess([], 0, json.dumps({"status": "archived", "archive_path": str(archive)}), "")
            log = _Log()
            with mock.patch.object(schedule, "STATE_DIR", root), mock.patch.object(schedule, "live_dir", return_value=folder), mock.patch.object(
                schedule, "latest_snapshot", return_value=folder / "snapshot"
            ), mock.patch.object(schedule, "_run", return_value=result), mock.patch.object(
                schedule, "_deploy", side_effect=RuntimeError("deploy failed")
            ), mock.patch.object(schedule, "_record_settlement_evidence"), mock.patch.object(
                schedule, "_record_no_prediction_ledger"
            ), mock.patch.object(schedule, "_settle_market_ledger"), mock.patch.object(schedule, "_forward_tracker"), mock.patch.object(
                schedule, "_post_review"
            ), mock.patch.object(schedule, "_record_roi_board", return_value=False) as roi, mock.patch.object(
                schedule, "_steady_stop_text", return_value="steady"
            ) as stop, mock.patch.object(schedule, "_featured_postgame_text", return_value="featured"), mock.patch.object(
                schedule, "_reliability_text", return_value="reliability"
            ), mock.patch.object(schedule, "notify_once", return_value={"status": "sent"}) as notify, mock.patch.dict(
                os.environ, {"WC_DISABLE_POST_SUCCESS_DEPLOY": "0"}
            ):
                self.assertEqual(schedule.run_postgame("2026-11-24", log), "archived")
            self.assertTrue((root / "dashboard_pending_2026-11-24.json").exists())
            self.assertTrue(any(name == "dashboard" and state == "failed" for name, state, _ in log.steps))
            roi.assert_called_once()
            stop.assert_called_once()
            self.assertTrue(any(c.kwargs.get("audience") == "content" for c in notify.call_args_list))

    def test_archived_day_retries_exact_frozen_settlement_without_deploy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_live = Path(tmp) / "missing"
            archive = Path(tmp) / "2026-10-21 NBA Analysis"
            frozen = tuple(archive / name for name in ("one.json", "two.json", "three.json"))
            log = _Log()
            with mock.patch.object(schedule, "live_dir", return_value=missing_live), mock.patch.object(
                schedule, "archived_dirs", return_value=[archive]
            ), mock.patch.object(schedule, "freeze_settlement_artifacts", return_value=frozen), mock.patch.object(
                schedule, "record_settlement_for_event", return_value={"status": "duplicate"}
            ) as writer, mock.patch.object(schedule, "_deploy") as deploy:
                self.assertEqual(schedule.run_postgame("2026-10-21", log), "already_archived")
            self.assertEqual(writer.call_args.kwargs["artifacts"], frozen)
            deploy.assert_not_called()
            self.assertIn(("postgame", "already_archived", {}), log.steps)

    def test_multiple_archive_candidates_block_research_without_selecting_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = _Log()
            with mock.patch.object(schedule, "live_dir", return_value=Path(tmp) / "missing"), mock.patch.object(
                schedule, "archived_dirs", return_value=[Path(tmp) / "first", Path(tmp) / "second"]
            ), mock.patch.object(schedule, "freeze_settlement_artifacts") as capture:
                self.assertEqual(schedule.run_postgame("2026-10-21", log), "already_archived")
            capture.assert_not_called()
            self.assertIn(("settlement_evidence", "blocked", {"reason": "ambiguous_archive_paths"}), log.steps)

    def test_betting_message_uses_only_validated_export_values(self) -> None:
        snapshot = {
            "validation_status": "valid",
            "warnings": [],
            "recommendations": [
                {
                    "category": "banker",
                    "bet_type": "single",
                    "decision": "BET",
                    "validation_status": "valid",
                    "event_name": "BOS @ LAL",
                    "selection": "Player A 20+ PTS",
                    "odds": 1.72,
                    "metrics": {
                        "model_probability": 0.74,
                        "edge": 0.08,
                        "expected_value": 0.051,
                    },
                },
                {
                    "category": "sgm",
                    "bet_type": "combo",
                    "decision": "BET",
                    "validation_status": "valid",
                    "event_name": "BOS @ LAL",
                    "selection": "組合 1",
                    "odds": 2.12,
                    "risk": "Low",
                    "metrics": {"model_probability": 0.61, "average_edge": 0.05},
                    "legs": [
                        {
                            "selection": "Player A 20+ PTS",
                            "odds": 1.72,
                            "metrics": {
                                "model_probability": 0.74,
                                "expected_value": 0.051,
                            },
                        }
                    ],
                },
            ],
        }
        message = schedule.nba_betting_message("2026-10-21", snapshot)
        self.assertIn("Banker｜BOS @ LAL", message)
        self.assertIn("Player A 20+ PTS @1.72", message)
        self.assertIn("模型命中率 74.0%", message)
        self.assertIn("SGM｜BOS @ LAL｜@2.12", message)
        self.assertIn("模型唔保證盈利", message)

    def test_betting_message_emits_explicit_no_bet(self) -> None:
        message = schedule.nba_betting_message(
            "2026-10-21",
            {
                "validation_status": "blocked",
                "warnings": ["no_validated_nba_combos"],
                "recommendations": [],
            },
        )
        self.assertIn("今日 NO BET", message)

    def test_betting_message_blocks_partial_analysis(self) -> None:
        with self.assertRaisesRegex(ValueError, "telegram_betting_card_blocked:partial"):
            schedule.nba_betting_message(
                "2026-10-21",
                {
                    "validation_status": "partial",
                    "warnings": ["missing_matching_sportsbet_json"],
                    "recommendations": [
                        {
                            "decision": "BET",
                            "validation_status": "valid",
                            "category": "banker",
                        }
                    ],
                },
            )

    def test_notify_once_deduplicates_successful_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "telegram.json"
            with mock.patch.object(schedule, "NOTIFICATION_STATE", state_path), mock.patch.object(
                schedule,
                "send_message",
                return_value={"ok": True, "status": "sent", "sent_parts": 1, "total_parts": 1, "sent_targets": 1},
            ) as send:
                first = schedule.notify_once("same-key", "hello", audience="content")
                second = schedule.notify_once("same-key", "hello", audience="content")
            self.assertEqual(first["status"], "sent")
            self.assertEqual(second["status"], "duplicate_skipped")
            send.assert_called_once_with("hello", audience="content", dry_run=False, retry_on_uncertain=False)

    def test_postgame_message_excludes_unresolved_legs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            (archive / "Reflector_Training_Snapshot_2026-10-21.csv").write_text(
                "cleared,status\n1,verified\n0,verified\n,unresolved\n",
                encoding="utf-8",
            )
            (archive / "Dashboard_Settlement_Proposal_2026-10-21.json").write_text(
                json.dumps({"summary": {"nba": 2}}),
                encoding="utf-8",
            )
            (archive / "Reflector_Run_Summary_2026-10-21.json").write_text(
                json.dumps(
                    {
                        "ml_summary": {
                            "status": "ok",
                            "baseline": {"brier": 0.24},
                            "ml_model": {"brier": 0.21},
                        }
                    }
                ),
                encoding="utf-8",
            )
            message = schedule.postgame_message("2026-10-21", archive)
        self.assertIn("已核實 legs：2/3｜命中 1｜失手 1｜作廢 0", message)
        self.assertIn("命中率：50.0%", message)
        self.assertIn("未落實 legs：1", message)
        self.assertIn("baseline 0.24｜ML 0.21", message)


    def test_betting_card_is_validated_at_the_snapshot_freeze_instant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp)
            frozen = "2026-10-29T00:39:10.407771+11:00"
            (snapshot / "manifest.json").write_text(json.dumps({"created_at": frozen}))
            with mock.patch.object(schedule, "nba_publication_firewall", return_value=(True, [])) as firewall:
                self.assertEqual(schedule.card_firewall(snapshot)("report.md", "odds.json"), (True, []))
            firewall.assert_called_once_with(
                "report.md", "odds.json", validation_time=datetime.fromisoformat(frozen))
            for manifest in ({}, {"created_at": "2026-10-29T00:39:10"}):
                (snapshot / "manifest.json").write_text(json.dumps(manifest))
                self.assertIs(schedule.card_firewall(snapshot), schedule.nba_publication_firewall)

    def test_partial_snapshot_sends_card_for_frozen_games_only(self) -> None:
        # The SGM push itself is off (Kelvin 2026-11-16); this pins the card it would send.
        patcher = mock.patch.object(schedule, "SGM_TELEGRAM", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        exported = {
            "validation_status": "partial",
            "recommendations": [
                {"id": "nba:2026-10-29:DEN_NOP:combo:1"},
                {"id": "nba:2026-10-29:LAL_LAC:combo:1"},
            ],
            "warnings": ["nba_firewall_blocked:LAL_LAC"],
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            schedule, "export_nba_snapshot", return_value=exported
        ), mock.patch.object(
            schedule, "nba_betting_message", return_value="TITLE\nBODY"
        ) as message, mock.patch.object(
            schedule, "notify_once", return_value={"ok": True, "status": "sent"}
        ) as notify:
            snapshot = Path(tmp) / "20261028-210500-000000"
            schedule.send_partial_betting_card("2026-10-29", snapshot, ["LAL_LAC", "OKC_DAL"], _Log())
        card_input = message.call_args.args[1]
        self.assertEqual([row["id"] for row in card_input["recommendations"]], ["nba:2026-10-29:DEN_NOP:combo:1"])
        self.assertEqual(card_input["warnings"], [])
        self.assertEqual(card_input["validation_status"], "valid")
        key, card = notify.call_args.args
        self.assertEqual(key, "pregame-card:2026-10-29:20261028-210500-000000")
        self.assertEqual(notify.call_args.kwargs, {"audience": "content"})
        self.assertTrue(card.startswith("TITLE（部分場次）\n⏳ 未開盤／未通過：LAL_LAC, OKC_DAL"))
        self.assertTrue(card.endswith("\nBODY"))

    def test_partial_card_is_not_sent_when_frozen_games_fail_validation(self) -> None:
        exported = {"validation_status": "partial", "recommendations": [{"id": "nba:2026-10-29:DEN_NOP:combo:1"}],
                    "warnings": ["nba_firewall_blocked:GSW_MIN"]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            schedule, "export_nba_snapshot", return_value=exported
        ), mock.patch.object(schedule, "notify_once") as notify:
            schedule.send_partial_betting_card("2026-10-29", Path(tmp) / "s", ["LAL_LAC"], _Log())
        notify.assert_not_called()

    def test_track_only_sgm_sends_no_partial_card(self) -> None:
        """Kelvin 2026-11-16: SGM is track-only, so no SGM card reaches content."""
        self.assertFalse(schedule.SGM_TELEGRAM)
        exported = {"validation_status": "partial", "recommendations": [{"id": "nba:2026-10-29:DEN_NOP:combo:1"}],
                    "warnings": []}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            schedule, "export_nba_snapshot", return_value=exported
        ), mock.patch.object(schedule, "nba_betting_message", return_value="TITLE\nBODY"), \
                mock.patch.object(schedule, "notify_once") as notify:
            schedule.send_partial_betting_card("2026-10-29", Path(tmp) / "s", ["LAL_LAC"], _Log())
        notify.assert_not_called()

    def test_unbuildable_sgm_card_still_sends_partial_featured_card(self) -> None:
        """SGM is track-only: a ValueError building it must not also withhold 精選 (Sol 2026-11-24)."""
        exported = {"validation_status": "partial", "recommendations": [], "warnings": []}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            schedule, "export_nba_snapshot", return_value=exported
        ), mock.patch.object(schedule, "nba_betting_message", side_effect=ValueError("no combos")), \
                mock.patch.object(schedule, "_send_featured_card") as featured:
            schedule.send_partial_betting_card("2026-11-25", Path(tmp) / "s", ["UTA_LAL"], _Log())
        featured.assert_called_once()

    # ── Kelvin 2026-11-10: SGM card stays daily; 大細盤精選 follows it; the board tracks both ──

    def test_roi_board_records_sgm_and_featured_as_separate_lines(self) -> None:
        self.assertFalse(hasattr(schedule, "sgm_retired"))
        tracking = {"status": "valid", "inception_date": "2026-10-25",
                    "covered_dates": ["2026-11-11"],
                    "records": [{"day": "2026-11-11", "state": "lost", "profit": -1}],
                    "featured_records": [{"day": "2026-11-11", "state": "won", "profit": 0.9},
                                         {"day": "2026-11-11", "state": "void", "profit": None}]}
        with mock.patch("services.nba_tracking.export_tracking", return_value=tracking), \
                mock.patch.object(schedule.nba_combo_roi, "write_reports",
                                  return_value={"daily": {"total": {"combos": 0, "settled": 0}}}), \
                mock.patch("wongchoi_roi.record_days", return_value={"latest": {"bets": 1}}) as record:
            self.assertTrue(schedule._record_roi_board("2026-11-11", _Log()))
        calls = {c.args[0]: c for c in record.call_args_list}
        self.assertEqual(set(calls), {"nba", "nba_featured"})
        self.assertEqual(calls["nba"].args[1], {"2026-11-11": {"bets": 1, "hits": 0, "stake": 1.0, "pnl": -1.0}})
        self.assertEqual(calls["nba"].kwargs["since"], "2026-10-25")
        self.assertEqual(calls["nba_featured"].args[1],
                         {"2026-11-11": {"bets": 1, "hits": 1, "stake": 1.0, "pnl": 0.9}})
        self.assertEqual(calls["nba_featured"].kwargs["since"], "2026-11-11")


if __name__ == "__main__":
    unittest.main()
# Role-specific launchd jobs preserve the intended slot even after sleep/wake
# catch-up.  A shared pregame label cannot tell which original trigger woke it.
def test_launchd_pregame_jobs_pin_each_freshness_role() -> None:
    launchd = Path(schedule.__file__).resolve().parent / "launchd"
    expected = {
        "warmup": ([(19, 0)], "warmup"),
        # 21:45 re-runs production for games whose player markets were not open
        # at 21:00; a completed production is `already_snapshotted`, so it is free.
        "production": ([(21, 0), (21, 45)], "production"),
        # Late refreshes catch game-time decisions 30-90 min before tip; each has its own
        # control-plane slot (see test_late_final_refreshes_get_their_own_slot_and_role).
        "final-refresh": ([(6, 30), (8, 30), (10, 0), (11, 30), (13, 0)], "final_refresh"),
    }
    for name, (slots, role) in expected.items():
        payload = plistlib.loads(
            (launchd / f"com.antigravity.nba-wong-choi.{name}.plist.template").read_bytes()
        )
        calendar = payload["StartCalendarInterval"]
        calendar = calendar if isinstance(calendar, list) else [calendar]
        assert [(item["Hour"], item["Minute"]) for item in calendar] == slots
        assert payload["ProgramArguments"][-2:] == ["--freshness-role", role]

    assert not (launchd / "com.antigravity.nba-wong-choi.pregame.plist.template").exists()


def test_launchd_runner_dispatches_through_manifest_control_plane() -> None:
    runner = (Path(schedule.__file__).resolve().parent / "run_nba_daily_schedule.sh").read_text()
    assert "shared_wong_choi/control_plane.py" in runner
    assert "--domain nba --mode" in runner


def test_postgame_message_accepts_verified_abstention_but_not_missing_legs(tmp_path):
    import pytest
    day = '2026-10-25'
    (tmp_path / f'Reflector_Training_Snapshot_{day}.csv').write_text('cleared,status\n')
    with pytest.raises(ValueError, match='missing_or_empty'):
        schedule.postgame_message(day, tmp_path)
    (tmp_path / f'Reflector_Run_Summary_{day}.json').write_text(json.dumps({
        'verified_no_combos': True, 'rows_recorded': 0,
    }))
    text = schedule.postgame_message(day, tmp_path)
    assert '正式推薦：0' in text
    assert '命中率：N/A' in text


def test_final_refresh_snapshot_only_satisfies_its_own_slot(tmp_path) -> None:
    snap = tmp_path / "s1"
    snap.mkdir()
    (snap / "manifest.json").write_text(json.dumps({"created_at": "2026-10-26T06:49:27+11:00"}))
    at = lambda h, m: datetime(2026, 10, 26, h, m, tzinfo=SYDNEY)
    assert schedule.final_refresh_slot_start(at(10, 4)) == at(10, 0)
    assert schedule.final_refresh_slot_start(at(5, 0)) == at(6, 30)
    assert schedule.snapshot_covers_final_refresh_slot(snap, at(6, 55)) is True     # same 06:30 slot retry
    assert schedule.snapshot_covers_final_refresh_slot(snap, at(10, 0)) is False    # 10:00 must re-read
    assert schedule.snapshot_covers_final_refresh_slot(snap, at(13, 1)) is False
    (snap / "manifest.json").write_text(json.dumps({"created_at": "not a time"}))
    assert schedule.snapshot_covers_final_refresh_slot(snap, at(6, 55)) is False


def test_postgame_catches_up_unarchived_days_with_a_prediction(tmp_path):
    """2026-10-29: both same-day postgame runs failed and the day was never reviewed again."""
    dirs = {d: tmp_path / d for d in ("2026-10-29", "2026-10-30", "2026-10-31")}
    for path in dirs.values():
        path.mkdir()
    snapshots = {"2026-10-29": tmp_path / "snap"}  # 10-30 / 10-31: blocked, no prediction
    reviewed, log = [], _Log()

    def postgame(day, _log):
        reviewed.append(day)
        if day == "2026-10-31":
            raise schedule.TemporaryFailure("never reached")
        return "archived"

    with mock.patch.object(schedule, "live_dir", side_effect=lambda d: dirs.get(d, tmp_path / "missing")), \
            mock.patch.object(schedule, "latest_snapshot", side_effect=lambda f: snapshots.get(f.name)), \
            mock.patch.object(schedule, "run_postgame", side_effect=postgame):
        assert schedule.catch_up_postgame("2026-11-02", log) == ["2026-10-29"]
    assert reviewed == ["2026-10-29"]  # days without a snapshot are left to mark-no-prediction


# ── Kelvin 2026-11-11: morning refresh replaces changed SGM slips and tells Kelvin + Heison ──

def _morning_record(cancelled=False):
    was = {"odds": 2.5, "legs": [{"player": "A One", "market": "pts", "line": 20.0},
                                 {"player": "B Two", "market": "reb", "line": 6.0}]}
    return {"day": "2026-10-21", "game_tag": "NYK_MIA", "event_name": "NYK @ MIA", "odds": 2.8,
            "legs": [{"player": "A One", "market": "Player PTS", "line": 20.0},
                     {"player": "C Three", "market": "Player AST", "line": 4.0}],
            "morning_update": {"at": "2026-10-20T21:30:00+00:00", "from": was, "cancelled": cancelled}}


def test_morning_update_message_lists_old_and_new_slip() -> None:
    text = schedule.morning_update_message("2026-10-21", [_morning_record(), {"day": "2026-10-21", "legs": []}])
    assert "1 張穩膽注單有改" in text
    assert "21:00 原本：A One 得分 20+、B Two 籃板 6+ @2.5" in text
    assert "而家：A One 得分 20+、C Three 助攻 4+ @2.8" in text
    cancelled = schedule.morning_update_message("2026-10-21", [_morning_record(cancelled=True)])
    assert "而家：取消（冇合資格組合），作廢不計" in cancelled
    assert schedule.morning_update_message("2026-10-21", [{"day": "2026-10-21", "legs": []}]) is None


def _final_refresh(update_text):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        _complete_analysis(folder, "2026-10-21", "NYK_MIA")
        production = folder / "_prediction_snapshots" / "production"
        production.mkdir(parents=True)
        (production / "manifest.json").write_text('{"snapshot_role":"production"}\n', encoding="utf-8")
        now = datetime(2026, 10, 21, 6, 30, tzinfo=SYDNEY)

        def rerun(_date, _folder, *, refreshable_tags, schedule_tags, log):
            (folder / "nba_game_data_NYK_MIA.json").write_text('{"refreshed":true}\n', encoding="utf-8")

        with mock.patch.object(schedule, "live_dir", return_value=folder), \
                mock.patch.object(schedule, "latest_snapshot",
                                  side_effect=lambda _f, *, role=None: production if role is schedule.FreshnessRole.PRODUCTION else None), \
                mock.patch.object(schedule, "refresh_sportsbet_odds"), \
                mock.patch.object(schedule, "_run_orchestrator_refresh", side_effect=rerun), \
                mock.patch.object(schedule, "create_prediction_snapshot", return_value=folder / "_prediction_snapshots" / "final"), \
                mock.patch.object(schedule, "_morning_update_text", return_value=update_text), \
                mock.patch.object(schedule, "record_prediction_decision_if_configured", return_value={"status": "skipped"}), \
                mock.patch.object(schedule, "_market_ledger"), \
                mock.patch.object(schedule, "_deploy", return_value="ok") as deploy, \
                mock.patch.object(schedule, "notify_once", return_value={"ok": True, "status": "sent"}) as notify:
            status = schedule.run_pregame("2026-10-21", _Log(), freshness_role=schedule.FreshnessRole.FINAL_REFRESH,
                                          at=now, schedule_events=({"NYK_MIA": now + timedelta(hours=2)}, True))
        return status, deploy, notify


def test_final_refresh_with_a_changed_slip_redeploys_and_tells_content() -> None:
    with mock.patch.object(schedule, "SGM_TELEGRAM", True):
        status, deploy, notify = _final_refresh("🔄 NBA 2026-10-21 朝早更新：1 張穩膽注單有改")
    assert status == "complete" and deploy.call_count == 1
    sent = [c for c in notify.call_args_list if c.args[0].startswith("pregame-morning-update:2026-10-21:")]
    assert len(sent) == 1 and sent[0].kwargs == {"audience": "content"}


def test_track_only_sgm_morning_change_redeploys_but_tells_nobody() -> None:
    """Kelvin 2026-11-16: the dashboard still swaps the slip; content hears nothing about SGM."""
    status, deploy, notify = _final_refresh("🔄 NBA 2026-10-21 朝早更新：1 張穩膽注單有改")
    assert status == "complete" and deploy.call_count == 1
    assert not [c for c in notify.call_args_list if c.kwargs.get("audience") == "content"]


def test_final_refresh_without_a_changed_slip_does_not_redeploy() -> None:
    status, deploy, notify = _final_refresh(None)
    assert status == "complete" and deploy.call_count == 0
    assert not [c for c in notify.call_args_list if c.args[0].startswith("pregame-morning-update")]


def test_withdrawn_featured_market_redeploys_and_tells_content_once() -> None:
    """Kelvin 2026-11-17: a 精選 whose Sportsbet O/U was pulled before tip-off is void and announced."""
    record = {"day": "2026-11-17", "game_tag": "GSW_NOP", "state": "pending", "tracking_kind": "featured",
              "legs": [{"player": "Herbert Jones", "market": "ast", "stat": "AST", "ou_line": 1.5,
                        "side": "under", "price": 1.96}]}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "Sportsbet_Odds_GSW_NOP.json").write_text(json.dumps(
            {"two_way_capture": {"group_api": "ok"},
             "player_props_two_way": {"assists": {"Zion Williamson": {"4.5": {"over": "1.9", "under": "1.9"}}}}}))
        import services.nba_tracking as tracking
        with mock.patch.object(tracking, "export_tracking", return_value={"featured_records": [record]}), \
                mock.patch.object(schedule, "_deploy", return_value="ok") as deploy, \
                mock.patch.object(schedule, "notify_once", return_value={"ok": True, "status": "sent"}) as notify:
            schedule._check_featured_availability("2026-11-17", folder, {"GSW_NOP"}, _Log())
            schedule._check_featured_availability("2026-11-17", folder, {"GSW_NOP"}, _Log())
        assert deploy.call_count == 1 and notify.call_count == 1
        assert notify.call_args.kwargs == {"audience": "content"}
        assert "Herbert Jones - Assists｜Under 1.5" in notify.call_args.args[1]
        assert json.loads((folder / "Featured_Availability.json").read_text())["GSW_NOP"]["withdrawn_at"]


def test_featured_check_never_fails_the_refresh() -> None:
    import services.nba_tracking as tracking
    log = _Log()
    with mock.patch.object(tracking, "export_tracking", side_effect=OSError("boom")), \
            mock.patch.object(schedule, "_deploy") as deploy:
        schedule._check_featured_availability("2026-11-17", Path("/nonexistent"), {"GSW_NOP"}, log)
    assert deploy.call_count == 0


def test_evidence_only_folder_is_not_live_for_catch_up(tmp_path, monkeypatch):
    """EXP-20261125-03：歸檔後留低嘅 `_prediction_snapshots` 唔可以令 catch-up 對已歸檔日子重跑 postgame。"""
    import nba_daily_schedule as sched
    folder = tmp_path / "2026-11-20 NBA Analysis"
    (folder / "_prediction_snapshots" / "20261120-210000-1").mkdir(parents=True)
    monkeypatch.setattr(sched, "archived_dirs", lambda day: [])
    assert sched.is_live(folder)                                   # 未歸檔：照舊當 live
    monkeypatch.setattr(sched, "archived_dirs", lambda day: [tmp_path / "archive" / folder.name])
    assert not sched.is_live(folder)                               # 已歸檔＋淨係證據 = 殼
    (folder / "Game_A_B_Full_Analysis.md").write_text("r")
    assert sched.is_live(folder)


def test_incremental_deploy_failure_retried_without_new_settlements(tmp_path):
    folder = tmp_path / 'live'
    folder.mkdir()
    results = folder / 'results.json'
    results.write_text('{}')
    log = _Log()
    with mock.patch.object(schedule, 'STATE_DIR', tmp_path), \
         mock.patch.object(schedule, 'live_dir', return_value=folder), \
         mock.patch.object(schedule, 'is_live', return_value=True), \
         mock.patch.object(schedule, 'latest_snapshot', return_value=folder), \
         mock.patch.object(schedule.no_prediction, 'covers_date', return_value=False), \
         mock.patch.object(schedule, 'results_due', side_effect=[['BOS_LAL'], []]), \
         mock.patch.object(schedule.market_ledger, '_aware', return_value=None), \
         mock.patch.object(schedule.market_ledger, '_iso', return_value='tip'), \
         mock.patch.object(schedule, '_run', return_value=subprocess.CompletedProcess([], 0)), \
         mock.patch.object(schedule.market_ledger, 'results_brief_for', return_value=results), \
         mock.patch.object(schedule.market_ledger, 'ledger_root', return_value=tmp_path), \
         mock.patch.object(schedule.market_ledger, 'settle', return_value={'appended': 1}), \
         mock.patch.object(schedule, '_deploy', side_effect=[schedule.TemporaryFailure('failed'), 'ok']) as deploy:
        import pytest
        with pytest.raises(schedule.TemporaryFailure):
            schedule.run_results_refresh('2026-12-07', log)
        pending = tmp_path / 'dashboard_pending_2026-12-07.json'
        assert pending.exists()
        assert schedule.run_results_refresh('2026-12-07', log) == 'updated'
        assert not pending.exists()
        assert deploy.call_count == 2


def test_deploy_auth_is_not_temporary(tmp_path):
    import pytest
    result = schedule.run_post_success_cloudflare_deploy_result
    from cloudflare_deploy_hook import DeployResult
    with mock.patch.object(schedule, 'run_post_success_cloudflare_deploy_result', return_value=DeployResult(False, 'login failed', 'auth')):
        with pytest.raises(RuntimeError, match='login failed') as exc:
            schedule._deploy('test', tmp_path)
    assert not isinstance(exc.value, schedule.TemporaryFailure)
    assert result


def test_disabled_clears_pending_without_updated(tmp_path):
    folder = tmp_path / 'live'
    folder.mkdir()
    pending = tmp_path / 'dashboard_pending_2026-12-07.json'
    pending.write_text('{}')
    with mock.patch.object(schedule, 'STATE_DIR', tmp_path), \
         mock.patch.object(schedule, 'live_dir', return_value=folder), \
         mock.patch.object(schedule, 'is_live', return_value=True), \
         mock.patch.object(schedule, 'latest_snapshot', return_value=folder), \
         mock.patch.object(schedule.no_prediction, 'covers_date', return_value=False), \
         mock.patch.object(schedule, 'results_due', return_value=[]), \
         mock.patch.object(schedule, '_deploy', return_value='disabled'):
        assert schedule.run_results_refresh('2026-12-07', _Log()) == 'disabled'
    assert not pending.exists()


def test_archived_pending_deploy_retries(tmp_path):
    archive = tmp_path / 'archive'
    archive.mkdir()
    pending = tmp_path / 'dashboard_pending_2026-12-07.json'
    pending.write_text('{}')
    with mock.patch.object(schedule, 'STATE_DIR', tmp_path), \
         mock.patch.object(schedule, 'live_dir', return_value=tmp_path / 'missing'), \
         mock.patch.object(schedule, 'archived_dirs', return_value=[archive]), \
         mock.patch.object(schedule, '_record_settlement_evidence'), \
         mock.patch.object(schedule, '_record_no_prediction_ledger'), \
         mock.patch.object(schedule, '_settle_market_ledger'), \
         mock.patch.object(schedule, '_deploy', return_value='ok') as deploy:
        assert schedule.run_postgame('2026-12-07', _Log()) == 'already_archived'
    deploy.assert_called_once()
    assert not pending.exists()


def test_catchup_retries_archived_pending_and_expires(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    recent = tmp_path / 'dashboard_pending_2026-12-05.json'
    expired = tmp_path / 'dashboard_pending_2026-11-29.json'
    recent.write_text('{}')
    expired.write_text('{}')
    monkeypatch.setattr(schedule, 'archived_dirs', lambda day: [tmp_path])
    monkeypatch.setattr(schedule, 'is_live', lambda folder: False)
    monkeypatch.setattr(schedule, '_deploy', lambda *args: 'ok')
    messages = []
    monkeypatch.setattr(schedule, 'notify_once', lambda *args, **kwargs: (messages.append(args) or {'ok': True}))
    schedule.catch_up_postgame('2026-12-07', _Log())
    assert not recent.exists() and not expired.exists() and len(messages) == 1


def test_espn_partial_query_is_not_reachable(monkeypatch):
    import nba_schedule
    from unittest.mock import MagicMock
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"events": []}'
    monkeypatch.setattr(nba_schedule.request, 'urlopen', mock.Mock(side_effect=[response, OSError('offline')]))
    events, reachable = nba_schedule.load_espn_events('2026-12-07')
    assert events == {} and reachable is False


def test_catchup_runtime_error_keeps_pending_and_continues(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    pending = tmp_path / 'dashboard_pending_2026-12-05.json'
    pending.write_text('{}')
    monkeypatch.setattr(schedule, 'archived_dirs', lambda day: [tmp_path])
    monkeypatch.setattr(schedule, '_deploy', mock.Mock(side_effect=RuntimeError('auth')))
    monkeypatch.setattr(schedule, 'live_dir', lambda day: tmp_path / day)
    monkeypatch.setattr(schedule, 'is_live', lambda folder: folder.name in {'2026-12-05', '2026-12-06'})
    monkeypatch.setattr(schedule, 'latest_snapshot', lambda folder: object())
    run = mock.Mock(side_effect=[RuntimeError('auth'), 'archived'])
    monkeypatch.setattr(schedule, 'run_postgame', run)
    assert schedule.catch_up_postgame('2026-12-07', _Log()) == ['2026-12-06']
    assert pending.exists() and run.call_count == 2


@pytest.mark.parametrize('payloads', [
    [b'{"error":"offline"}', b'{}'],
    [b'{"events":[]}', b'{"error":"offline", "events":[]}'],
])
def test_espn_error_json_is_unknown(monkeypatch, payloads):
    import nba_schedule
    responses = []
    for payload in payloads:
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = payload
        responses.append(response)
    monkeypatch.setattr(nba_schedule.request, 'urlopen', mock.Mock(side_effect=responses))
    assert nba_schedule.load_espn_events('2026-12-07') == ({}, False)


@pytest.mark.parametrize('day,start', [('2026-12-08', '2026-12-07T23:30:00+00:00'), ('2026-07-08', '2026-07-07T23:30:00+00:00')])
def test_tip_seal_requires_official_start_and_matching_sidecar(tmp_path, day, start):
    _complete_analysis(tmp_path, day)
    tag = 'BOS_LAL'
    official = datetime.fromisoformat(start)
    espn = {'meta': {'date': start, 'away': {'abbr': 'BOS'}, 'home': {'abbr': 'LAL'}}}
    odds = {'target_analysis_date': day, 'away_team': 'BOS', 'home_team': 'LAL',
            'sportsbet_event_id': 123, 'event_start_time': (official + timedelta(minutes=10)).isoformat()}
    (tmp_path / f'nba_game_data_{tag}.json').write_text(json.dumps(espn))
    odds_path = tmp_path / f'Sportsbet_Odds_{tag}.json'
    odds_path.write_text(json.dumps(odds))
    side = {'game_date': start, 'away': 'BOS', 'home': 'LAL', 'sportsbet_event_id': '123'}
    (tmp_path / f'Game_{tag}_Full_Analysis.md.market_legs.json').write_text(json.dumps(side))
    snap = schedule.create_prediction_snapshot(tmp_path, day, [tag], event_starts={tag: official})
    seal = json.loads((snap / 'Tip_Off_Times.sealed.json').read_text())
    assert seal['games'][tag]['event_id'] == tag
    assert seal['no_trusted_start'] == []
    assert len(seal['sources'][tag]) == 2
    odds['event_start_time'] = (official + timedelta(minutes=16)).isoformat()
    odds_path.write_text(json.dumps(odds))
    snap = schedule.create_prediction_snapshot(tmp_path, day, [tag], event_starts={tag: official})
    assert json.loads((snap / 'Tip_Off_Times.sealed.json').read_text())['no_trusted_start'] == [tag]
    del odds['event_start_time']
    odds_path.write_text(json.dumps(odds))
    snap = schedule.create_prediction_snapshot(tmp_path, day, [tag], event_starts={tag: official})
    assert json.loads((snap / 'Tip_Off_Times.sealed.json').read_text())['no_trusted_start'] == [tag]


def test_deep_tip_source_does_not_block_snapshot(tmp_path):
    _complete_analysis(tmp_path, '2026-10-21')
    (tmp_path / 'nba_game_data_BOS_LAL.json').write_text('[' * 3000 + '0' + ']' * 3000)
    (tmp_path / 'Sportsbet_Odds_BOS_LAL.json').write_text('{}')
    snap = schedule.create_prediction_snapshot(tmp_path, '2026-10-21', ['BOS_LAL'])
    seal = json.loads((snap / 'Tip_Off_Times.sealed.json').read_text())
    assert seal['status'] == 'unavailable'
    assert seal['no_trusted_start'] == ['BOS_LAL']


@pytest.mark.parametrize('content', [None, '{bad'])
def test_tip_source_unavailable_does_not_block_snapshot(tmp_path, content):
    _complete_analysis(tmp_path, '2026-10-21')
    if content is not None:
        (tmp_path / 'NBA_Tip_Offs.json').write_text(content)
    snap = schedule.create_prediction_snapshot(tmp_path, '2026-10-21', ['BOS_LAL'])
    seal = json.loads((snap / 'Tip_Off_Times.sealed.json').read_text())
    assert seal['status'] == 'unavailable'
    assert any(f['name'] == 'Tip_Off_Times.sealed.json' for f in json.loads((snap / 'manifest.json').read_text())['files'])


def test_tip_seal_uses_current_schedule_and_earliest_source(tmp_path):
    day, tag = '2026-12-08', 'BOS_LAL'
    _complete_analysis(tmp_path, day)
    cached = datetime.fromisoformat('2026-12-08T05:00:00+00:00')
    (tmp_path / f'nba_game_data_{tag}.json').write_text(json.dumps({'meta': {'game_id': 'espn-1', 'date': cached.isoformat(), 'away': {'abbr': 'BOS'}, 'home': {'abbr': 'LAL'}}}))
    (tmp_path / f'Sportsbet_Odds_{tag}.json').write_text(json.dumps({'target_analysis_date': day, 'away_team': 'BOS', 'home_team': 'LAL', 'sportsbet_event_id': 123, 'event_start_time': cached.isoformat()}))
    (tmp_path / f'Game_{tag}_Full_Analysis.md.market_legs.json').write_text(json.dumps({'game_date': cached.isoformat(), 'away': 'BOS', 'home': 'LAL', 'sportsbet_event_id': '123'}))
    copied = {}
    schedule._seal_tip_offs(tmp_path, tmp_path, day, [tag], {tag: cached - timedelta(hours=1)}, cached - timedelta(minutes=45), copied)
    seal = json.loads((tmp_path / 'Tip_Off_Times.sealed.json').read_text())
    assert seal['no_trusted_start'] == [tag] and not seal['games']
    assert seal['candidates'][tag]['times'] == {'schedule': (cached - timedelta(hours=1)).isoformat(), 'espn': cached.isoformat(), 'sportsbet': cached.isoformat()}
    assert seal['candidates'][tag]['sportsbet_event_id'] == '123'
    live = cached - timedelta(minutes=10)
    schedule._seal_tip_offs(tmp_path, tmp_path, day, [tag], {tag: live}, cached - timedelta(minutes=45), copied)
    game = json.loads((tmp_path / 'Tip_Off_Times.sealed.json').read_text())['games'][tag]
    assert game['start_utc'] == live.isoformat() and game['espn_event_id'] == 'espn-1'


def test_archive_retry_runs_tracker_after_shadow_settlement(tmp_path, monkeypatch):
    archive = tmp_path / 'archive'
    archive.mkdir()
    calls = []
    monkeypatch.setattr(schedule, 'live_dir', lambda day: tmp_path / 'missing')
    monkeypatch.setattr(schedule, 'archived_dirs', lambda day: [archive])
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(schedule.no_prediction, 'scope', lambda path: None)
    monkeypatch.setattr(schedule.no_prediction, 'covers_date', lambda path: False)
    monkeypatch.setattr(schedule, '_record_settlement_evidence', lambda *a: None)
    monkeypatch.setattr(schedule, '_record_no_prediction_ledger', lambda *a: None)
    monkeypatch.setattr(schedule, '_settle_market_ledger', lambda *a: None)
    monkeypatch.setattr(schedule, '_settle_featured_shadow', lambda *a: calls.append('settle'))
    monkeypatch.setattr(schedule, '_forward_tracker', lambda *a: calls.append('tracker'))
    assert schedule.run_postgame('2026-12-15', _Log()) == 'already_archived'
    assert calls == ['settle', 'tracker']


def test_archived_outputs_require_verified_settlement_and_bounded_retries(tmp_path, monkeypatch):
    day = "2026-12-19"
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.delenv("WC_DISABLE_POST_REVIEW", raising=False)
    monkeypatch.setattr(schedule, "STATE_DIR", tmp_path / "state")
    log = _Log()
    log.payload = {"steps": [{"step": "settlement_evidence", "status": "duplicate"}]}
    with mock.patch.object(schedule.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
        schedule._retry_archived_reports(day, log)
        assert not run.called
        log.payload["steps"].append({"step": "market_ledger", "action": "settle", "status": "ok",
                                     "detail": {"verdict_status": "pending_review"}})
        for _ in range(3):
            schedule._retry_archived_reports(day, log)
        assert run.call_count == 2
        assert "--recover-nba" in run.call_args.args[0] and "--telegram" not in run.call_args.args[0]
        assert log.steps[-1][1] == "failed" and log.steps[-1][2]["reason"] == "retry_limit"
        assert not (schedule.STATE_DIR / f"dashboard_pending_{day}.json").exists()


def test_archived_output_recovery_verifies_files_and_uses_existing_deploy(tmp_path, monkeypatch):
    import wongchoi_roi as board
    day = "2026-12-19"
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.delenv("WC_DISABLE_POST_REVIEW", raising=False)
    monkeypatch.delenv("WC_DISABLE_POST_SUCCESS_DEPLOY", raising=False)
    monkeypatch.setattr(schedule, "STATE_DIR", tmp_path / "state")
    log = _Log()
    log.payload = {"steps": [{"step": "settlement_evidence", "status": "created"},
                             {"step": "market_ledger", "action": "settle", "status": "ok",
                              "detail": {"verdict_status": "pending_review"}}]}

    def recover(*args, **kwargs):
        out = tmp_path / "reviews" / "nba"
        out.mkdir(parents=True)
        for ext in ("json", "md"):
            (out / f"{day}.{ext}").write_text("done")
        for k in ("nba", "nba_featured"):
            board.record_days(k, {day: board.make_row(1, 1, pnl=0.5)}, day=day)
        return mock.Mock(returncode=0)

    with mock.patch.object(schedule.subprocess, "run", side_effect=recover) as run:
        schedule._retry_archived_reports(day, log)
        schedule._retry_archived_reports(day, log)
        assert run.call_count == 1
    assert (schedule.STATE_DIR / f"dashboard_pending_{day}.json").is_file()
    assert log.steps[-1][:2] == ("report_recovery", "ok")


def test_main_postgame_rejects_incomplete_board_without_replacement():
    card = {"status": "valid", "covered_dates": [], "records": [], "featured_records": []}
    with mock.patch("services.nba_tracking.export_tracking", return_value=card), \
            mock.patch.object(schedule.nba_combo_roi, "write_reports"), \
            mock.patch("wongchoi_roi.record_days") as record:
        assert not schedule._record_roi_board("2026-12-19", _Log())
        record.assert_not_called()


@pytest.mark.parametrize("archived", [False, True])
def test_health_warns_about_incomplete_sportsbet_groups_without_retry(tmp_path, monkeypatch, archived):
    folder = tmp_path / ("archive" if archived else "live")
    folder.mkdir()
    for tag, status in {"BOS_LAL": "failed", "GSW_NOP": "partial", "DEN_LAC": "no_tabs",
                        "POR_BKN": "ok", "MEM_ORL": "skipped_live"}.items():
        (folder / f"Sportsbet_Odds_{tag}.json").write_text(json.dumps({"two_way_capture": {"group_api": status}}))
    monkeypatch.setattr(schedule, "load_espn_schedule", lambda day: ({"BOS_LAL"}, True))
    monkeypatch.setattr(schedule, "live_dir", lambda day: tmp_path / "live")
    monkeypatch.setattr(schedule, "archived_dirs", lambda day: [folder] if archived else [])
    monkeypatch.setattr(schedule, "latest_snapshot", lambda path: folder)
    monkeypatch.setattr(schedule, "snapshot_is_partial", lambda path: False)
    monkeypatch.setattr(schedule.market_ledger, "missing_results_evidence", lambda *args: ["existing"])
    payload, code = schedule.health_payload("2026-12-22")
    assert code == 0 and payload["status"] == ("archived" if archived else "ok")
    assert payload["warnings"] == ["existing", "sportsbet_group_api:BOS_LAL:failed",
                                   "sportsbet_group_api:DEN_LAC:no_tabs", "sportsbet_group_api:GSW_NOP:partial"]


@pytest.mark.parametrize("strict, confirmed", [(({}, True), True), (({}, False), False)])
def test_production_empty_records_strict_confirmation(strict, confirmed):
    log = _Log()
    with mock.patch.object(schedule, 'load_espn_events', return_value=strict) as fetch:
        assert schedule.run_pregame('2026-12-25', log, schedule_events=({}, True)) == 'dormant'
    fetch.assert_called_once_with('2026-12-25', confirm_empty=True)
    assert log.steps[-1][2]['empty_confirmed'] is confirmed
@pytest.mark.parametrize('bad', [
    {'date': '2026-12-06T23:30:00Z', 'competitions': []},
    {'date': '2026-12-06T23:30:00Z', 'competitions': [{'competitors': [
        {'homeAway': 'away', 'team': {'abbreviation': 'BOS'}},
        {'homeAway': 'home', 'team': {}}]}]},
    {'competitions': []},
])
def test_espn_bad_event_is_not_a_successful_schedule(monkeypatch, bad):
    import nba_schedule
    import io
    import json
    good = {'date': '2026-12-06T23:30:00Z', 'competitions': [{'competitors': [
        {'homeAway': 'away', 'team': {'abbreviation': 'BOS'}},
        {'homeAway': 'home', 'team': {'abbreviation': 'LAL'}}]}]}
    for events in ([bad], [good, bad]):
        monkeypatch.setattr(nba_schedule.request, 'urlopen', lambda *a, **kw: io.BytesIO(json.dumps({'events': events}).encode()))
        assert nba_schedule.load_espn_events('2026-12-07')[1] is False


def test_espn_non_string_abbreviation_is_incomplete(monkeypatch):
    import nba_schedule
    import io
    event = {'date': '2026-12-06T23:30:00Z', 'competitions': [{'competitors': [
        {'homeAway': 'away', 'team': {'abbreviation': 'BOS'}},
        {'homeAway': 'home', 'team': {'abbreviation': {'bad': 1}}}]}]}
    monkeypatch.setattr(nba_schedule.request, 'urlopen', lambda *a, **kw: io.BytesIO(json.dumps({'events': [event]}).encode()))
    assert nba_schedule.load_espn_events('2026-12-07')[1] is False


def test_paper_sgm_logs_window_missed(monkeypatch, tmp_path):
    import subprocess
    job = schedule._PaperSgmJob('2026-12-25', tmp_path, tmp_path)
    job.ARMS = (("irrelevant", 'arm'),)
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, 'python', stderr='RecordWindowMissed: record_window_missed:.lock\n')
    monkeypatch.setattr(schedule.subprocess, 'run', fail)
    job.run()
    assert job.done == [('arm', 'failed', {'reason': 'record_window_missed'})]


@pytest.mark.parametrize("problem,category", [
    (OSError("network is unreachable"), "network"), (429, "rate_limit"), (403, "HTTP 403"),
    (503, "HTTP 503"), (b'not json', "format"), (b'{"errors":["bad"]}', "source"),
    (b'{}', "format"), (b'{"events":[{}]}', "date"),
    (b'{"events":[{"date":"2026-12-06T13:00:00Z"}]}', "team"),
])
def test_scoreboard_failure_reason_and_query_day(monkeypatch, capsys, problem, category):
    import io
    from urllib.error import HTTPError
    import nba_schedule
    if isinstance(problem, int):
        problem = HTTPError("https://example.test", problem, "refused", {}, None)
    results = [io.BytesIO(b'{"events":[]}'), io.BytesIO(problem) if isinstance(problem, bytes) else problem]
    monkeypatch.setattr(nba_schedule.request, "urlopen", mock.Mock(side_effect=results))
    assert nba_schedule.load_espn_events("2026-12-07") == ({}, False)
    err = capsys.readouterr().err
    assert category in err and "2026-12-07" in err and "2026-12-06" not in err


def test_scoreboard_recovery_keeps_exact_sydney_midnight_and_strict_empty(monkeypatch, capsys):
    import io
    import nba_schedule
    def event(starts):
        return {"date": starts, "competitions": [{"competitors": [
            {"homeAway": "home", "team": {"abbreviation": "LAL"}},
            {"homeAway": "away", "team": {"abbreviation": "GS"}}]}]}
    rows = [event("2026-12-06T12:59:59Z"), event("2026-12-06T13:00:00Z"), event("2026-12-07T13:00:00Z")]
    def respond(*args, **kwargs):
        return io.BytesIO(json.dumps({"events": rows}).encode())
    monkeypatch.setattr(nba_schedule.request, "urlopen", respond)
    expected = datetime.fromisoformat("2026-12-07T00:00:00+11:00")
    assert nba_schedule.load_espn_events("2026-12-07") == ({"GSW_LAL": expected}, True)
    assert not capsys.readouterr().err
    assert nba_schedule.load_espn_events("2026-12-07", confirm_empty=True)[1] is False
    assert "has games" in capsys.readouterr().err
    rows.clear()
    assert nba_schedule.load_espn_events("2026-12-07", confirm_empty=True) == ({}, True)
    assert not capsys.readouterr().err
