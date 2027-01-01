import pytest

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


DASHBOARD_DIR = Path(__file__).resolve().parents[1]
if str(DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_DIR))

import generate_static  # noqa: E402
import importlib  # noqa: E402

importlib.import_module("services.au_refund_export")
importlib.import_module("services.featured_picks")


def test_au_source_fingerprint_tracks_scoring_inputs(tmp_path):
    meeting = SimpleNamespace(region=generate_static.Region.AU, folder_paths={"Kelvin": str(tmp_path)})
    before = generate_static._source_fingerprint(meeting)
    logic = tmp_path / "Race_1_Logic.json"
    logic.write_text('{}')
    after_logic = generate_static._source_fingerprint(meeting)
    assert after_logic != before
    scoring = tmp_path / "Race_1_Auto_Scoring.csv"
    scoring.write_text('ability_score\n70\n')
    after_scoring = generate_static._source_fingerprint(meeting)
    assert after_scoring != after_logic
    assert generate_static._source_fingerprint(meeting) == after_scoring


class DropAuMeetingTests(unittest.TestCase):
    """Archiving a meeting has to be able to take it off the dashboard.

    Before `drop_au_meetings` existed the incremental path could only add or
    replace, so an archived meeting stayed in the published snapshot forever and
    the scheduler's pre-publish check refused to deploy -- correctly. Cloudflare
    sat on a stale snapshot for two nights while four freshly analysed meetings
    waited behind the gate.
    """

    def _snapshot(self, tmp):
        payload = {
            "meetings": [
                {"date": "2026-08-05", "venue": "Belmont", "region": "AU"},
                {"date": "2026-08-05", "venue": "Cranbourne", "region": "AU"},
                {"date": "2026-07-15", "venue": "HappyValley", "region": "HK"},
            ],
            "races": {
                "2026-08-05|Belmont": {"meeting": {"region": "AU"},
                    "races_by_analyst": {"K": [{"race_number": 1}]}},
                "2026-08-05|Cranbourne": {"meeting": {"region": "AU"},
                    "races_by_analyst": {"K": [{"race_number": 1}]}},
                "2026-07-15|HappyValley": {"meeting": {"region": "HK"},
                    "races_by_analyst": {"K": [{"race_number": 1}]}},
            },
            "consensus": {
                "2026-08-05|Belmont|1": {"x": 1},
                "2026-08-05|Cranbourne|1": {"x": 1},
                "2026-07-15|HappyValley|1": {"x": 1},
            },
            "roi": {},
        }
        path = Path(tmp) / "live.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_drops_meeting_races_and_consensus_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = generate_static.drop_au_meetings(
                self._snapshot(tmp), ["2026-08-05|Belmont"])
        self.assertEqual([f"{m['date']}|{m['venue']}" for m in out["meetings"]],
                         ["2026-08-05|Cranbourne", "2026-07-15|HappyValley"])
        self.assertNotIn("2026-08-05|Belmont", out["races"])
        # consensus keys 係 `{meeting_key}|...`，要跟埋走，唔可以留孤兒。
        self.assertEqual(sorted(out["consensus"]),
                         ["2026-07-15|HappyValley|1", "2026-08-05|Cranbourne|1"])

    def test_drops_several_and_leaves_the_rest_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = generate_static.drop_au_meetings(
                self._snapshot(tmp),
                ["2026-08-05|Belmont", "2026-08-05|Cranbourne"])
        self.assertEqual(len(out["meetings"]), 1)
        self.assertEqual(out["meetings"][0]["venue"], "HappyValley")

    def test_unknown_key_is_a_no_op_not_a_crash(self):
        # 早更／晚更都會傳「dashboard 上已經冇」嘅 key（例如上一個 run 已經剪走）。
        with tempfile.TemporaryDirectory() as tmp:
            out = generate_static.drop_au_meetings(
                self._snapshot(tmp), ["2026-01-01|Nowhere"])
        self.assertEqual(len(out["meetings"]), 3)

    def test_meta_is_rebuilt_so_the_counts_match_what_remains(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = generate_static.drop_au_meetings(
                self._snapshot(tmp), ["2026-08-05|Belmont"])
        # 剪走 Belmont 之後 AU 應該只剩 Cranbourne 一個場次。meta 冇重建嘅話
        # dashboard 個 header 會報一個唔存在嘅場次數。
        self.assertEqual(out["meta"]["regions"]["AU"]["meetings"], 1)

    def test_json_only_step_never_builds_html_or_live_feeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out = self._snapshot(tmp), Path(tmp) / "out.json"
            payload = json.loads(base.read_text(encoding="utf-8"))
            payload["sports_feed"] = {"sports": {"nba": {"analysis_run_id": "nba:live"}}}
            base.write_text(json.dumps(payload), encoding="utf-8")
            argv = ["generate_static.py", "--base-snapshot", str(base), "--drop-meeting",
                    "2026-08-05|Belmont", "--json-only", "--output-json", str(out)]
            with patch.object(sys, "argv", argv), \
                    patch.object(generate_static, "generate_html", side_effect=AssertionError("built HTML")):
                generate_static.main()
            result = generate_static.load_snapshot(out)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["live.json", "out.json"])
        self.assertEqual(len(result["meetings"]), 2)
        # 正式發佈嗰轉要靠呢份舊 feed 做後備，中間步驟唔可以整走。
        self.assertEqual(result["sports_feed"]["sports"]["nba"]["analysis_run_id"], "nba:live")

    def test_json_only_near_the_upload_limit_does_the_full_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            argv = ["generate_static.py", "--base-snapshot", str(self._snapshot(tmp)), "--drop-meeting",
                    "2026-08-05|Belmont", "--json-only", "--output-json", str(out)]

            def rebuild(payload):
                payload["sports_feed"] = {"fresh": True}
                return "<html></html>"

            with patch.object(sys, "argv", argv), patch.object(generate_static, "JSON_ONLY_MAX_BYTES", 1), \
                    patch.object(generate_static, "generate_html", side_effect=rebuild):
                generate_static.main()
            self.assertEqual(generate_static.load_snapshot(out)["sports_feed"], {"fresh": True})
            self.assertTrue(out.with_suffix(".html").exists())

    def test_json_only_is_refused_for_a_publishing_build(self):
        for extra in ([], ["--from-snapshot", "x.json", "--output-json", "y.json"]):
            with patch.object(sys, "argv", ["generate_static.py", "--json-only", *extra]), \
                    self.assertRaises(SystemExit):
                generate_static.main()


class GenerateStaticTests(unittest.TestCase):
    def test_generate_html_always_replaces_cached_sports_feed(self):
        fresh_feed = {
            "schema_version": 2,
            "validation_status": "valid",
            "sports": {
                "nba": {"analysis_run_id": "nba:fresh", "recommendations": []},
                "tennis": {"analysis_run_id": "tennis:fresh", "recommendations": []},
            },
        }
        data = {
            "meetings": [],
            "races": {},
            "consensus": {},
            "roi": {},
            "sports_feed": {
                "schema_version": 2,
                "sports": {"nba": {"analysis_run_id": "nba:stale"}},
            },
        }

        with patch.object(generate_static, "build_multisport_feed", return_value=fresh_feed):
            html = generate_static.generate_html(data)

        self.assertEqual(data["sports_feed"], fresh_feed)
        self.assertIn("nba:fresh", html)
        self.assertNotIn("nba:stale", html)

    def test_generate_html_uses_explicit_live_tennis_database(self):
        data = {"meetings": [], "races": {}, "consensus": {}, "roi": {}}
        tennis_db = "/srv/wongchoi/live/tennis_wc.db"
        fresh_feed = {
            "schema_version": 2,
            "validation_status": "valid",
            "sports": {},
        }

        with patch.dict("os.environ", {"WC_TENNIS_DB_PATH": tennis_db}):
            with patch.object(
                generate_static,
                "build_multisport_feed",
                return_value=fresh_feed,
            ) as build:
                generate_static.generate_html(data)

        self.assertEqual(
            build.call_args.kwargs["tennis_db_path"],
            Path(tennis_db),
        )

    def test_generate_html_uses_machine_local_tennis_database_pointer(self):
        data = {"meetings": [], "races": {}, "consensus": {}, "roi": {}}
        fresh_feed = {
            "schema_version": 2,
            "validation_status": "valid",
            "sports": {},
        }

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            tennis_db = home / "stable-runtime" / "tennis_wc.db"
            (home / ".wongchoi_tennis_db").write_text(
                f"{tennis_db}\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {"WC_TENNIS_DB_PATH": ""}):
                with patch.object(Path, "home", return_value=home):
                    with patch.object(
                        generate_static,
                        "build_multisport_feed",
                        return_value=fresh_feed,
                    ) as build:
                        generate_static.generate_html(data)

        self.assertEqual(
            build.call_args.kwargs["tennis_db_path"],
            tennis_db,
        )

    def test_unavailable_local_tennis_cannot_erase_valid_live_feed(self):
        cached_tennis = {
            "analysis_run_id": "tennis:2026-08-13",
            "validation_status": "valid",
            "recommendations": [{"id": "tennis:kept"}],
        }
        fresh_feed = {
            "schema_version": 2,
            "validation_status": "valid",
            "sports": {
                "nba": {"analysis_run_id": "nba:2026-08-13", "validation_status": "valid"},
                "tennis": {
                    "analysis_run_id": "tennis:unavailable",
                    "validation_status": "unavailable",
                    "recommendations": [],
                },
            },
        }
        data = {
            "meetings": [], "races": {}, "consensus": {}, "roi": {},
            "sports_feed": {"schema_version": 2, "sports": {"tennis": cached_tennis}},
        }

        with patch.object(generate_static, "build_multisport_feed", return_value=fresh_feed):
            generate_static.generate_html(data)

        kept = data["sports_feed"]["sports"]["tennis"]
        self.assertEqual(kept["analysis_run_id"], "tennis:2026-08-13")
        self.assertEqual(kept["recommendations"], [{"id": "tennis:kept"}])
        self.assertIn("preserved_from_live_snapshot", kept["warnings"][0])

    def test_newer_valid_live_tennis_beats_older_local_database(self):
        cached = {
            "schema_version": 2,
            "sports": {"tennis": {
                "analysis_run_id": "tennis:2026-08-13",
                "validation_status": "valid",
                "recommendations": [{"id": "newer"}],
            }},
        }
        fresh = {
            "schema_version": 2,
            "sports": {"tennis": {
                "analysis_run_id": "tennis:2026-08-12",
                "validation_status": "valid",
                "recommendations": [{"id": "older"}],
            }},
        }

        merged = generate_static._merge_sports_feed(cached, fresh)

        self.assertEqual(
            merged["sports"]["tennis"]["analysis_run_id"],
            "tennis:2026-08-13",
        )




class ExpiredNbaFeedTests(unittest.TestCase):
    def test_past_nba_feed_is_not_preserved_over_a_blocked_local_view(self):
        # 2026-10-20: 10-15 preseason combos were republished for five days
        # because every deploy preserved the last valid NBA feed.
        cached = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-15",
            "validation_status": "valid",
            "recommendations": [{"id": "old"}],
        }}}
        fresh = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-17",
            "validation_status": "blocked",
            "recommendations": [],
        }}}

        merged = generate_static._merge_sports_feed(cached, fresh, today="2026-10-20")

        self.assertEqual(merged["sports"]["nba"]["analysis_run_id"], "nba:2026-10-17")
        self.assertEqual(merged["sports"]["nba"]["recommendations"], [])

    def test_firewall_blocked_local_nba_view_beats_the_cached_live_feed(self):
        # The cached live feed for 10-21 was published from reports the firewall
        # later blocked; the local firewall verdict must not be overridden by it.
        cached = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-21",
            "validation_status": "valid",
            "recommendations": [{"id": "poisoned"}],
        }}}
        fresh = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-21",
            "validation_status": "blocked",
            "warnings": ["nba_firewall_blocked:BOS_DET"],
            "recommendations": [],
        }}}

        merged = generate_static._merge_sports_feed(cached, fresh, today="2026-10-21")

        self.assertEqual(merged["sports"]["nba"]["recommendations"], [])
        self.assertEqual(merged["sports"]["nba"]["validation_status"], "blocked")

    def test_analysed_but_no_validated_combos_replaces_earlier_same_day_combos(self):
        # 2026-10-23: the 21:00 run published combos with +98.6% EV; the re-run with the
        # calibrated probability layer found no +EV combo, but the live feed was
        # preserved because the local view was "blocked".  Real analysis (source files
        # present) that finds nothing must win over the stale published combos.
        cached = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-23",
            "validation_status": "valid",
            "recommendations": [{"id": "overconfident"}],
        }}}
        fresh = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-23",
            "validation_status": "blocked",
            "source_files": ["Sportsbet_Odds_CLE_PHI.json"],
            "warnings": ["no_validated_nba_combos"],
            "recommendations": [],
        }}}

        merged = generate_static._merge_sports_feed(cached, fresh, today="2026-10-23")

        self.assertEqual(merged["sports"]["nba"]["recommendations"], [])
        self.assertEqual(merged["sports"]["nba"]["validation_status"], "blocked")

    def test_missing_nba_data_with_the_same_warning_still_preserves_live(self):
        # A checkout with no NBA analysis (no source files) must not erase live.
        cached = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-23",
            "validation_status": "valid",
            "recommendations": [{"id": "today"}],
        }}}
        fresh = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-23",
            "validation_status": "blocked",
            "source_files": [],
            "warnings": ["no_validated_nba_combos"],
            "recommendations": [],
        }}}

        merged = generate_static._merge_sports_feed(cached, fresh, today="2026-10-23")

        self.assertEqual(merged["sports"]["nba"]["recommendations"], [{"id": "today"}])

    def test_current_nba_feed_is_still_preserved(self):
        cached = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:2026-10-21",
            "validation_status": "valid",
            "recommendations": [{"id": "today"}],
        }}}
        fresh = {"schema_version": 2, "sports": {"nba": {
            "analysis_run_id": "nba:unavailable",
            "validation_status": "unavailable",
            "recommendations": [],
        }}}

        merged = generate_static._merge_sports_feed(cached, fresh, today="2026-10-20")

        self.assertEqual(merged["sports"]["nba"]["recommendations"], [{"id": "today"}])


class SlimForTransportTests(unittest.TestCase):
    """Cloudflare Pages 硬性拒收任何超過 25 MiB 嘅單一檔案。

    2026-08-07：snapshot 32.5 MiB（九個星期六場次、75 場），deploy 連試三次都被拒，
    於是一整晚嘅分析永遠上唔到 dashboard，而第二朝嘅 run 亦救唔到 —— 佢只覆核
    「已經發佈」嘅場次。體積唔係美觀問題，係一個會靜靜咁食掉一日分析嘅上限。
    """

    def _payload(self, core, raw):
        return {"races": {"k": {"races_by_analyst": {"K": [
            {"horses": [{"core_analysis": core, "raw_text": raw}]}]}}}}

    def _horse(self, payload):
        return payload["races"]["k"]["races_by_analyst"]["K"][0]["horses"][0]

    def test_duplicate_core_analysis_is_dropped(self):
        out, dropped = generate_static._slim_for_transport(
            self._payload("🧠 核心分析\n- 好狀態", "### No.1\n🧠 核心分析\n- 好狀態\n更多"))
        self.assertEqual(dropped, 1)
        self.assertNotIn("core_analysis", self._horse(out))
        # 內容冇消失 —— 前端由 raw_text 拆返 section。
        self.assertIn("核心分析", self._horse(out)["raw_text"])

    def test_core_analysis_not_inside_raw_text_is_kept(self):
        # 逐匹重新檢查，唔係盲剷：唔係子串就一定要留返，否則就係真丟數據。
        out, dropped = generate_static._slim_for_transport(
            self._payload("獨立寫嘅分析", "### No.1\n完全唔同嘅內容"))
        self.assertEqual(dropped, 0)
        self.assertEqual(self._horse(out)["core_analysis"], "獨立寫嘅分析")

    def test_horse_without_core_analysis_is_untouched(self):
        # HKJC 場次一匹都冇 core_analysis（實測 107/107）。
        out, dropped = generate_static._slim_for_transport(
            self._payload("", "### No.1\nHKJC 格式"))
        self.assertEqual(dropped, 0)

    def test_non_snapshot_payloads_pass_through(self):
        # deploy manifest 都行同一個 writer，唔可以當佢係 snapshot。
        manifest = {"files": ["a", "b"]}
        out, dropped = generate_static._slim_for_transport(manifest)
        self.assertIs(out, manifest)
        self.assertEqual(dropped, 0)

    def test_written_snapshot_is_compact_not_pretty(self):
        # indent=2 喺呢個檔案上係 4 MiB 純空白，對住一個 25 MiB 上限。
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "snap.json"
            generate_static._write_json(out, self._payload("a", "xax"))
            body = out.read_text(encoding="utf-8")
        self.assertNotIn("\n", body)        # 冇 indent 換行
        self.assertNotIn('": ', body)       # key 同 value 之間冇空格
        self.assertIn('"races":{', body)    # 緊湊分隔符


class CompressedSnapshotTests(unittest.TestCase):
    def test_unicode_analysis_survives_repeated_merge_writes(self):
        raw = "#### 完整分析 🏇\n" + "速度、步速與證據。\n" * 500
        payload = {"meetings": [], "races": {"AU": {"races_by_analyst": {
            "K": [{"race_number": 1, "horses": [
                {"horse_number": 1, "raw_text": raw, "score": 82.5}]}]}}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            for _ in range(3):
                generate_static._write_json(path, payload)
                encoded = json.loads(path.read_text())
                horse = encoded["races"]["AU"]["races_by_analyst"]["K"][0]["horses"][0]
                self.assertNotIn("raw_text", horse)
                self.assertEqual(horse["score"], 82.5)
                self.assertLess(path.stat().st_size, len(raw.encode()) / 4)
                payload = generate_static.load_snapshot(path)
                restored = payload["races"]["AU"]["races_by_analyst"]["K"][0]["horses"][0]
                self.assertEqual(restored["raw_text"], raw)
            _, bundles = generate_static.extract_analysis_bundles(payload)
            self.assertEqual(next(iter(bundles.values()))["K|1|1|"], raw)

    def test_legacy_snapshot_remains_readable(self):
        payload = {"races": {"HK": {"races_by_analyst": {"K": [
            {"horses": [{"raw_text": "舊分析"}]}]}}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.json"
            path.write_text(json.dumps(payload))
            self.assertEqual(generate_static.load_snapshot(path), payload)
            generate_static._write_json(path, payload)
            self.assertEqual(payload["races"]["HK"]["races_by_analyst"]["K"][0]
                             ["horses"][0]["raw_text"], "舊分析")

    def test_incremental_merge_and_prune_restore_preserved_meeting(self):
        key = "2026-10-19|ShaTin"
        payload = {"meetings": [{"date": "2026-10-19", "venue": "ShaTin", "region": "HKJC"}],
                   "races": {key: {"races_by_analyst": {"K": [
                       {"horses": [{"raw_text": "保留香港完整分析"}]}]}}},
                   "consensus": {}}
        meeting = SimpleNamespace(date="2026-10-17", venue="Narromine",
                                  region=generate_static.Region.AU)
        fresh = ({"date": meeting.date, "venue": meeting.venue, "region": "AU"},
                 "2026-10-17|Narromine", {"races_by_analyst": {}}, {})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            generate_static._write_json(path, payload)
            with patch.object(generate_static, "_meeting_from_directory", return_value=meeting), \
                    patch.object(generate_static, "_collect_meeting", return_value=fresh), \
                    patch.object(generate_static, "_build_snapshot_meta", return_value={}):
                merged = generate_static.collect_incremental_au_data(path, tmp)
                generate_static._write_json(path, merged)
                pruned = generate_static.drop_au_meetings(path, [fresh[1]])
        self.assertEqual(pruned["races"][key], payload["races"][key])
        self.assertEqual(pruned["meetings"], payload["meetings"])

    def test_corrupt_analysis_fails_closed(self):
        payload = {"races": {"AU": {"races_by_analyst": {"K": [
            {"horses": [{"raw_text_gzip": "invalid!"}]}]}}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corrupt.json"
            path.write_text(json.dumps(payload))
            with self.assertRaises(ValueError):
                generate_static.load_snapshot(path)


class TrackGeometryPayloadTests(unittest.TestCase):
    """AU 賽道幾何要入 meeting payload。

    2026-09-02：`au_track_geometry.json` 96 個場地有 85 個有數，但
    `static_template.html` **零次**提及周長或直路 —— 修好咗嘅數據冇人睇到。
    由 payload 帶（唔係由報告文字 parse），舊報告先至唔使重新渲染都有。

    ⚠️ 一定要喺**讀完 cache 之後**先貼。`_collect_meeting()` 嘅結果會入 cache，
    喺嗰度貼就等於「已 cache 嘅場次永遠冇賽道資料」，而且 fingerprint 唔變
    佢哋唔會重新 parse —— 靜靜咁一個場次都冇。
    """

    def test_au_venue_gets_geometry(self):
        data = generate_static._attach_track_geometry({"venue": "Sandown", "region": "AU"})
        geometry = data.get("track_geometry")
        self.assertIsNotNone(geometry)
        self.assertEqual(geometry["circumference_m"], 2087)
        self.assertEqual(geometry["straight_m"], 491)
        self.assertEqual(geometry["direction"], "anticlockwise")

    def test_alias_venues_resolve(self):
        # 呢啲名靠引擎嗰個 alias 表對；dashboard 唔可以自己抄一份
        for venue, circumference in (("Rosehill Gardens", 2048), ("Ballarat Synthetic", 1900)):
            with self.subTest(venue=venue):
                data = generate_static._attach_track_geometry({"venue": venue, "region": "AU"})
                self.assertEqual(data["track_geometry"]["circumference_m"], circumference)

    def test_venue_without_geometry_gets_no_key(self):
        # Broome：兩個來源加人手都查唔到。唔可以貼一個空 dict 落去。
        data = generate_static._attach_track_geometry({"venue": "Broome", "region": "AU"})
        self.assertNotIn("track_geometry", data)

    def test_hk_meetings_are_untouched(self):
        data = generate_static._attach_track_geometry({"venue": "Sha Tin", "region": "HK"})
        self.assertNotIn("track_geometry", data)

    def test_cached_meetings_also_get_geometry(self):
        """貼嘅位要喺 cache 之後 —— 舊 cache entry 冇呢個 key 都要補返。"""
        cached = {"venue": "Randwick", "region": "AU", "date": "2026-08-01"}
        self.assertIn("track_geometry", generate_static._attach_track_geometry(cached))

    def test_stale_geometry_is_cleared_not_kept(self):
        stale = {"venue": "Broome", "region": "AU", "track_geometry": {"circumference_m": 9999}}
        self.assertNotIn("track_geometry", generate_static._attach_track_geometry(stale))


class PublicRoiTests(unittest.TestCase):
    """公開快照同頁面唔准帶任何投注金額（Kelvin 2026-12-26）。"""

    ROI = {"bets": [{"horse_name": "私人馬", "stake": 987.65, "net_profit": -987.65}],
           "running_profit": [{"profit": -987.65}], "daily_breakdown": [{"stake": 987.65}],
           "total_stake": 987.65, "side_roi_by_region": {"au": {}}, "新欄位": 987.65,
           "hkjc_race_meta": {"2026-12-26|shatin|1": {"d": 1200}}}

    def test_snapshot_file_drops_private_bets_carried_by_an_old_snapshot(self):
        for extra in ({}, {"meetings": [], "races": {}, "consensus": {}}):
            with self.subTest(extra=bool(extra)), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "d.json"
                payload = dict(extra, roi=copy.deepcopy(self.ROI))
                generate_static._write_json(path, payload)
                body = path.read_text(encoding="utf-8")
                self.assertNotIn("987.65", body)
                self.assertNotIn("私人馬", body)
                self.assertEqual(json.loads(body)["roi"], {"hkjc_race_meta": self.ROI["hkjc_race_meta"]})
                self.assertEqual(payload["roi"], self.ROI)

    def test_no_numbers_workbook_is_tracked(self):
        root = Path(generate_static.__file__).resolve().parents[1]
        tracked = subprocess.run(["git", "ls-files", "--", "*.numbers"], cwd=root,
                                 capture_output=True, text=True, check=True).stdout
        self.assertEqual(tracked, "")


if __name__ == "__main__":
    unittest.main()

class MultiMeetingMergeTests(unittest.TestCase):
    def test_multi_matches_sequential_snapshot_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'base.json'
            generate_static._write_json(base, {'meetings': [], 'races': {}, 'consensus': {}})
            def meeting(folder):
                return SimpleNamespace(date='2026-12-12', venue=folder,
                                       region=generate_static.Region.AU)
            def collect(m):
                key = f'{m.date}|{m.venue}'
                return ({'date': m.date, 'venue': m.venue, 'region': 'AU'}, key,
                        {'races_by_analyst': {}}, {})
            with patch.object(generate_static, '_meeting_from_directory', side_effect=meeting), \
                 patch.object(generate_static, '_collect_meeting', side_effect=collect), \
                 patch.object(generate_static, '_attach_meeting_context'), \
                 patch.object(generate_static, '_build_snapshot_meta', return_value={'generated': 'fixed'}):
                sequential = Path(tmp) / 'sequential.json'
                generate_static._write_json(sequential, generate_static.collect_incremental_au_data(base, 'A'))
                generate_static._write_json(sequential, generate_static.collect_incremental_au_data(sequential, 'B'))
                multi = Path(tmp) / 'multi.json'
                generate_static._write_json(multi, generate_static.collect_incremental_meetings(base, ['A', 'B']))
            self.assertEqual(sequential.read_bytes(), multi.read_bytes())

    def test_cli_repeat_and_drop_exclusive(self):
        with patch.object(sys, 'argv', ['generate_static', '--base-snapshot', 'base',
                                        '--meeting-dir', 'A', '--au-meeting-dir', 'B']):
            args, _ = generate_static.parse_args()
            self.assertEqual(args.au_meeting_dir, ['A', 'B'])
        with patch.object(sys, 'argv', ['generate_static', '--base-snapshot', 'base',
                                        '--meeting-dir', 'A', '--drop-meeting', 'date|venue']):
            with self.assertRaises(SystemExit) as error:
                generate_static.main()
            self.assertEqual(error.exception.code, 2)


def test_l200c_export_matches_verified_snapshot(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.syspath_prepend(str(DASHBOARD_DIR.parent / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
    import hkjc_shadow_monitor

    snapshot = tmp_path / 'Prediction_Snapshots' / 'one'
    snapshot.mkdir(parents=True)
    (snapshot / 'manifest.json').write_text('{}')
    target = tmp_path / 'L200C_Shadow' / 'one' / 'L200C_Shadow.json'
    target.parent.mkdir(parents=True)
    payload = {'snapshot': 'one', 'manifest_sha256': hashlib.sha256(b'{}').hexdigest(),
               'races': {'1': {'1': {'has_value': True, 'l200c_delta': 0.25,
                                     'last200': {'sub200': [12.4, 12.1], 'd': 0.7, 'c': 1.2}},
                               '2': {'has_value': False, 'l200c_delta': 0}}}}
    target.write_text(json.dumps(payload))
    def outgoing_snapshot(_, *, prefer_deployed):
        assert prefer_deployed is False
        return snapshot, {}
    monkeypatch.setattr(hkjc_shadow_monitor, '_prerace_snapshot', outgoing_snapshot)
    monkeypatch.setattr(generate_static, '_read_race_start_times', lambda _: ({}, set()))
    monkeypatch.setattr(generate_static, '_read_race_watch', lambda _: {})
    horses = [{'horse_number': 1}, {'horse_number': 2}]
    races = {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'horses': horses}]}}
    generate_static._attach_meeting_context(SimpleNamespace(folder_paths={'Kelvin': tmp_path}), {'region': 'hkjc'}, races)
    assert horses[0]['l200c_delta'] == 0.25
    assert abs(horses[0]['l200c_d'] - 0.7) < 1e-9
    assert horses[1]['l200c_delta'] == 0
    assert 'l200c_d' not in horses[1]
    payload['manifest_sha256'] = 'bad'
    target.write_text(json.dumps(payload))
    generate_static._attach_meeting_context(SimpleNamespace(folder_paths={'Kelvin': tmp_path}), {'region': 'hkjc'}, races)
    assert not any(k.startswith('l200c_') for h in horses for k in h)
    target.unlink()
    generate_static._attach_meeting_context(SimpleNamespace(folder_paths={'Kelvin': tmp_path}), {'region': 'hkjc'}, races)
    assert not any(k.startswith('l200c_') for h in horses for k in h)


def test_serialize_au_run_style():
    from models.race import HorseAnalysis, RaceAnalysis
    horse = HorseAnalysis(horse_number=1, horse_name='Alpha', run_style_outlook={
        'source': 'au', 'label': '後上', 'consistency': '信心高'})
    race = RaceAnalysis(race_number=1, horses=[horse])
    assert generate_static._serialize_race(race)['horses'][0]['run_style_outlook'] == horse.run_style_outlook


def test_hkjc_rating_manage_survives_snapshot_serialization():
    from models.race import HorseAnalysis, RaceAnalysis
    horse = HorseAnalysis(horse_number=1, horse_name="測試", rating_manage={"rest_low_rating": True})
    payload = generate_static._serialize_race(RaceAnalysis(race_number=1, horses=[horse]))
    assert payload["horses"][0]["rating_manage"] == {"rest_low_rating": True}


class PublishedAuTests(unittest.TestCase):
    def test_protects_whole_race_and_consensus_in_packed_merge(self):
        key = "2026-12-19|Test"
        meeting = SimpleNamespace(date="2026-12-19", venue="Test", region=generate_static.Region.AU)
        def race(n, start, name):
            return dict(race_number=n, start_time=start, top_picks=[name],
                        horses=[dict(horse_number=1, raw_text=name)])
        old = [race(1, 90, "published"), race(2, 200, "early"), race(3, 80, "missing")]
        new = [race(1, 210, "late"), race(2, 200, "fresh")]
        base = {"meetings": [], "races": {key: {"races_by_analyst": {"Kelvin": old}}},
                "consensus": {key+"|1": {"pick": 1}, key+"|2": {"pick": 2}}}
        fresh = ({"date": meeting.date, "venue": meeting.venue, "region": "au"},
                 key, {"races_by_analyst": {"Kelvin": new}},
                 {key+"|1": {"pick": 3}, key+"|2": {"pick": 4}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "base.json"
            generate_static._write_json(path, base)
            with patch.object(generate_static, "_meeting_from_directory", return_value=meeting), \
                    patch.object(generate_static, "_collect_meeting", return_value=fresh), \
                    patch.object(generate_static, "_attach_meeting_context"), \
                    patch.object(generate_static, "_build_snapshot_meta", return_value={}), \
                    patch.object(generate_static, "datetime") as clock:
                clock.now.return_value.timestamp.return_value = 100
                actual = generate_static.collect_incremental_au_data(path, tmp)
            generate_static._write_json(path, actual)
            actual = generate_static.load_snapshot(path)
        self.assertEqual(actual["races"][key]["races_by_analyst"]["Kelvin"],
                         [old[0], race(2, 200, "fresh"), old[2]])
        self.assertEqual(actual["consensus"], {key+"|1": {"pick": 1}, key+"|2": {"pick": 4}})

    def test_earlier_start_unknown_time_and_cancellation(self):
        for start in [100, 99, None, float("nan"), True]:
            old = {"race_number": 1, "start_time": 200, "watch": {"url": "prior"}}
            data = {"races": {"M": {"races_by_analyst": {"K": [old]}}}}
            new = {"race_number": 1, "start_time": start, "abandoned": start is None}
            fresh = {"races_by_analyst": {"K": [new]}}
            consensus = {"M|1": {"pick": 2}}
            generate_static._retain_published_au_races(data, "M", fresh, consensus, 100)
            self.assertEqual(consensus, {})
            got = fresh["races_by_analyst"]["K"][0]
            expected = {"race_number": 1, "abandoned": True} if start is None else {"race_number": 1, "watch": {"url": "prior"}}
            if type(start) in (int, float) and start == start:
                expected["start_time"] = start
            self.assertEqual(got, expected)

    def test_cancellation_closes_all_previews_without_updating_published_picks(self):
        old = {"race_number": 1, "start_time": 200, "watch": {"url": "prior"},
               "ticket_preview": {"pools": {"Q": {}}}, "au_exotic_shadow": {"status": "ok"},
               "leader_gap": {"gap": 7}, "horses": [{"horse_number": 4, "rank": 1}]}
        previous = {"K": [old], "other": [dict(old, race_number="1")]}
        data = {"races": {"M": {"races_by_analyst": previous}}, "consensus": {"M|1": {"pick": 4}}}
        fresh = {"races_by_analyst": {"K": [{"race_number": 1, "abandoned": True,
                                           "horses": [{"horse_number": 3, "rank": 1}]}]}}
        consensus = {"M|1": {"pick": 3}}
        generate_static._retain_published_au_races(data, "M", fresh, consensus, 100)
        self.assertEqual(consensus, {"M|1": {"pick": 4}})
        for who, number in (("K", 1), ("other", "1")):
            self.assertEqual(fresh["races_by_analyst"][who], [
                {"race_number": number, "abandoned": True, "horses": old["horses"]}])
            self.assertEqual(previous[who][0]["start_time"], 200)
            self.assertNotIn("abandoned", previous[who][0])
            self.assertIn("ticket_preview", previous[who][0])


def test_trial_feed_is_whitelisted_and_failure_is_isolated():
    fields = ('champion', 'top2_any_hit', 'good_positional', 'gold')
    arms = ('new', 'current', 'blend')
    values = {k: 0.5 for k in fields}
    trial = {'totals': {'races': 1, **{a: values for a in arms}}, 'meetings': [
        {'date': '2026-12-23', 'meeting': 'test', 'races': [
            {'race': '1', 'horses': [{'no': '1', 'name': '<horse>', 'p': .5,
             'rank_new': 1, 'rank_current': 1, 'rank_blend': 1, 'odds': 99,
             'current_raw': 42, 'result_pos': '1', 'trial_score_delta': 6.7},
             {'no': '2', 'name': 'withdrawn', 'p': .2, 'rank_new': 2, 'rank_current': 2, 'rank_blend': 2, 'result_pos': '退出'},
             {'no': '3', 'name': 'pending', 'p': .1, 'rank_new': 3, 'rank_current': 3, 'rank_blend': 3}], 'metrics': {a: {**values, 'nll': 123} for a in arms}}]}]}
    def run(build):
        data = {'meetings': [], 'races': {}, 'consensus': {}, 'roi': {}}
        with patch.dict(sys.modules, {'hkjc_trial_model_feed': SimpleNamespace(build=build)}):
            html = generate_static.generate_html(data)
        return data['hkjc_trial_model'], html
    result, html = run(lambda root, today: trial)
    assert result['totals']['races'] == 1
    horses = result['meetings'][0]['races'][0]['horses']
    assert [h.get('result_pos') for h in horses] == ['1', '退出', None]
    assert horses[0]['trial_score_delta'] == 6.7   # 引擎試閘分照傳，舊資料冇呢欄就唔出
    assert all('trial_score_delta' not in h for h in horses[1:])
    assert 'odds' not in horses[0] and 'current_raw' not in horses[0]
    assert 'nll' not in result['meetings'][0]['races'][0]['metrics']['new']
    assert '\\u003chorse>' in html
    def fail(root, today):
        raise RuntimeError('test')
    assert run(fail)[0] == {'status': 'unavailable'}


def test_au_trial_feed_is_whitelisted_and_failure_is_isolated():
    au_trial = {
        'progress': {
            'races_sealed': 2, 'days_sealed': 1, 'races_collected': 0, 'days_collected': 0,
            'target_races': 2000, 'target_days': 40, 'missed_races': 0, 'ready': False, 'done': False,
            'secret_stat': 999,
        },
        'verdict': None,
        'meetings': [{
            'date': '2026-12-23', 'meeting': '2026-12-23 Randwick Race 1-8',
            'races': [{
                'race': '1', 'start_utc': '2026-12-23T02:00:00+00:00', 'sealed_at': '2026-12-22T12:00:00+00:00',
                'horses': [{
                    'no': '1', 'name': '<au-horse>', 'p_win': 0.25, 'p_top3': 0.55,
                    'mix_p': 0.28, 'engine_p': 0.22, 'rank_mix': 1, 'rank_engine': 2, 'rank_tabicl': 1,
                    'odds': 4.5, 'ability': 75.0, 'features': {'f_form_score': 70},
                }],
            }],
        }],
    }
    def run(build):
        data = {'meetings': [], 'races': {}, 'consensus': {}, 'roi': {}}
        with patch.dict(sys.modules, {'au_trial_model_feed': SimpleNamespace(build=build)}):
            html = generate_static.generate_html(data)
        return data['au_trial_model'], html
    result, html = run(lambda root, status_file: au_trial)
    assert result['progress']['races_sealed'] == 2
    assert 'secret_stat' not in result['progress']
    h = result['meetings'][0]['races'][0]['horses'][0]
    assert 'odds' not in h and 'ability' not in h and 'features' not in h
    assert '\\u003cau-horse>' in html
    def fail(root, status_file):
        raise RuntimeError('test')
    assert run(fail)[0] == {'status': 'unavailable'}


def test_one_missing_start_time_keeps_the_rest_of_the_meeting(tmp_path):
    (tmp_path / generate_static.RACE_START_TIMES_FILE).write_text(
        json.dumps({"races": {"1": None, "2": 4070908800, "3": "x"}, "abandoned": [3]}))
    meeting = SimpleNamespace(folder_paths={"Kelvin": tmp_path}, region="au")
    assert generate_static._read_race_start_times(meeting) == ({"2": 4070908800}, {"3"})


def _au_page_race(**extra):
    return {"race_number": 1, "start_time": 4070908800, "horses": [{"horse_number": 1, "horse_name": "A"}], **extra}


def _au_page(**extra):
    race = _au_page_race(**extra)
    data = {"meetings": [{"date": "2099-01-01", "venue": "Test", "region": "au"}], "consensus": {}, "roi": {},
            "races": {"2099-01-01|Test": {"meeting": {}, "races_by_analyst": {"Kelvin": [race]}}}}
    return data, race


def test_featured_failure_is_loud_and_never_blocks_the_page(monkeypatch, capsys):
    from services import au_refund_export, featured_picks
    def page(**extra):
        data, race = _au_page(**extra)
        return generate_static.generate_html(data), capsys.readouterr().out, data, race
    seen = {}
    real = featured_picks.attach
    monkeypatch.setattr(featured_picks, "attach", lambda data, **k: seen.update(k) or real(data, **k))
    def broken(*a, **k):          # 收 keyword 先證明到係 OSError 呢條路，唔係 TypeError
        raise OSError("x")
    monkeypatch.setattr(au_refund_export, "late_scratched", broken)
    html, out, data, _ = page()
    assert html and seen["scratched"] is None and "退款同澳洲精選今次唔判" in out
    assert data["au_refund"] == {"status": "unavailable"}          # 名單讀唔到：退款都唔用另一份
    # 整個精選拋錯：上次發佈、未開跑嘅舊 pass 同試驗頁標記一律清走，唔可以照舊顯示
    monkeypatch.setattr(featured_picks, "attach", broken)
    old = {"status": "pass", "leader": 1, "leader_name": "A", "judged_at": 1, "win": .5, "gap": 4.0, "ratio": 2.0}
    html, out, _, race = page(featured_pick=old, win_covers_field=True, trial_same_version=True)
    assert html and "本日精選砌唔到" in out and "OSError" in out
    assert not {"featured_pick", "win_covers_field", "trial_same_version"} & set(race)
    # 已開跑而開跑前判過嘅紀錄照留
    html, out, _, race = page(featured_pick=old, start_time=900)
    assert race["featured_pick"] == old
    monkeypatch.setattr(featured_picks, "attach", lambda *a, **k: ["2099-01-01 Test R1（TypeError）"])
    assert "Test R1" in page()[1]


def test_one_scratching_read_feeds_refund_and_featured(monkeypatch):
    """同一次生成只讀一次 Odds.json；退款同精選攞同一份，唔會一邊推薦一邊剔走同一匹馬。"""
    from services import au_refund_export, featured_picks
    calls, seen = [], {}
    latest = {("2099-01-01", "Test", "1"): {"1"}}
    def read(root, days, errors=None):
        calls.append(set(days))
        return latest
    def refund(*a, **k):
        seen["refund"] = k["scratched"]
        return {"status": "ok", "meetings": [], "board": None}
    monkeypatch.setattr(au_refund_export, "late_scratched", read)
    monkeypatch.setattr(au_refund_export, "build", refund)
    monkeypatch.setattr(featured_picks, "attach", lambda data, **k: seen.setdefault("featured", k["scratched"]) and [])
    data, _ = _au_page()
    generate_static.generate_html(data)
    assert len(calls) == 1 and "2099-01-01" in calls[0]
    assert seen["refund"] is latest and seen["featured"] is latest


def test_full_rebuild_carries_prestart_verdicts_from_the_previous_snapshot():
    pick = {"status": "pass", "leader": 1, "leader_name": "A", "judged_at": 800}
    previous, _ = _au_page(featured_pick=pick)
    fresh = {"races_by_analyst": {"Kelvin": [_au_page_race(start_time=900)]}}
    generate_static._carry_prestart_featured(previous, "2099-01-01|Test", fresh)
    race = fresh["races_by_analyst"]["Kelvin"][0]
    assert race["featured_pick"] == pick
    from services.featured_picks import attach
    attach({"meetings": previous["meetings"], "races": {"2099-01-01|Test": fresh}}, now=1000)
    assert race["featured_pick"] == pick                  # 開跑前判過：全量重建之後照留


def test_cancelled_race_drops_its_featured_pick():
    pick = {"status": "pass", "leader": 1, "judged_at": 1}
    key = "2099-01-01|Test"
    data = {"races": {key: {"races_by_analyst": {"Kelvin": [_au_page_race(featured_pick=pick)]}}}, "consensus": {}}
    fresh = {"races_by_analyst": {"Kelvin": [_au_page_race(abandoned=True)]}}
    generate_static._retain_published_au_races(data, key, fresh, {}, 1000)
    row = fresh["races_by_analyst"]["Kelvin"][0]
    assert row["abandoned"] is True and "featured_pick" not in row
    assert data["races"][key]["races_by_analyst"]["Kelvin"][0]["featured_pick"] == pick


def test_featured_picks_are_carried_back_into_the_snapshot():
    pick = {"status": "pass", "leader": 1, "judged_at": 1}
    table = lambda *rows: {"races": {"k": {"races_by_analyst": {"Kelvin": list(rows)}}}}
    data = table(_au_page_race(), _au_page_race(featured_pick={"status": "waiting"}))
    generate_static._carry_featured_back(data, table(_au_page_race(featured_pick=pick), _au_page_race()))
    one, two = data["races"]["k"]["races_by_analyst"]["Kelvin"]
    assert one["featured_pick"] == pick and "featured_pick" not in two


def test_au_retention_preserves_new_past_or_missing_start():
    for new_start in (900, None):
        old = _au_page_race(start_time=1100, featured_pick={'status': 'no', 'judged_at': 800}, ticket_preview={'start_at': 1100, 'fixed': {'price': 3}})
        fresh_race = _au_page_race(start_time=new_start)
        data = {'races': {'M': {'races_by_analyst': {'Kelvin': [old]}}}, 'consensus': {}}
        fresh = {'races_by_analyst': {'Kelvin': [fresh_race]}}
        generate_static._retain_published_au_races(data, 'M', fresh, {}, 1000)
        row = fresh['races_by_analyst']['Kelvin'][0]
        assert row.get('start_time') == new_start
        assert row['featured_pick']['status'] == 'no'
        assert 'ticket_preview' not in row


def test_unreadable_odds_rejects_scratch_list(tmp_path, monkeypatch):
    from services import au_refund_export
    folder = tmp_path / '2099-01-01 Test Race 1-8'
    folder.mkdir()
    original = Path.read_text
    def read(path, *args, **kwargs):
        if path.name == 'Odds.json':
            raise PermissionError('denied')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    errors = []
    assert au_refund_export.late_scratched(tmp_path, {'2099-01-01'}, errors=errors) == {}
    assert len(errors) == 1 and str(folder) in errors[0]


def test_au_two_start_time_anomalies_keep_known_past_start():
    old = _au_page_race(start_time=900, featured_pick={'status': 'no', 'judged_at': 800})
    for start in (None, 1100):
        data = {'races': {'M': {'races_by_analyst': {'Kelvin': [old]}}}, 'consensus': {}}
        fresh = {'races_by_analyst': {'Kelvin': [_au_page_race(start_time=start)]}}
        generate_static._retain_published_au_races(data, 'M', fresh, {}, 1000)
        old = fresh['races_by_analyst']['Kelvin'][0]
    assert old['start_time'] == 900
    assert old['featured_pick']['status'] == 'no'


def test_verified_scratch_list_is_carried_without_withdrawal():
    ticket = {"pools": {"Q": {"rows": [{"numbers": [1, 2]}]}}}
    table = lambda race: {"races": {"k": {"races_by_analyst": {"Kelvin": [race]}}}}
    original = _au_page_race(start_time=1100, ticket_preview=ticket)
    shown = _au_page_race(start_time=1100, ticket_preview={"unavailable": True, "notice": "scratched"}, verified_scratchings=['2'])
    data = table(original)
    generate_static._carry_featured_back(data, table(shown))
    saved = data["races"]["k"]["races_by_analyst"]["Kelvin"][0]
    assert saved['ticket_preview'] == ticket
    assert saved['verified_scratchings'] == ['2']


def test_au_missing_start_preserves_verified_ticket_until_original_time_returns():
    from datetime import datetime, timezone
    ticket = {'start_at': datetime.fromtimestamp(1100, timezone.utc).isoformat(), 'pools': {'Q': {'rows': [{'numbers': ['1', '2']}]}}}
    old = _au_page_race(start_time=1100, ticket_preview=ticket, verified_scratchings=['3'])
    def merge(previous, start, now):
        data = {'races': {'M': {'races_by_analyst': {'Kelvin': [previous]}}}, 'consensus': {}}
        fresh = {'races_by_analyst': {'Kelvin': [_au_page_race(start_time=start)]}}
        generate_static._retain_published_au_races(data, 'M', fresh, {}, now)
        return fresh['races_by_analyst']['Kelvin'][0]
    missing = merge(old, None, 1000)
    assert missing.get('start_time') is None
    assert missing['ticket_preview'] == ticket and missing['verified_scratchings'] == ['3']
    from copy import deepcopy
    from services.featured_picks import _withdraw_ticket
    rendered = deepcopy(missing)
    _withdraw_ticket(rendered, 'au', set(), set(), 1000)
    assert rendered['ticket_preview']['notice'] == 'scratch_unknown'
    restored = merge(missing, 1100, 1101)
    assert restored['ticket_preview'] == ticket and restored['verified_scratchings'] == ['3']
    changed = merge(missing, 1200, 1101)
    assert 'ticket_preview' not in changed and 'verified_scratchings' not in changed


@pytest.mark.parametrize('day,venue', [('2026-12-26', 'ShaTin'), ('2026-12-30', 'HappyValley')])
def test_incremental_empty_hkjc_card_fails_without_changing_previous(tmp_path, monkeypatch, day, venue):
    meeting = SimpleNamespace(region=generate_static.Region.HKJC, date=day, venue=venue)
    monkeypatch.setattr(generate_static, '_meeting_from_directory', lambda _: meeting)
    monkeypatch.setattr(generate_static, '_collect_meeting', lambda _: ({'region': 'HKJC', 'date': meeting.date, 'venue': meeting.venue}, f'{day}|{venue}', {'races_by_analyst': {'Kelvin': []}}, {}))
    monkeypatch.setattr(generate_static, '_attach_meeting_context', lambda *args: None)
    old = {'meetings': [{'region': 'HKJC', 'date': '2026-12-26', 'venue': 'ShaTin'}], 'races': {}, 'consensus': {}}
    data = copy.deepcopy(old)
    with pytest.raises(ValueError, match='未讀到分析'):
        generate_static._merge_incremental_meeting(data, tmp_path)
    assert data == old


def test_incremental_hkjc_retry_accepts_recovered_analysis(tmp_path, monkeypatch):
    meeting = SimpleNamespace(region=generate_static.Region.HKJC, date='2026-12-26', venue='ShaTin')
    monkeypatch.setattr(generate_static, '_meeting_from_directory', lambda _: meeting)
    rows = []
    monkeypatch.setattr(generate_static, '_collect_meeting', lambda _: (
        {'region': 'HKJC', 'date': meeting.date, 'venue': meeting.venue},
        '2026-12-26|ShaTin', {'races_by_analyst': {'Kelvin': rows}}, {}))
    monkeypatch.setattr(generate_static, '_attach_meeting_context', lambda *args: None)
    monkeypatch.setattr(generate_static, '_carry_prestart_featured', lambda *args: None)
    monkeypatch.setattr(generate_static, '_build_snapshot_meta', lambda data: {})
    data = {'meetings': [], 'races': {}, 'consensus': {}}
    with pytest.raises(ValueError, match='未讀到分析'):
        generate_static._merge_incremental_meeting(data, tmp_path)
    rows.append({'race_number': 1})
    result = generate_static._merge_incremental_meeting(data, tmp_path)
    assert result['races']['2026-12-26|ShaTin']['races_by_analyst']['Kelvin'] == rows


def test_au_publication_projection_excludes_scratches_without_changing_snapshot():
    key = '2026-12-27|Newcastle'
    race = {'race_number': 4, 'late_scratched': ['1'], 'horses': [
        {'horse_number': 1, 'horse_name': 'Banner Banner', 'model_probability': {'win': .154, 'place': .447}},
        {'horse_number': 2, 'horse_name': 'Other', 'model_probability': {'win': .846, 'place': .553}}],
        'top_picks': [{'horse_number': 1}, {'horse_number': 2}], 'win_covers_field': True}
    data = {'meetings': [{'date': '2026-12-27', 'venue': 'Newcastle', 'region': 'au'}],
            'races': {key: {'races_by_analyst': {'Kelvin': [race]}}},
            'consensus': {key + '|4': {'consensus': {'consensus_horses': [{'horse_number': 1}, {'horse_number': 2}]}}}}
    before = copy.deepcopy(data)
    public = generate_static._publication_scratch_projection(data)
    shown = public['races'][key]['races_by_analyst']['Kelvin'][0]
    assert shown['horses'][0]['scratched']
    assert all('model_probability' not in h for h in shown['horses'])
    assert [h['horse_number'] for h in public['consensus'][key + '|4']['consensus']['consensus_horses']] == [2]
    assert [h['horse_number'] for h in shown['top_picks']] == [2]
    assert data == before
    assert generate_static._publication_scratch_projection(data) == public


def test_publication_projection_preserves_normal_and_refreshed_probabilities():
    key = '2099-01-01|Example'
    horse = {'horse_number': 2, 'horse_name': 'Active', 'model_probability': {'win': 1.0, 'field_n': 1}}
    race = {'race_number': 1, 'horses': [horse], 'win_covers_field': True}
    data = {'meetings': [{'date': '2099-01-01', 'venue': 'Example', 'region': 'au'}],
            'races': {key: {'races_by_analyst': {'Kelvin': [race]}}}, 'consensus': {}}
    assert generate_static._publication_scratch_projection(data) == data
    race['late_scratched'] = ['1']
    shown = generate_static._publication_scratch_projection(data)['races'][key]['races_by_analyst']['Kelvin'][0]
    assert shown['horses'][0]['model_probability']['win'] == 1.0
    assert not shown.get('probabilities_unupdated')


@pytest.mark.parametrize("region,relative", [
    (generate_static.Region.AU, "AU_Prob_Calibration.json"),
    (generate_static.Region.HKJC, "HKJC_Sections/rating_history.json"),
    (generate_static.Region.HKJC, "meeting/HKJC_Scratched_Starts_Shadow.json"),
])
def test_parser_dependency_create_change_remove(tmp_path, monkeypatch, region, relative):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    monkeypatch.setattr(wongchoi_paths, "HK_RACING", tmp_path)
    folder = tmp_path / "meeting"
    folder.mkdir()
    meeting = SimpleNamespace(region=region, folder_paths={"Kelvin": folder})
    signature = lambda: generate_static._source_fingerprint(meeting)
    before = signature()
    path = tmp_path / relative
    path.parent.mkdir(exist_ok=True)
    path.write_text("{}")
    created = signature()
    assert created != before
    path.write_text('{"updated": true}')
    assert signature() != created
    path.unlink()
    assert signature() == before


def test_au_missing_then_restored_clock_only_retains_first_refresh():
    def merge(old, now):
        data = {"races": {"M": {"races_by_analyst": {"Kelvin": [old]}}}}
        fresh = {"races_by_analyst": {"Kelvin": [{"race_number": 1, "start_time": 2000, "tag": "new"}]}}
        generate_static._retain_published_au_races(data, "M", fresh, {}, now)
        return fresh["races_by_analyst"]["Kelvin"][0]
    first = merge({"race_number": 1, "tag": "old"}, 1000)
    assert first == {"race_number": 1, "tag": "old", "start_time": 2000}
    assert merge(first, 1001)["tag"] == "new"
    assert merge(first, 2000)["tag"] == "old"
