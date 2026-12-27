from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[5]
AUTO_SCRIPT_DIR = (
    ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi_auto" / "scripts"
)
ENGINE_DIR = AUTO_SCRIPT_DIR / "hkjc_racing_engine"
MAIN_SCRIPT_DIR = ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi" / "scripts"
REFLECTOR_DIR = ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_reflector" / "scripts"
SHARED_SCRIPT_DIR = ROOT / ".agents" / "scripts"
for path in (AUTO_SCRIPT_DIR, ENGINE_DIR, MAIN_SCRIPT_DIR, REFLECTOR_DIR, SHARED_SCRIPT_DIR):
    sys.path.insert(0, str(path))

import create_hkjc_logic_skeleton as skeleton
import hkjc_auto_orchestrator as auto
import hkjc_orchestrator as main
from hkjc_racing_engine import engine_core
from hkjc_racing_engine import scoring as auto_scoring
from hkjc_racing_engine import live_priors
import rescore_backtest
import review_auto_weighting
import inject_hkjc_fact_anchors as inject_facts
import run_prerace_pipeline
from hkjc_racing_engine.engine_core import RacingEngine
from hkjc_racing_engine.renderer import _shadow_flag_candidates, render_race_csv


def _minimal_logic() -> dict:
    return {
        "race_analysis": {
            "race_date": "2023-12-26",
            "race_number": 1,
            "race_class": "第四班",
            "venue": "跑馬地",
            "distance": "1200",
        },
        "horses": {
            "1": {
                "horse_name": "測試甲",
                "jockey": "潘頓",
                "trainer": "蔡約翰",
                "weight": "126",
                "barrier": "2",
                "last_6_finishes": "1-2-3",
                "season_stats": "季內 (1-1-1-3)",
                "trackwork": {},
                "_data": {},
            }
        },
    }


class PipelineIntegrityTests(unittest.TestCase):
    def test_stats_rebuild_skips_unmaterialized_cloud_sources(self) -> None:
        with (
            mock.patch.object(run_prerace_pipeline, "is_materialized_file", return_value=False),
            mock.patch.object(run_prerace_pipeline, "run_script") as rebuild,
        ):
            result = run_prerace_pipeline.step2c_rebuild_stats()
        self.assertEqual(result["status"], "SKIPPED_UNMATERIALIZED")
        rebuild.assert_not_called()

    def test_draw_stats_reject_same_venue_distance_from_wrong_meeting_date(self) -> None:
        fixture = {
            "meta": {"meeting": "沙田 31/05/2026"},
            "races": [{"race": 1, "distance": 1200, "surface": "草地", "draws": []}],
        }
        with mock.patch.object(skeleton, "_load_draw_stats_json", return_value=fixture):
            self.assertIsNone(
                skeleton._resolve_draw_stats_race(
                    1, "沙田", 1200, expected_date="2026-09-06"
                )
            )
            self.assertIsNotNone(
                skeleton._resolve_draw_stats_race(
                    1, "沙田", 1200, expected_date="2026-05-31"
                )
            )

    def test_facts_layer_rejects_draw_stats_from_another_meeting(self) -> None:
        """2026-09-06 印咗 2026-05-31 沙田 "B" 賽道嘅檔位表。

        Logic 層一直有賽日守衛（見上面 skeleton 個 test），Facts 層冇 ——
        所以評分冇事，但每份報告都講錯數。呢個 test 釘住 Facts 層都有守衛。
        """
        fixture = {
            "meta": {"meeting": "沙田 31/05/2026", "scraped_at": "2026-05-31 12:45:21"},
            "races": [
                {
                    "race": 1,
                    "distance": 1200,
                    "surface": "草地",
                    "course": "B",
                    "avg_place_pct": 22.9,
                    "draws": [
                        {"draw": 1, "starts": 30, "place_pct": 57.0, "win_pct": 17.0,
                         "quinella_pct": 50.0, "verdict": "✅有利"},
                    ],
                }
            ],
        }
        with mock.patch.object(inject_facts, "load_draw_stats", return_value=fixture):
            inject_facts.set_expected_draw_meeting("2026-09-06", "A")
            try:
                self.assertEqual(
                    inject_facts._resolve_draw_stats_race(1, "沙田", 1200), {}
                )
                self.assertIn("2026-09-06", inject_facts.draw_stats_reject_reason())
                self.assertEqual(
                    inject_facts.get_draw_summary_block(
                        1, expected_venue="沙田", expected_distance=1200
                    ),
                    "",
                )
                self.assertEqual(
                    inject_facts.get_draw_detail(
                        1, 1, expected_venue="沙田", expected_distance=1200
                    ),
                    {},
                )
                # 同一個賽日、但賽道唔同：檔位頁一個賽日只有一條賽道，所以
                # 對唔上就係攞錯表。
                inject_facts.set_expected_draw_meeting("2026-05-31", "A")
                self.assertEqual(
                    inject_facts._resolve_draw_stats_race(1, "沙田", 1200), {}
                )
                self.assertIn("course", inject_facts.draw_stats_reject_reason())
                # 本賽日自己嗰份表照用。
                inject_facts.set_expected_draw_meeting("2026-05-31", "B")
                self.assertTrue(
                    inject_facts._resolve_draw_stats_race(1, "沙田", 1200)
                )
                self.assertIn(
                    "31/05/2026",
                    inject_facts.get_draw_summary_block(
                        1, expected_venue="沙田", expected_distance=1200
                    ),
                )
            finally:
                inject_facts.set_expected_draw_meeting("", "")

    def test_main_orchestrator_refreshes_draw_stats(self) -> None:
        """`--skip-draw` 硬寫死令檔位統計由 2026-05-31 凍到 2026-09-06。"""
        calls: list[list[str]] = []
        with mock.patch.object(main, "_run", side_effect=lambda cmd, label: calls.append(cmd)):
            main._generate_facts(Path("/tmp/2026-09-06_ShaTin"), skip_facts=False, workers=2)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("--skip-draw", calls[0])
        # 標準時間入段速分，刷新 = 改分，所以呢個要繼續 skip。
        self.assertIn("--skip-std-times", calls[0])

    def test_pipeline_summary_records_freshness_verdicts(self) -> None:
        """判決以前只 print 去 stdout，排程只留 control-plane JSON = 冇人見到。"""
        with tempfile.TemporaryDirectory() as tmp:
            meeting = Path(tmp) / "2026-09-06_ShaTin"
            meeting.mkdir()
            stale = {"status": "STALE", "meeting": "沙田 31/05/2026",
                     "scraped_at": "2026-05-31 12:45:21", "expected": "沙田 06/09/2026"}
            summary = run_prerace_pipeline.generate_summary(
                meeting, {"status": "SKIPPED"}, {"status": "OK"}, [], None,
                draw_freshness=stale,
            )
            on_disk = json.loads(
                (meeting / "pipeline_summary.json").read_text(encoding="utf-8")
            )
        self.assertEqual(summary["freshness"]["draw_stats"], stale)
        self.assertEqual(on_disk["freshness"]["draw_stats"]["status"], "STALE")
        self.assertIn("standard_times", on_disk["freshness"])

    def test_meeting_keeps_its_own_draw_table(self) -> None:
        """一份全域檔服侍唔到兩個賽日：下一個賽日一抽，舊場次就冇檔位判讀。"""
        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp) / "hkjc_draw_stats.json"
            shared.write_text(
                json.dumps({"meta": {"meeting": "沙田 06/09/2026"}, "races": [{"race": 1}]},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            meeting = Path(tmp) / "2026-09-06_ShaTin"
            meeting.mkdir()
            with mock.patch.object(run_prerace_pipeline, "DRAW_STATS_JSON", shared):
                # 對唔上本賽日就唔留副本，免得下次重跑攞到錯嘅表當成本場。
                self.assertIsNone(
                    run_prerace_pipeline.snapshot_draw_stats(meeting, {"status": "STALE"})
                )
                self.assertIsNone(run_prerace_pipeline.resolve_meeting_draw_stats(meeting))

                snapshot = run_prerace_pipeline.snapshot_draw_stats(
                    meeting, {"status": "FRESH"}
                )
            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot.name, "Draw_Stats.json")
            self.assertEqual(
                run_prerace_pipeline.resolve_meeting_draw_stats(meeting), snapshot
            )
            # 全域檔之後被下一個賽日覆蓋，本場副本照樣讀得返。
            shared.write_text(
                json.dumps({"meta": {"meeting": "跑馬地 09/09/2026"}, "races": []},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            inject_facts.set_draw_stats_path(snapshot)
            try:
                self.assertEqual(
                    inject_facts.load_draw_stats()["meta"]["meeting"], "沙田 06/09/2026"
                )
            finally:
                inject_facts.set_draw_stats_path(None)

    def test_empty_draw_scrape_is_not_a_failure(self) -> None:
        """休季 0 場唔算 FAILED，而且唔准覆蓋舊檔。"""
        with mock.patch.object(
            run_prerace_pipeline, "run_script",
            return_value={"script": "scrape_draw_stats.py", "status": "FAILED",
                          "returncode": 3, "error": "boom"},
        ):
            result = run_prerace_pipeline.step2_scrape_draw_stats()
        self.assertEqual(result["status"], "NO_DATA_KEPT_PREVIOUS")
        self.assertIsNone(result["error"])

    def test_draw_refresh_writes_meeting_copy_not_repo_json(self) -> None:
        """2026-10-07 個 commit 靜靜將 `--skip-draw` 加返，檔位表又凍喺 31/05/2026。

        而家抽落本場 meeting folder：對得上本賽日先寫 Draw_Stats.json；頁面已經轉去
        下一個賽日（賽後重跑）就保留本場之前嗰份；repo 入面嗰份全域檔唔再郁。
        """
        def fake_scrape(meeting_text):
            def _run(script, args=None, label=""):
                out = Path(args[args.index("--output") + 1])
                out.write_text(json.dumps(
                    {"meta": {"meeting": meeting_text, "scraped_at": "2026-10-14 09:00:00"},
                     "races": [{"race": 1}]}, ensure_ascii=False), encoding="utf-8")
                return {"script": script, "status": "OK", "returncode": 0, "error": None}
            return _run

        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp) / "hkjc_draw_stats.json"
            shared.write_text('{"meta": {"meeting": "沙田 31/05/2026"}, "races": []}', encoding="utf-8")
            meeting = Path(tmp) / "2026-10-14_HappyValley"
            meeting.mkdir()
            with mock.patch.object(run_prerace_pipeline, "DRAW_STATS_JSON", shared):
                with mock.patch.object(run_prerace_pipeline, "run_script",
                                       side_effect=fake_scrape("跑馬地 14/10/2026")):
                    _step, fresh = run_prerace_pipeline.refresh_meeting_draw_stats(meeting)
                self.assertEqual(fresh["status"], "FRESH")
                copy = meeting / "Draw_Stats.json"
                self.assertIn("14/10/2026", copy.read_text(encoding="utf-8"))
                self.assertFalse((meeting / "Draw_Stats.fetched.json").exists())
                self.assertIn("31/05/2026", shared.read_text(encoding="utf-8"))

                # 賽後重跑：頁面已經係下一個賽日 → 唔覆蓋，照用本場嗰份
                with mock.patch.object(run_prerace_pipeline, "run_script",
                                       side_effect=fake_scrape("沙田 18/10/2026")):
                    _step, kept = run_prerace_pipeline.refresh_meeting_draw_stats(meeting)
                self.assertEqual(kept["status"], "FRESH")
                self.assertEqual(kept.get("source"), "meeting_copy_kept")
                self.assertIn("14/10/2026", copy.read_text(encoding="utf-8"))

                # 抽唔到（網絡斷）都唔准攔 pipeline
                other = Path(tmp) / "2026-10-18_ShaTin"
                other.mkdir()
                with mock.patch.object(run_prerace_pipeline, "run_script",
                                       return_value={"status": "FAILED", "returncode": 1}):
                    _step, missing = run_prerace_pipeline.refresh_meeting_draw_stats(other)
                self.assertEqual(missing["status"], "NOT_FETCHED")
                self.assertFalse((other / "Draw_Stats.json").exists())

    def test_draw_page_course_keeps_plus_rail(self) -> None:
        """舊 regex 令 "C+3" 賽道 course 變 None，賽道守衛靜靜失效。"""
        import scrape_draw_stats

        self.assertEqual(
            scrape_draw_stats.parse_race_header('第 1 場  1200米  草地  "C+3" 賽道')["course"],
            "C+3",
        )
        self.assertEqual(
            scrape_draw_stats.parse_race_header('第 2 場  1650米  草地  "A" 賽道')["course"],
            "A",
        )
        self.assertNotIn(
            "course", scrape_draw_stats.parse_race_header("第 3 場  1650米  全天候")
        )

    def test_full_meeting_cli_smoke_from_prepared_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            meeting = Path(tmp) / "2026-09-06_ShaTin"
            meeting.mkdir()
            facts = (
                "場地: 沙田 | 跑道: 草地 | 賽道: A | 距離: 1200m | 班次: 第四班\n"
                "### 馬號 1 — 測試甲 | 騎師: 潘頓 | 練馬師: 蔡約翰 | 負磅: 126 | 檔位: 2\n"
                "**近六場:** 1-2-3-4-5-6\n**休後復出:** 14\n**統計:** 季內 (1-1-1-3)\n"
                "生涯：6: 1-1-1\nL400: 22.9 → 穩定\n引擎: 漸進加速\n跑法: 前置\n"
                "### 馬號 2 — 測試乙 | 騎師: 田泰安 | 練馬師: 羅富全 | 負磅: 122 | 檔位: 6\n"
                "**近六場:** 3-4-5-6-7-8\n**休後復出:** 21\n**統計:** 季內 (0-1-1-4)\n"
                "生涯：6: 0-1-1\nL400: 23.4 → 穩定\n引擎: 均速\n跑法: 中置\n"
            )
            (meeting / "09-06 Race 1 Facts.md").write_text(facts, encoding="utf-8")
            racecard = (
                "班次: 第四班\n"
                "馬號: 1\n馬名: 測試甲\n負磅: 126\n騎師: 潘頓\n檔位: 2\n"
                "練馬師: 蔡約翰\n評分: 65\n評分+/-: 1\n"
                "馬號: 2\n馬名: 測試乙\n負磅: 122\n騎師: 田泰安\n檔位: 6\n"
                "練馬師: 羅富全\n評分: 61\n評分+/-: 0\n"
            )
            (meeting / "09-06 Race 1 排位表.md").write_text(racecard, encoding="utf-8")
            env = os.environ.copy()
            env["WC_DISABLE_HKJC_PROFILE_ENRICH"] = "1"
            env["PYTHONPYCACHEPREFIX"] = str(Path(tmp) / "pycache")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(MAIN_SCRIPT_DIR / "hkjc_orchestrator.py"),
                    str(meeting),
                    "--skip-extract",
                    "--skip-facts",
                    "--skip-cloudflare-deploy",
                    "--validate-engine",
                ],
                cwd=ROOT,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=120,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout)
            health = json.loads((meeting / "Data_Health.json").read_text(encoding="utf-8"))
            self.assertTrue(health["deploy_allowed"])
            self.assertEqual(health["summary"]["horses"], 2)
            self.assertTrue((meeting / "Race_1_Auto_Analysis.md").exists())
            self.assertTrue((meeting / "HKJC_Auto_Scoring.csv").exists())

    def test_historical_engine_neutralizes_latest_trainer_priors(self) -> None:
        logic = _minimal_logic()
        logic["race_analysis"]["race_date"] = "2026-07-15"
        latest = live_priors.TrainerSignalPriors.__new__(live_priors.TrainerSignalPriors)
        latest.temporal_mode = "latest_season_snapshot"
        latest.as_of_date = None
        latest.combo = {("潘頓", "蔡約翰"): {"starts": 999, "win_rate": 99, "place_rate": 99}}
        latest.jockey_distance = {}
        latest.trainer_distance = {}
        latest.jockey_change = {}
        with mock.patch.object(engine_core, "_TRAINER_SIGNAL_PRIORS", latest):
            priors = RacingEngine(
                logic["horses"]["1"], logic["race_analysis"]
            )._trainer_signal_priors()
        self.assertEqual(priors.temporal_mode, "historical_guard_neutral")
        self.assertEqual(priors.combo, {})

    def test_full_race_builder_strips_retired_llm_scaffold(self) -> None:
        legacy = {
            "horse_name": "測試甲",
            "_data": {"raw_l400": "23.1"},
            "matrix": {"stability": {"score": "[FILL]"}},
            "fine_tune": {"trigger": "[FILL]"},
            "core_logic": "[FILL]",
        }
        with mock.patch.object(
            skeleton,
            "build_horse_skeleton_from_facts",
            return_value=(legacy, {"name": "測試甲"}, {}),
        ):
            logic, _summaries = skeleton.build_full_logic_from_facts(
                "", "Facts.md", 1, [1]
            )
        self.assertEqual(logic["logic_profile"], "AUTO_MINIMAL_V1")
        self.assertEqual(logic["horses"]["1"]["_data"]["raw_l400"], "23.1")
        self.assertNotIn("[FILL", json.dumps(logic, ensure_ascii=False))

    def test_full_race_builder_parses_race_header_once(self) -> None:
        facts = (
            "場地: 跑馬地 | 距離: 1200m | 班次: C4\n"
            "### 馬號 1 — 測試甲 | 騎師: 潘頓 | 練馬師: 蔡約翰"
            " | 負磅: 126 | 檔位: 2\n"
        )
        with (
            mock.patch.object(
                skeleton,
                "build_horse_skeleton_from_facts",
                return_value=({"horse_name": "測試甲", "_data": {}}, {}, {}),
            ) as build_horse,
            mock.patch.object(
                skeleton,
                "extract_race_header",
                wraps=skeleton.extract_race_header,
            ) as parse_header,
        ):
            skeleton.build_full_logic_from_facts(facts, "Facts.md", 1, [1])
        self.assertEqual(parse_header.call_count, 1)
        self.assertEqual(
            build_horse.call_args.kwargs["race_header"]["venue"],
            "跑馬地",
        )

    def test_trackwork_json_is_parsed_once_per_file_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            facts = folder / "07-15 Race 1 Facts.md"
            facts.write_text("facts", encoding="utf-8")
            trackwork = folder / "07-15 Race 1 晨操.json"
            trackwork.write_text(
                json.dumps(
                    {
                        "horses": {
                            "1": {"horse_name": "馬一", "entries": []},
                            "2": {"horse_name": "馬二", "entries": []},
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            skeleton._read_json_cached.cache_clear()
            first = skeleton.load_trackwork_for_horse(
                facts, 1, 1, horse_name="馬一"
            )
            second = skeleton.load_trackwork_for_horse(
                facts, 1, 2, horse_name="馬二"
            )
            cache = skeleton._read_json_cached.cache_info()
            self.assertEqual((cache.misses, cache.hits), (1, 1))
            first["horse_name"] = "已修改"
            self.assertEqual(second["horse_name"], "馬二")

    def test_cloud_placeholder_prior_is_not_opened(self) -> None:
        path = Path("/virtual/cloud-placeholder.csv")
        with (
            mock.patch.object(live_priors, "_is_materialized_file", return_value=False),
            mock.patch.object(live_priors.pd, "read_csv") as read_csv,
        ):
            self.assertIsNone(live_priors._read_prior_csv(path, ("Starts",)))
            read_csv.assert_not_called()

    def test_stats_season_discovery_includes_new_season(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for season in ("25_26", "26_27", "not-a-season"):
                (root / season).mkdir()
            self.assertEqual(
                [path.name for path in live_priors._season_stats_dirs(root)],
                ["25_26", "26_27"],
            )

    def test_race_files_use_numeric_order(self) -> None:
        paths = [Path("Race_10_Logic.json"), Path("Race_2_Logic.json"), Path("Race_1_Logic.json")]
        self.assertEqual(
            [path.name for path in sorted(paths, key=auto._race_file_sort_key)],
            ["Race_1_Logic.json", "Race_2_Logic.json", "Race_10_Logic.json"],
        )

    def test_facts_files_use_numeric_order_and_reject_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for race_number in (10, 2, 1):
                (folder / f"07-15 Race {race_number} Facts.md").write_text(
                    "facts", encoding="utf-8"
                )
            self.assertEqual(
                [race for race, _path in main._iter_facts_files(folder)],
                [1, 2, 10],
            )
            (folder / "copy Race 2 Facts.md").write_text("facts", encoding="utf-8")
            with self.assertRaises(SystemExit):
                main._iter_facts_files(folder)

    def test_auto_rejects_ambiguous_support_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            logic = folder / "Race_1_Logic.json"
            logic.write_text("{}", encoding="utf-8")
            (folder / "a Race 1 Facts.md").write_text("facts", encoding="utf-8")
            (folder / "b Race 1 Facts.md").write_text("facts", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "multiple Facts files"):
                auto._facts_path_for_logic(logic, 1)

    def test_summary_distinguishes_scored_from_evaluated_races(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            runner = auto.HKJCAutoOrchestrator(folder)
            logic = _minimal_logic()
            logic["horses"]["1"]["python_auto"] = {"rank": 1, "ability_score": 60}
            with mock.patch.object(runner, "_load_meeting_results", return_value={}):
                summary = runner._write_evaluation_summary([logic])
            self.assertEqual(summary["race_count"], 1)
            self.assertEqual(summary["evaluated_race_count"], 0)
            self.assertEqual(sum(summary["kpis"].values()), 0)

    def test_racecard_uses_horse_number_when_name_spelling_differs(self) -> None:
        _, metadata = auto._parse_racecard_meta(
            "馬號: 3\n馬名: 官方寫法\n負磅: 126\n騎師: 鍾易禮 (-2)\n"
            "檔位: 7\n練馬師: 測試練馬師\n評分: 67\n評分+/-: -2\n"
        )
        self.assertEqual(metadata["3"]["rating"], 67)
        self.assertEqual(metadata["3"]["change"], -2)
        self.assertEqual(metadata["3"]["jockey"], "鍾易禮")
        self.assertEqual(metadata["3"]["weight"], 124)
        self.assertEqual(metadata["3"]["barrier"], 7)

    def test_facts_header_does_not_inject_second_combo_prior_source(self) -> None:
        horse = _minimal_logic()["horses"]["1"]
        auto._enrich_horse_headers(
            {"1": horse},
            {"1": {"horse_name": "測試甲", "jockey": "潘頓", "trainer": "蔡約翰"}},
        )
        self.assertNotIn("jockey_trainer_combo_prior", horse["_data"])

    def test_same_complete_logic_scores_same_with_header_fallback_present(self) -> None:
        first = _minimal_logic()["horses"]["1"]
        second = copy.deepcopy(first)
        auto._enrich_horse_headers({"1": first}, {})
        auto._enrich_horse_headers(
            {"1": second},
            {"1": {"horse_name": "測試甲", "jockey": "潘頓", "trainer": "蔡約翰"}},
        )
        context = _minimal_logic()["race_analysis"]
        score_a = RacingEngine(first, copy.deepcopy(context)).analyze_horse()["ability_score"]
        score_b = RacingEngine(second, copy.deepcopy(context)).analyze_horse()["ability_score"]
        self.assertEqual(score_a, score_b)

    def test_authoritative_header_overwrites_stale_logic_and_data_copy(self) -> None:
        horse = _minimal_logic()["horses"]["1"]
        horse.update({"jockey": "舊騎師", "trainer": "舊練馬師", "weight": "135"})
        horse["_data"].update(
            {"jockey_name": "更舊騎師", "trainer_name": "更舊練馬師", "weight_carried": 133}
        )
        auto._enrich_horse_headers(
            {"1": horse},
            {"1": {"jockey": "新騎師", "trainer": "新練馬師", "weight": "124"}},
        )
        self.assertEqual(horse["jockey"], "新騎師")
        self.assertEqual(horse["trainer"], "新練馬師")
        self.assertEqual(horse["weight"], "124")
        self.assertEqual(horse["_data"]["jockey_name"], "新騎師")
        self.assertEqual(horse["_data"]["trainer_name"], "新練馬師")
        self.assertEqual(horse["_data"]["weight_carried"], "124")

    def test_alignment_builds_field_names_after_official_racecard_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            logic_path = folder / "Race_1_Logic.json"
            facts = folder / "07-15 Race 1 Facts.md"
            card = folder / "07-15 Race 1 排位表.md"
            facts.write_text(
                "### 馬號 1 — Facts馬名 | 騎師: Facts騎師 | 練馬師: Facts練馬師"
                " | 負磅: 126 | 檔位: 9\n",
                encoding="utf-8",
            )
            card.write_text(
                "班次: 第四班\n馬號: 1\n馬名: 官方馬名\n烙號: J100\n負磅: 126\n"
                "騎師: 鍾易禮 (-2)\n檔位: 3\n練馬師: 官方練馬師\n評分: 67\n",
                encoding="utf-8",
            )
            logic = _minimal_logic()
            logic["horses"]["1"]["horse_name"] = "舊馬名"
            logic["horses"]["1"]["hkjc_horse_id"] = "HK_2023_J100"
            auto._align_runner_headers(
                logic_path, logic["race_analysis"], logic["horses"]
            )
            horse = logic["horses"]["1"]
            self.assertEqual(horse["horse_name"], "官方馬名")
            self.assertEqual(horse["jockey"], "鍾易禮")
            self.assertEqual(horse["trainer"], "官方練馬師")
            self.assertEqual(horse["weight"], 124)
            self.assertEqual(horse["barrier"], 3)
            self.assertEqual(logic["race_analysis"]["field_horse_names"], ["官方馬名"])

    def test_alignment_rejects_logic_racecard_runner_set_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            logic_path = folder / "Race_1_Logic.json"
            (folder / "07-15 Race 1 排位表.md").write_text(
                "馬號: 1\n馬名: 馬一\n評分: 60\n"
                "馬號: 2\n馬名: 馬二\n評分: 59\n",
                encoding="utf-8",
            )
            logic = _minimal_logic()
            with self.assertRaisesRegex(ValueError, "runner set differs"):
                auto._align_runner_headers(
                    logic_path, logic["race_analysis"], logic["horses"]
                )

    def test_alignment_drops_runner_missing_from_racecard_as_scratched(self) -> None:
        # 存檔 7/441 場：建 Logic 之後退出，排位表重抽時已經冇咗嗰匹 —— 以前成場唔評分。
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            logic_path = folder / "Race_1_Logic.json"
            (folder / "07-15 Race 1 排位表.md").write_text(
                "馬號: 1\n馬名: 馬一\n評分: 60\n", encoding="utf-8",
            )
            logic = _minimal_logic()
            logic["horses"]["1"]["horse_name"] = "馬一"
            logic["horses"]["2"] = copy.deepcopy(logic["horses"]["1"])
            logic["horses"]["2"]["horse_name"] = "退出馬"
            auto._align_runner_headers(logic_path, logic["race_analysis"], logic["horses"])
            self.assertEqual(sorted(logic["horses"]), ["1"])
            self.assertEqual(logic["race_analysis"]["scratched_after_logic"],
                             [{"horse_number": "2", "horse_name": "退出馬"}])

    def test_weight_review_uses_live_race_shape_context_feature(self) -> None:
        logic = _minimal_logic()
        horse = logic["horses"]["1"]
        context = logic["race_analysis"]
        live = RacingEngine(copy.deepcopy(horse), copy.deepcopy(context)).analyze_horse()
        reviewed = review_auto_weighting.compute_full_feature_scores(horse, context)
        self.assertEqual(
            reviewed["race_shape_context_score"],
            live["derived_feature_scores"]["race_shape_context_score"],
        )

    def test_reflector_rescore_uses_production_prior_cleanup_and_ranking(self) -> None:
        logic = _minimal_logic()
        logic["horses"]["1"]["_data"]["jockey_trainer_combo_prior"] = {
            "starts": 999,
            "win_rate": 99,
            "place_rate": 99,
        }
        rescored = rescore_backtest.rescore_logic(logic)
        horse = rescored["horses"]["1"]
        self.assertNotIn("jockey_trainer_combo_prior", horse["_data"])
        self.assertEqual(horse["python_auto"]["rank"], 1)

    def test_invalid_scoring_does_not_overwrite_last_good_logic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Race_1_Logic.json"
            original = _minimal_logic()
            path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
            runner = auto.HKJCAutoOrchestrator(path)
            with (
                mock.patch.object(auto, "validate_logic_data", return_value=["forced failure"]),
                mock.patch.object(auto, "_enrich_profile_history"),
            ):
                self.assertIsNone(runner.score_race(path))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)

    def test_invalid_report_does_not_overwrite_last_good_logic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Race_1_Logic.json"
            original = _minimal_logic()
            path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
            runner = auto.HKJCAutoOrchestrator(path)
            with (
                mock.patch.object(
                    auto,
                    "prepare_race_outputs",
                    side_effect=ValueError("forced report failure"),
                ),
                mock.patch.object(auto, "_enrich_profile_history"),
            ):
                self.assertIsNone(runner.score_race(path))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)

    def test_extra_stale_runner_forces_logic_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            facts = folder / "07-15 Race 1 Facts.md"
            logic = folder / "Race_1_Logic.json"
            facts.write_text("### 馬號 1 — 測試甲\n", encoding="utf-8")
            logic.write_text(
                json.dumps({"horses": {"1": {}, "12": {"horse_name": "已退出"}}}, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertTrue(main._logic_needs_refresh(facts, logic, [1]))

    def test_newer_racecard_forces_logic_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            facts = folder / "07-15 Race 1 Facts.md"
            card = folder / "07-15 Race 1 排位表.md"
            logic = folder / "Race_1_Logic.json"
            facts.write_text("### 馬號 1 — 測試甲\n", encoding="utf-8")
            card.write_text("馬號: 1\n馬名: 測試甲\n評分: 60\n", encoding="utf-8")
            logic.write_text(
                json.dumps({"horses": {"1": {}}}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.utime(facts, ns=(1_000_000_000, 1_000_000_000))
            os.utime(logic, ns=(2_000_000_000, 2_000_000_000))
            os.utime(card, ns=(3_000_000_000, 3_000_000_000))
            self.assertTrue(main._logic_needs_refresh(facts, logic, [1]))

    def test_validation_rejects_formula_contract_drift(self) -> None:
        logic = _minimal_logic()
        horse = logic["horses"]["1"]
        horse["python_auto"] = RacingEngine(
            horse, logic["race_analysis"]
        ).analyze_horse()
        auto._apply_sip_enhancements(logic["horses"])
        auto.ensure_verdict(logic)
        logic["python_auto_run_contract"] = auto.scoring_run_contract()
        self.assertEqual(auto.validate_logic_data(logic), [])
        logic["python_auto_run_contract"]["matrix_formulas"]["race_shape"][0]["weight"] = 999
        self.assertIn(
            "SCHEMA-009 run contract matrix formulas mismatch",
            auto.validate_logic_data(logic),
        )

    def test_validation_checks_ability_formula_even_with_sip_boost(self) -> None:
        """SIP boost 係加落**原始尺**，顯示尺再由原始尺換算——同
        `hkjc_auto_orchestrator._apply_sip_enhancements` 一樣。"""
        logic = _minimal_logic()
        horse_auto = RacingEngine(
            logic["horses"]["1"], logic["race_analysis"]
        ).analyze_horse()
        base_raw = horse_auto["ability_score_raw"]
        horse_auto["sip_flags"] = [
            {"reason": "fixture", "boost": 1.0, "original_score_raw": base_raw}
        ]
        horse_auto["ability_score_raw"] = round(base_raw + 1.0, 2)
        horse_auto["ability_score"] = round(
            auto_scoring.to_display_scale(horse_auto["ability_score_raw"]), 2
        )
        horse_auto["grade"] = auto.compute_grade(horse_auto["ability_score"])
        logic["horses"]["1"]["python_auto"] = horse_auto
        auto.ensure_verdict(logic)
        logic["python_auto_run_contract"] = auto.scoring_run_contract()
        self.assertNotIn(
            "SCORE-004",
            " ".join(auto.validate_logic_data(logic)),
        )

        # 原始尺再偷加 4 分而 sip_flags 冇交代 → 公式核對要響。
        horse_auto["ability_score_raw"] = round(horse_auto["ability_score_raw"] + 4.0, 2)
        horse_auto["ability_score"] = round(
            auto_scoring.to_display_scale(horse_auto["ability_score_raw"]), 2
        )
        horse_auto["grade"] = auto.compute_grade(horse_auto["ability_score"])
        auto.ensure_verdict(logic)
        self.assertIn(
            "SCORE-004",
            " ".join(auto.validate_logic_data(logic)),
        )

    def test_validation_includes_live_distance_suitability_adjustment(self) -> None:
        """9D：同程表現係 centred 維度，權重 × (分 − 60) 要等於路程修正；validator
        核對同一條公式，而且兩者對唔上就要報 SCORE-008。"""
        logic = _minimal_logic()
        horse_auto = RacingEngine(
            logic["horses"]["1"], logic["race_analysis"]
        ).analyze_horse()
        adjustment = 0.4284
        weight = auto_scoring.CENTRED_MATRIX_WEIGHTS["distance_fit"]
        horse_auto["distance_suitability_adjustment"]["raw_adjustment"] = adjustment
        horse_auto["matrix_scores"]["distance_fit"] = round(60.0 + adjustment / weight, 4)
        horse_auto["ability_score_raw"] = round(
            horse_auto["ability_score_raw"] + adjustment, 2
        )
        horse_auto["ability_score"] = round(
            auto_scoring.to_display_scale(horse_auto["ability_score_raw"]), 2
        )
        horse_auto["grade"] = auto.compute_grade(horse_auto["ability_score"])
        logic["horses"]["1"]["python_auto"] = horse_auto
        auto.ensure_verdict(logic)
        logic["python_auto_run_contract"] = auto.scoring_run_contract()

        errors = auto.validate_logic_data(logic)
        self.assertNotIn("SCORE-004", " ".join(errors))
        self.assertNotIn("SCORE-008", " ".join(errors))

        # 調整同 distance_fit 對唔上 → SCORE-008
        horse_auto["distance_suitability_adjustment"]["raw_adjustment"] = 0.0
        self.assertIn("SCORE-008", " ".join(auto.validate_logic_data(logic)))

    def test_validation_catches_a_display_scale_that_does_not_match_the_raw(self) -> None:
        """兩個尺各行各路 → SCORE-007。呢個係「顯示尺唔准變成第二個模型」嘅閘。"""
        logic = _minimal_logic()
        horse_auto = RacingEngine(
            logic["horses"]["1"], logic["race_analysis"]
        ).analyze_horse()
        horse_auto["ability_score"] = round(horse_auto["ability_score"] + 6.0, 2)
        horse_auto["grade"] = auto.compute_grade(horse_auto["ability_score"])
        logic["horses"]["1"]["python_auto"] = horse_auto
        auto.ensure_verdict(logic)
        logic["python_auto_run_contract"] = auto.scoring_run_contract()
        self.assertIn(
            "SCORE-007",
            " ".join(auto.validate_logic_data(logic)),
        )

    def test_shadow_watch_reads_derived_feature_namespace(self) -> None:
        horse = {
            "_data": {
                "best_distance": "今仗 1650m = 相近贏馬經驗",
                "draw_position_fit": "✅匹配",
                "trackwork_digest": "操練穩定",
                "trackwork_health": "正常",
                "last_finish": 1,
            }
        }
        scored = {
            "rank": 3,
            "feature_scores": {"risk_score": 65},
            "derived_feature_scores": {
                "same_distance_signal_score": 50,
                "trackwork_trend_score": 70,
            },
        }
        context = {"venue": "跑馬地", "distance": "1650m"}
        self.assertEqual(_shadow_flag_candidates(horse, context, scored), [])
        scored["derived_feature_scores"]["same_distance_signal_score"] = 60
        self.assertTrue(_shadow_flag_candidates(horse, context, scored))

    def test_scoring_csv_includes_derived_and_matrix_audit_scores(self) -> None:
        logic = _minimal_logic()
        logic["horses"]["1"]["python_auto"] = RacingEngine(
            logic["horses"]["1"], logic["race_analysis"]
        ).analyze_horse()
        header = render_race_csv(logic).splitlines()[0].split(",")
        self.assertIn("race_shape_context_score", header)
        self.assertIn("matrix_race_shape", header)

    def test_profile_history_excludes_same_day_and_future_results(self) -> None:
        horse = _minimal_logic()["horses"]["1"]
        horse["trackwork"] = {"horseid": "HK_2024_A001"}
        entries = [
            {
                "date": "20/07/26",
                "rating": 99,
                "class_grade": "1",
                "placing": 1,
                "jockey": "未來騎師",
                "running_positions": [1, 1, 1],
            },
            {
                "date": "15/07/26",
                "rating": 88,
                "class_grade": "2",
                "placing": 1,
                "jockey": "同日騎師",
                "running_positions": [1, 1, 1],
            },
            {
                "date": "10/07/26",
                "rating": 60,
                "class_grade": "4",
                "placing": 4,
                "jockey": "舊騎師",
                "running_positions": [4, 4, 4],
            },
        ]
        with mock.patch.object(
            auto,
            "_get_profile_scraper",
            return_value=lambda _horse_id: {"entries": entries},
        ):
            auto._enrich_profile_history(
                {"1": horse},
                as_of_date=date(2026, 7, 15),
            )
        self.assertEqual(horse["_data"]["rating_high_3s"], 60)
        self.assertIn("今仗轉用騎師潘頓", horse["_data"]["jockey_change_note"])

    def test_meeting_date_is_inferred_from_archive_folder(self) -> None:
        inferred = auto._meeting_date_for_logic(
            Path("/archive/2026-07-15_HappyValley/Race_1_Logic.json"),
            {},
        )
        self.assertEqual(inferred, date(2026, 7, 15))

    def test_serial_logic_failure_stops_before_scoring(self) -> None:
        for workers, races in ((3, (1,)), (1, (1, 2))):
            with self.subTest(workers=workers, races=races), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                old_logic = '{"horses": {"1": {"horse_name": "舊資料"}}}'
                for race in races:
                    (folder / f"07-15 Race {race} Facts.md").write_text(
                        "### 馬號 1 — 測試甲\n", encoding="utf-8"
                    )
                    (folder / f"Race_{race}_Logic.json").write_text(old_logic, encoding="utf-8")

                def invalid_build(cmd, **_kwargs):
                    Path(cmd[cmd.index("--output") + 1]).write_text(
                        '{"horses": {"2": {}}}', encoding="utf-8"
                    )
                    return subprocess.CompletedProcess(cmd, 0)

                with (
                    mock.patch.object(main, "_logic_needs_refresh", return_value=True),
                    mock.patch.object(main.subprocess, "run", side_effect=invalid_build),
                    mock.patch.object(main, "_run_auto") as score,
                ):
                    with self.assertRaises(SystemExit) as stopped:
                        main._generate_logic(folder, False, workers)
                        main._run_auto(folder, False)
                self.assertEqual(stopped.exception.code, 1)
                score.assert_not_called()
                self.assertEqual((folder / "Race_1_Logic.json").read_text(encoding="utf-8"), old_logic)

    def test_auto_rerun_replaces_first_section_evidence_from_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "Race_1_Logic.json"
            facts = folder / "07-15 Race 1 Facts.md"
            logic = _minimal_logic()
            path.write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")
            runner = auto.HKJCAutoOrchestrator(folder)
            header = "### 馬號 1 — 測試甲\n全段速剖面\n| # | Δ1 |\n"
            for rows, expected in (
                ("| 1 | -0.64 |\n| 2 | +0.34 |\n", -0.64),
                ("| 1 | +0.41 |\n| 2 | +1.69 |\n", 0.41),
                ("| 1 | +0.41 |\n", None),
                ("| 1 | -0.64 |\n| 2 | +0.34 |\n", -0.64),
                ("", None),
            ):
                with self.subTest(rows=rows):
                    facts.write_text(header + rows, encoding="utf-8")
                    with mock.patch.object(auto, "_get_profile_scraper", return_value=None):
                        result = runner.score_race(path)
                    self.assertIsNotNone(result)
                    horse = result["horses"]["1"]
                    self.assertEqual(horse["_data"].get("first_section_min_delta"), expected)
                    if expected is None:
                        self.assertNotIn("first_section_min_delta", horse["_data"])
                    clean = copy.deepcopy(horse)
                    clean["_data"].pop("first_section_min_delta", None)
                    if expected is None:
                        self.assertEqual(
                            engine_core.SpeedScorer(horse, {}).compute()[0],
                            engine_core.SpeedScorer(clean, {}).compute()[0],
                        )

    def test_logic_only_input_keeps_embedded_first_section_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "Race_1_Logic.json"
            logic = _minimal_logic()
            logic["horses"]["1"]["_data"]["first_section_min_delta"] = -0.64
            path.write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(auto, "_get_profile_scraper", return_value=None):
                result = auto.HKJCAutoOrchestrator(path).score_race(path)
            self.assertIsNotNone(result)
            self.assertEqual(result["horses"]["1"]["_data"]["first_section_min_delta"], -0.64)

    def test_fresh_logic_build_replaces_stale_runner_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            facts = folder / "07-15 Race 1 Facts.md"
            logic = folder / "Race_1_Logic.json"
            facts.write_text("fixture", encoding="utf-8")
            logic.write_text(
                json.dumps({"horses": {"9": {"horse_name": "已退出"}}}, ensure_ascii=False),
                encoding="utf-8",
            )

            def fake_run(cmd, **_kwargs):
                output = Path(cmd[6])
                data = {
                    "horses": {
                        "1": {"horse_name": "馬1"},
                        "2": {"horse_name": "馬2"},
                    }
                }
                output.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch.object(main.subprocess, "run", side_effect=fake_run):
                result = main._generate_logic_for_race(
                    1, facts, [1, 2], logic, stream=False
                )

            self.assertEqual(result["returncode"], 0)
            self.assertEqual(set(json.loads(logic.read_text(encoding="utf-8"))["horses"]), {"1", "2"})


if __name__ == "__main__":
    unittest.main()


def test_legacy_trackwork_does_not_expose_race_day(tmp_path):
    facts = tmp_path / '10-01 Race 1 Facts.md'
    facts.write_text('facts')
    payload = {'racedate': '2026/10/01', 'horses': {'1': {'horse_name': '馬一', 'entries': [
        {'date': '2026-10-01', 'type_raw': '出賽', 'type': 'other', 'details': '(3/14)'}
    ], 'summary': {}, 'stability_digest': {}}}}
    (tmp_path / '10-01 Race 1 晨操.json').write_text(json.dumps(payload, ensure_ascii=False))
    result = skeleton.load_trackwork_for_horse(facts, 1, 1, '馬一')
    assert '(3/14)' not in json.dumps(result, ensure_ascii=False)


def test_trackwork_boundary_and_repeat_leave_normal_data_unchanged(tmp_path):
    facts = tmp_path / '10-01 Race 1 Facts.md'
    facts.write_text('facts')
    horse = {'horse_name': '馬一', 'entries': [
        {'date': '2026-09-10', 'type': 'trotting', 'type_raw': '踱步', 'gear': '', 'details': ''},
        {'date': '2026-09-30', 'type': 'trotting', 'type_raw': '踱步', 'gear': '', 'details': ''},
    ], 'summary': {'marker': 'unchanged'}, 'stability_digest': {}}
    path = tmp_path / '10-01 Race 1 晨操.json'
    path.write_text(json.dumps({'racedate': '2026/10/01', 'window_days': 21, 'horses': {'1': horse}}))
    assert skeleton.load_trackwork_for_horse(facts, 1, 1, '馬一') == horse
    assert skeleton.load_trackwork_for_horse(facts, 1, 1, '馬一') == horse
    horse['entries'].append({'date': '2026-10-01', 'type': 'other', 'type_raw': '出賽', 'details': '(3/14)'})
    path.write_text(json.dumps({'racedate': '2026/10/01', 'window_days': 21, 'horses': {'1': horse}}))
    result = skeleton.load_trackwork_for_horse(facts, 1, 1, '馬一')
    assert [e['date'] for e in result['entries']] == ['2026-09-10', '2026-09-30']
    assert result['stability_digest']['workout_load_21d']['active_days'] == 2


def test_trackwork_day_first_date_format(tmp_path):
    facts = tmp_path / '10-01 Race 1 Facts.md'
    facts.write_text('facts')
    horse = {'horse_name': '精算無雙', 'entries': [{'date': '2026-09-30', 'type': 'trotting', 'type_raw': '踱步', 'gear': '', 'details': ''}], 'summary': {}, 'stability_digest': {}}
    path = tmp_path / '10-01 Race 1 晨操.json'
    for racedate in ('01/10/2026', '01-10-2026'):
        path.write_text(json.dumps({'racedate': racedate, 'horses': {'1': horse}}))
        assert skeleton.load_trackwork_for_horse(facts, 1, 1, '精算無雙') == horse
