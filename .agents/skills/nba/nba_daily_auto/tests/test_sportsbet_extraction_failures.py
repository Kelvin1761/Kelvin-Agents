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


if __name__ == "__main__":
    unittest.main()
