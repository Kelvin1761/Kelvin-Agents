from __future__ import annotations

import json
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[2] / "nba_data_extractor" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import claw_sportsbet_odds as claw  # noqa: E402


class SportsbetExtractionFailureTests(unittest.TestCase):
    def test_research_capture_keeps_sides_and_leaves_existing_fields_unchanged(self) -> None:
        extractor = claw.SportsbetNBAExtractor()
        # Same normalized entity shape as the existing unavailable-market fixture.
        book = {"markets": {
            "1": {"name": "Total Points", "eventId": 123, "outcomeIds": [11, 12]},
            "2": {"name": "Line", "eventId": 123, "outcomeIds": [13, 14]},
            "3": {"name": "Herbert Jones - Assists", "eventId": 123, "outcomeIds": [15, 16]},
            "4": {"name": "1st Half Total Points", "eventId": 123, "outcomeIds": [11, 12]},
            "5": {"name": "Total Points", "eventId": 999, "outcomeIds": [11, 12]},
        }, "outcomes": {}}
        for ident, name, line, num in ((11, "Over", "+225.5", 90), (12, "Under", "+225.5", 95),
                                       (13, "Boston Celtics", "-3.5", 91), (14, "Los Angeles Lakers", "+3.5", 94),
                                       (15, "Over", "+1.5", 80), (16, "Under", "+1.5", 96)):
            book["outcomes"][str(ident)] = {"name": name, "handicap": {"display": line},
                                            "winPrice": {"num": num, "den": 100}}
        parsed = extractor._parse_normalized_markets(book, event_id=123)
        cleaned = extractor._clean_markets(parsed)
        before = extractor._format_as_sportsbet("game", "BOS", "LAL", cleaned)
        capture = extractor._research_markets(book, 123, "2026-12-18T00:00:00+00:00")
        after = extractor._format_as_sportsbet("game", "BOS", "LAL", cleaned)
        for key in ("extraction_time", "captured_at_utc"):
            before.pop(key)
            after.pop(key)
        self.assertEqual(before, after)
        self.assertEqual(capture["captured_at"], "2026-12-18T00:00:00+00:00")
        self.assertEqual(capture["game_totals"], [{"market": "Total Points", "selections": [
            {"name": "Over", "line": "+225.5", "price": 1.9},
            {"name": "Under", "line": "+225.5", "price": 1.95}]}])
        self.assertEqual([s["line"] for s in capture["game_spreads"][0]["selections"]], ["-3.5", "+3.5"])
        self.assertNotIn("player_over_under", capture)  # lives in player_props_two_way
        book["outcomes"]["12"]["active"] = False
        self.assertEqual(len(extractor._research_markets(book, 123, "t")["game_totals"][0]["selections"]), 1)
        self.assertEqual(extractor._research_markets({}, 123, "t"), {
            "captured_at": "t", "game_totals": [], "game_spreads": []})

    def test_traversal_includes_research_capture_in_snapshot(self) -> None:
        extractor = claw.SportsbetNBAExtractor()
        book = {"markets": {
            "1": {"name": "Match Betting", "eventId": 123, "outcomeIds": [1]},
            "2": {"name": "Total Points", "eventId": 123, "outcomeIds": [2, 3]},
        }, "outcomes": {
            "1": {"name": "Boston Celtics", "winPrice": 1.8},
            "2": {"name": "Over", "handicap": {"value": 225.5}, "winPrice": 1.9},
            "3": {"name": "Under", "handicap": {"value": 225.5}, "winPrice": 1.95},
        }}
        html = "window.__PRELOADED_STATE__ = " + json.dumps({"entities": {"sportsbook": book}}) + ";\n"
        with mock.patch.object(extractor.session, "get", return_value=mock.Mock(text=html)):
            snapshots = extractor.traverse_and_extract([{
                "game_name": "Boston Celtics at Los Angeles Lakers", "url": "https://example.invalid", "event_id": 123,
            }])
        capture = snapshots["BOS_LAL"]["research_markets"]
        self.assertTrue(capture["captured_at"].endswith("+00:00"))
        self.assertEqual(len(capture["game_totals"][0]["selections"]), 2)
        self.assertEqual(snapshots["BOS_LAL"]["game_lines"]["ml_away"], "1.8")

    def test_market_names_are_exact_single_stat_contracts(self) -> None:
        extractor = claw.SportsbetNBAExtractor()
        cases = {
            "LaMelo Ball - Points": "points", "To Score 5+ Points": "points",
            "Bam Adebayo - Rebounds": "rebounds", "To Record 4+ Rebounds": "rebounds",
            "Herbert Jones - Assists": "assists", "To Record 4+ Assists": "assists",
            "LaMelo Ball - Made Threes": "threes_made", "3+ Made Threes": "threes_made",
            "Match Betting": "match_betting", "Line": "line",
            "Points + Rebounds + Assists": None, "Points + Rebounds": None,
            "Points + Assists": None, "Rebounds + Assists": None,
            "Pts + Reb + Ast": None, "Double Double": None, "Triple Double": None,
            "Steals": None, "Blocks": None, "Player - Points + Rebounds": None,
            "Player - Points Extra": None, "To Score 5+ Points + Assists": None,
            "To Score 5+ Points Extra": None, "1st Quarter - To Score 5+ Points": None,
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(extractor._classify_market(name), expected)

        # Even a caller bypassing cleaning cannot inject a combo into either output.
        result = extractor._format_as_sportsbet("game", "BOS", "LAL", {
            "Points": {"Player - Points + Rebounds": {"Over +9.5": "1.8", "Under +9.5": "1.9"},
                       "To Score 5+ Points + Assists": {"Player": "1.8"}}})
        self.assertFalse(result["player_props"]["points"])
        self.assertFalse(result["player_props_two_way"])

    def test_unavailable_market_or_side_cannot_create_featured_two_way_pair(self) -> None:
        book = {"markets": {"1": {
            "name": "Herbert Jones - Assists", "eventId": 123, "externalId": 456,
            "active": True, "displayed": True, "outcomeIds": [11, 12],
        }}, "outcomes": {
            "11": {"name": "Over", "externalId": 111, "active": True, "displayed": True,
                   "handicap": {"display": "+1.5"}, "winPrice": {"num": 800, "den": 1000}},
            "12": {"name": "Under", "externalId": 112, "active": True, "displayed": True,
                   "handicap": {"display": "+1.5"}, "winPrice": {"num": 960, "den": 1000}},
        }}
        extractor = claw.SportsbetNBAExtractor()

        def formatted(payload):
            parsed = extractor._parse_normalized_markets(payload)
            return extractor._format_as_sportsbet("Golden State Warriors At New Orleans Pelicans", "GSW", "NOP",
                                                 extractor._clean_markets(parsed))

        self.assertEqual(formatted(book)["player_props_two_way"]["assists"]["Herbert Jones"]["1.5"],
                         {"over": "1.8", "under": "1.96"})
        for section, key in (("markets", "1"), ("outcomes", "11"), ("outcomes", "12")):
            for flag in ("active", "displayed"):
                with self.subTest(section=section, key=key, flag=flag):
                    unavailable = copy.deepcopy(book)
                    unavailable[section][key][flag] = False
                    self.assertEqual(formatted(unavailable)["player_props_two_way"], {})
                    ids = extractor._sgm_pricing_context(unavailable, 123)["outcomes"]
                    if section == "markets":
                        self.assertEqual(ids, {})
                    else:
                        side = unavailable[section][key]["name"] + " +1.5"
                        self.assertNotIn(side, ids.get("Herbert Jones - Assists", {}))

    def test_cli_no_matches_exits_75_instead_of_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            program = """
import io, runpy, sys
from unittest.mock import patch
script, outdir = sys.argv[1:]
sys.argv = [script, '--outdir', outdir, '--date', '2026-10-08']
with patch('urllib.request.urlopen', side_effect=lambda *a, **k: io.BytesIO(b'{"events":[]}')):
    runpy.run_path(script, run_name='__main__')
"""
            result = subprocess.run(
                [sys.executable, "-c", program, str(SCRIPTS / "claw_sportsbet_odds.py"), tmp],
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 75, result.stderr)
            self.assertIn("沒有發現任何 NBA 賽事", result.stdout)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_no_matches_returns_retryable_failure_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08")
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=[]):
                self.assertEqual(extractor.run(), 75)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_empty_extraction_is_retryable_with_or_without_espn_tags(self) -> None:
        for tags in (set(), {"BOS_LAL"}):
            with self.subTest(tags=tags), tempfile.TemporaryDirectory() as tmp:
                extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08")
                with mock.patch.object(extractor, "fetch_daily_matches", return_value=[{
                    "tag": "BOS_LAL", "event_local_date": "2026-10-08"
                }]), mock.patch.object(extractor, "_allowed_tags_from_espn", return_value=tags), mock.patch.object(
                    extractor, "traverse_and_extract", return_value={}
                ):
                    self.assertEqual(extractor.run(), 75)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_unresolved_date_without_espn_tags_is_retryable(self) -> None:
        extractor = claw.SportsbetNBAExtractor(target_date="2026-10-08")
        with mock.patch.object(extractor, "fetch_daily_matches", return_value=[{
            "tag": "BOS_LAL", "event_local_date": None
        }]), mock.patch.object(extractor, "_allowed_tags_from_espn", return_value=set()), mock.patch.object(
            extractor, "traverse_and_extract"
        ) as extract:
            self.assertEqual(extractor.run(), 75)
        extract.assert_not_called()

    def test_valid_extraction_returns_success_only_after_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08")
            payload = {"target_analysis_date": "2026-10-08"}
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=[{
                "tag": "BOS_LAL", "event_local_date": "2026-10-08"
            }]), mock.patch.object(extractor, "_allowed_tags_from_espn", return_value={"BOS_LAL"}), mock.patch.object(
                extractor, "traverse_and_extract", return_value={"BOS_LAL": payload}
            ):
                self.assertEqual(extractor.run(), 0)
            self.assertEqual(json.loads(
                (Path(tmp) / "Sportsbet_Odds_BOS_LAL.json").read_text(encoding="utf-8")
            ), payload)

    def test_write_failure_returns_retryable_failure(self) -> None:
        extractor = claw.SportsbetNBAExtractor(target_date="2026-10-08")
        with mock.patch.object(extractor, "fetch_daily_matches", return_value=[{
            "tag": "BOS_LAL", "event_local_date": "2026-10-08"
        }]), mock.patch.object(extractor, "_allowed_tags_from_espn", return_value={"BOS_LAL"}), mock.patch.object(
            extractor, "traverse_and_extract", return_value={"BOS_LAL": {}}
        ), mock.patch.object(claw.os, "makedirs", side_effect=OSError("disk unavailable")):
            self.assertEqual(extractor.run(), 75)

    def test_parse_filters_other_event_id_on_same_page(self) -> None:
        book = {
            "markets": {
                "1": {"name": "Match Betting", "eventId": 123, "active": True, "displayed": True, "outcomeIds": [11]},
                "2": {"name": "Match Betting", "eventId": 999, "active": True, "displayed": True, "outcomeIds": [12]},
            },
            "outcomes": {
                "11": {"name": "Boston Celtics", "active": True, "displayed": True, "winPrice": {"num": 500, "den": 1000}},
                "12": {"name": "Chicago Bulls", "active": True, "displayed": True, "winPrice": {"num": 900, "den": 1000}},
            },
        }
        extractor = claw.SportsbetNBAExtractor()
        parsed = extractor._parse_normalized_markets(book, event_id=123)
        self.assertEqual(parsed["Match Betting"], {"Boston Celtics": "1.5"})

    def test_partial_game_extraction_returns_75_without_writing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08")
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=[
                {"tag": "BOS_LAL", "event_local_date": "2026-10-08"},
                {"tag": "GSW_NOP", "event_local_date": "2026-10-08"},
            ]), mock.patch.object(extractor, "_allowed_tags_from_espn", return_value={"BOS_LAL", "GSW_NOP"}), mock.patch.object(
                extractor, "traverse_and_extract", return_value={"BOS_LAL": {"target_analysis_date": "2026-10-08"}}
            ):
                self.assertEqual(extractor.run(), 75)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_espn_schedule_requires_both_us_date_pages_before_reporting_reachable(self) -> None:
        import io
        import nba_schedule as sched
        calls = {"n": 0}

        def fake_urlopen(*_a, **_kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("day-1 timeout")
            return io.BytesIO(b'{"events":[]}')

        with mock.patch.object(sched.request, "urlopen", side_effect=fake_urlopen):
            events, reachable = sched.load_espn_events("2026-10-08")
        self.assertEqual(events, {})
        self.assertFalse(reachable)

    def test_espn_error_payload_is_not_an_empty_schedule(self) -> None:
        import io
        import nba_schedule as sched
        for bad in (b'{"error":"upstream failure"}', b'{"events":null}', b'[]'):
            with self.subTest(bad=bad), mock.patch.object(sched.request, "urlopen", side_effect=[
                io.BytesIO(bad), io.BytesIO(b'{"events":[]}')
            ]):
                self.assertEqual(sched.load_espn_events("2026-10-08"), ({}, False))

    def test_required_undated_match_survives_unrelated_dated_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08",
                                                   required_tags={"BOS_LAL"})
            matches = [{"tag": "NYK_MIA", "event_local_date": "2026-10-08"},
                       {"tag": "BOS_LAL", "event_local_date": None}]
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=matches), \
                 mock.patch.object(extractor, "traverse_and_extract", return_value={"BOS_LAL": {}}) as traverse:
                self.assertEqual(extractor.run(), 0)
            self.assertEqual(traverse.call_args.args[0], [matches[1]])
            self.assertTrue((Path(tmp) / "Sportsbet_Odds_BOS_LAL.json").exists())

    def test_required_matches_select_date_per_tag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08",
                                                   required_tags={"BOS_LAL", "GSW_NOP"})
            matches = [
                {"tag": "BOS_LAL", "event_local_date": "2026-10-08"},
                {"tag": "BOS_LAL", "event_local_date": None},
                {"tag": "GSW_NOP", "event_local_date": "2026-10-09"},
                {"tag": "GSW_NOP", "event_local_date": None},
            ]
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=matches), \
                 mock.patch.object(extractor, "traverse_and_extract", return_value={"BOS_LAL": {}, "GSW_NOP": {}}) as traverse:
                self.assertEqual(extractor.run(), 0)
            self.assertEqual(traverse.call_args.args[0], [matches[0], matches[3]])
            self.assertEqual(len(list(Path(tmp).glob("Sportsbet_Odds_*.json"))), 2)

    def test_required_duplicate_events_preserve_all_old_files(self) -> None:
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "Sportsbet_Odds_BOS_LAL.json"
            old.write_bytes(b'old odds')
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08",
                                                   required_tags={"BOS_LAL"})
            matches = [{"tag": "BOS_LAL", "event_local_date": "2026-10-08", "event_id": event_id}
                       for event_id in (123, 456)]
            output = io.StringIO()
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=matches), \
                 mock.patch.object(extractor, "traverse_and_extract") as traverse, \
                 contextlib.redirect_stdout(output):
                self.assertEqual(extractor.run(), 75)
            traverse.assert_not_called()
            self.assertEqual(old.read_bytes(), b'old odds')
            self.assertEqual(list(Path(tmp).iterdir()), [old])
            self.assertIn("123", output.getvalue())
            self.assertIn("456", output.getvalue())

    def test_legacy_duplicate_events_still_reach_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08")
            matches = [{"tag": "BOS_LAL", "event_local_date": "2026-10-08", "event_id": event_id}
                       for event_id in (123, 456)]
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=matches), \
                 mock.patch.object(extractor, "_allowed_tags_from_espn", return_value={"BOS_LAL"}), \
                 mock.patch.object(extractor, "traverse_and_extract", return_value={"BOS_LAL": {}}) as traverse:
                self.assertEqual(extractor.run(), 0)
            traverse.assert_called_once_with(matches)

    def test_missing_from_sportsbet_index_preserves_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "Sportsbet_Odds_BOS_LAL.json"
            old.write_bytes(b'old odds')
            extractor = claw.SportsbetNBAExtractor(outdir=tmp, target_date="2026-10-08",
                                                   required_tags={"BOS_LAL", "GSW_NOP"})
            with mock.patch.object(extractor, "fetch_daily_matches", return_value=[
                {"tag": "BOS_LAL", "event_local_date": "2026-10-08"}
            ]), mock.patch.object(extractor, "traverse_and_extract", return_value={"BOS_LAL": {}}):
                self.assertEqual(extractor.run(), 75)
            self.assertEqual(old.read_bytes(), b'old odds')
            self.assertEqual(list(Path(tmp).iterdir()), [old])


if __name__ == "__main__":
    unittest.main()


def test_partial_espn_schedule_is_not_treated_as_the_full_card(monkeypatch):
    extractor = claw.SportsbetNBAExtractor(target_date="2026-12-26")
    monkeypatch.setattr(claw, "load_espn_schedule", lambda day: ({"BOS_LAL"}, False))
    assert extractor._allowed_tags_from_espn() is None


def test_run_asks_for_retry_when_schedule_is_partial_or_missing(tmp_path, monkeypatch):
    import nba_schedule
    matches = [{"tag": tag, "event_local_date": "2026-10-08"} for tag in ("BOS_LAL", "GSW_NOP")]
    for tags in ({"BOS_LAL"}, set()):
        folder = tmp_path / str(len(tags))
        extractor = claw.SportsbetNBAExtractor(outdir=str(folder), target_date="2026-10-08")
        monkeypatch.setattr(claw, "load_espn_schedule", lambda *a, **k: (tags, False))
        monkeypatch.setattr(extractor, "fetch_daily_matches", lambda: matches)
        monkeypatch.setattr(extractor, "traverse_and_extract", lambda games: {m["tag"]: {} for m in games})
        assert extractor.run() == 75                     # 賽程唔齊：交返排程重試，唔當成功
