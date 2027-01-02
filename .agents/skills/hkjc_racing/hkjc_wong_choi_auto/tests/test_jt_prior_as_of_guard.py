"""J/T priors must never read a full-season snapshot for a race that is not live.

EXP-20261014-10: a missing `race_date` used to count as "live", so every replay
caller that skipped it scored trainer_signal from a snapshot that contained the
race's own result (騎練分 in-race AUC +0.016 [+0.009, +0.024]).  Archived Logic
also embedded a combo aggregate that some 2026-04/05 files rewrote post-race.
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine import live_priors  # noqa: E402
from hkjc_racing_engine.engine_core import RacingEngine  # noqa: E402

EMBEDDED = {"starts": 85.0, "wins": 9.0, "places": 25.0, "win_rate": 10.59, "place_rate": 29.41}


class _Snapshot:
    temporal_mode = "latest_season_snapshot"
    as_of_date = None


class AsOfGuardTest(unittest.TestCase):
    def test_missing_date_fails_closed(self) -> None:
        self.assertFalse(live_priors.temporal_source_is_safe(_Snapshot(), None))
        self.assertFalse(live_priors.temporal_source_is_safe(_Snapshot(), ""))
        self.assertFalse(live_priors.temporal_source_is_safe(_Snapshot(), "not-a-date"))

    def test_live_and_future_cards_may_use_latest_snapshot(self) -> None:
        today = live_priors.hk_today()
        self.assertTrue(live_priors.temporal_source_is_safe(_Snapshot(), today.isoformat()))
        self.assertTrue(live_priors.temporal_source_is_safe(_Snapshot(), (today + timedelta(days=2)).isoformat()))

    def test_historical_race_needs_matching_point_in_time_source(self) -> None:
        self.assertFalse(live_priors.temporal_source_is_safe(_Snapshot(), "2026-04-12"))

    def test_live_means_hong_kong_date_not_the_host_date(self) -> None:
        """2026-11-11: the 23:30 Sydney slot finished after Sydney midnight
        (21:06 HK, Happy Valley mid-card) and every J/T prior went neutral."""
        instant = datetime(2026, 11, 11, 13, 6, tzinfo=timezone.utc)  # 00:06 AEDT 11-12 = 21:06 HKT 11-11

        class _Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

        with patch.object(live_priors, "datetime", _Frozen):
            self.assertEqual(live_priors.hk_today().isoformat(), "2026-11-11")
            self.assertTrue(live_priors.is_live_race_date("2026-11-11"))
            self.assertTrue(live_priors.temporal_source_is_safe(_Snapshot(), "2026-11-11"))
            self.assertFalse(live_priors.is_live_race_date("2026-11-10"))


class RatingErrorsStayLoudTest(unittest.TestCase):
    def test_guard_and_corrupt_stats_are_not_swallowed(self) -> None:
        from hkjc_racing_engine.features.jockey import continuous_rating
        for error in (live_priors.LiveCardDateMismatch("x"), ValueError("stats_meta.json")):
            for group in ("jockey", "trainer"):
                with patch.object(live_priors, "get_jt_ratings", side_effect=error):
                    with self.assertRaises(type(error)):
                        continuous_rating(group, "潘頓", as_of_date="2026-11-11")


class EmbeddedComboPriorTest(unittest.TestCase):
    def _prior(self, race_context: dict):
        horse = {"horse_name": "測試", "_data": {"jockey_trainer_combo_prior": dict(EMBEDDED)}}
        return RacingEngine(horse, race_context)._jockey_trainer_prior()

    def test_live_card_keeps_embedded_prior(self) -> None:
        self.assertEqual(self._prior({"race_date": live_priors.hk_today().isoformat()}), EMBEDDED)

    def test_replayed_race_ignores_embedded_prior(self) -> None:
        self.assertIsNone(self._prior({"race_date": "2026-04-12"}))

    def test_undated_race_ignores_embedded_prior(self) -> None:
        self.assertIsNone(self._prior({}))


def _load_stats_builder():
    import importlib.util
    path = Path(__file__).resolve().parents[4] / "scripts" / "build_comprehensive_stats.py"
    spec = importlib.util.spec_from_file_location("bcs_same_day_guard_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _meeting(race_no: int, rows: list[tuple[str, str, str, str]]) -> dict:
    """One race in the official ``full_day_results.json`` shape."""
    return {
        f"Race_{race_no}": {
            "venue": "HV",
            "race_no": race_no,
            "sectional_times": [
                ["第四班 - 1200米 - (60-40)", "場地狀況 :", "好地"],
                ["煙花讓賽", "賽道 :", '草地 - "C" 賽道'],
            ],
            "results": [
                {"pos": pos, "horse_name": horse, "jockey": jockey, "trainer": "沈集成",
                 "win_odds": "5.2", "draw": "3", "actual_wt": "126",
                 "finish_time": "1:09.85", "running_positions": "2 2 1"}
                for pos, horse, jockey, _ in rows
            ],
        }
    }


class SameDayResultGuardTest(unittest.TestCase):
    """2026-12-23 賽後重建統計後同日重評，唔可以食返當晚自己場賽果。"""

    PRE = ("2026-12-20", [("1", "快樂寶寶 (K123)", "潘明輝", ""), ("2", "金鑽貴人 (J456)", "布文", "")])
    SAME = ("2026-12-23", [("1", "金鑽貴人 (J456)", "潘明輝", ""), ("2", "快樂寶寶 (K123)", "布文", "")])

    def setUp(self) -> None:
        import json
        import os
        import tempfile
        from datetime import date

        self.bcs = _load_stats_builder()
        self._tmp = tempfile.TemporaryDirectory()
        self.db_root = Path(self._tmp.name) / "HKJC_Race_Results_Database"
        self.stats_root = self.db_root / "comprehensive_stats"
        self.results_dir = self.db_root / "hkjc results 2026 27"
        self.json = json
        self.old_ratings = live_priors._JT_RATINGS
        season = self.stats_root / "26_27"
        files = {
            "jockey": [(season / "jockey_master_stats.csv", "26_27")],
            "trainer": [(season / "trainer_master_stats.csv", "26_27")],
        }
        general = {
            "combo": [season / "general_pre_race_priors/jockey_trainer_combo_priors.csv"],
            "jockey_distance": [season / "jockey_distance_stats.csv"],
            "trainer_distance": [season / "trainer_distance_stats.csv"],
            "jockey_change": [season / "general_pre_race_priors/jockey_change_priors.csv"],
            "jockey_draw": [season / "jockey_draw_performance.csv"],
        }
        env = {k: v for k, v in os.environ.items() if k != live_priors.LIVE_CARD_ENV}
        self._patches = [
            patch.object(live_priors, "MASTER_STATS_FILES", files),
            patch.object(live_priors, "GENERAL_PRIOR_FILES", general),
            patch.object(live_priors, "hk_today", lambda: date(2026, 12, 23)),
            patch.dict(os.environ, env, clear=True),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self._patches):
            item.stop()
        live_priors._JT_RATINGS = self.old_ratings
        self._tmp.cleanup()

    def _rebuild(self, *meetings) -> None:
        for day, rows in meetings:
            folder = self.results_dir / day
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "full_day_results.json").write_text(
                self.json.dumps(_meeting(1, rows), ensure_ascii=False), encoding="utf-8")
        seasons = {"26_27": {"csv": "race_results_26_27.csv",
                             "results_dir": self.results_dir.name, "base_required": False}}
        with (patch.object(self.bcs, "DB_ROOT", self.db_root),
              patch.object(self.bcs, "STATS_ROOT", self.stats_root),
              patch.object(self.bcs, "SEASONS", seasons)):
            built, _added = self.bcs.build_all("26_27")
            self.bcs.write_out("26_27", built)
        live_priors._JT_RATINGS = None

    def test_builder_records_latest_result_date(self) -> None:
        self._rebuild(self.PRE, self.SAME)
        meta = self.json.loads((self.stats_root / "26_27" / "stats_meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta, {"latest_result_date": "2026-12-23"})

    def test_same_day_rebuild_is_not_used_for_that_day(self) -> None:
        self._rebuild(self.PRE, self.SAME)
        ratings = live_priors.get_jt_ratings("2026-12-23")
        self.assertIsNone(ratings.lookup("jockey", "潘明輝"))
        priors = live_priors.TrainerSignalPriors()
        self.assertEqual(priors.latest_result_date, "2026-12-23")
        self.assertFalse(live_priors.temporal_source_is_safe(priors, "2026-12-23"))

    def test_same_day_live_card_fails_loudly(self) -> None:
        import os
        self._rebuild(self.PRE, self.SAME)
        with patch.dict(os.environ, {live_priors.LIVE_CARD_ENV: "1"}):
            with self.assertRaises(live_priors.LiveCardDateMismatch):
                live_priors.get_jt_ratings("2026-12-23")

    def test_pre_race_live_is_unchanged(self) -> None:
        """賽前（最後賽果 12-20 < 12-23）：同冇 meta 嘅舊行為逐位一樣。"""
        self._rebuild(self.PRE)
        with_meta = live_priors.get_jt_ratings("2026-12-23")
        self.assertEqual(with_meta.latest_result_date, "2026-12-20")
        hit = with_meta.lookup("jockey", "潘明輝")
        self.assertEqual((hit["starts"], hit["win_rate"]), (1.0, 100.0))

        (self.stats_root / "26_27" / "stats_meta.json").unlink()
        live_priors._JT_RATINGS = None
        legacy = live_priors.get_jt_ratings("2026-12-23")
        self.assertIsNone(legacy.latest_result_date)
        self.assertEqual(with_meta.jockey, legacy.jockey)
        self.assertEqual(with_meta.trainer, legacy.trainer)
        self.assertTrue(live_priors.temporal_source_is_safe(live_priors.TrainerSignalPriors(), "2026-12-23"))

    def test_next_card_may_use_same_day_rebuild(self) -> None:
        self._rebuild(self.PRE, self.SAME)
        ratings = live_priors.get_jt_ratings("2026-12-27")
        self.assertEqual(ratings.lookup("jockey", "潘明輝")["starts"], 2.0)


if __name__ == "__main__":
    unittest.main()


def test_freeze_preserves_meta_and_corrupt_meta_fails(tmp_path):
    import importlib.util
    import json
    import pytest
    path = Path(__file__).resolve().parents[2] / 'hkjc_wong_choi/scripts/hkjc_orchestrator.py'
    spec = importlib.util.spec_from_file_location('orchestrator_freeze_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'source' / '26_27'
    source.mkdir(parents=True)
    (source / 'jockey_master_stats.csv').write_text('Jockey,Starts,Wins,Places\n潘明輝,182,9,20\n')
    (source / 'stats_meta.json').write_text(json.dumps({'latest_result_date': '2026-12-23'}))
    dest = tmp_path / 'frozen'
    module._freeze_stats(source.parent, dest)
    meta = dest / '26_27' / 'stats_meta.json'
    assert meta.read_text() == (source / 'stats_meta.json').read_text()
    files = {'jockey': [(dest / '26_27' / 'jockey_master_stats.csv', '26_27')], 'trainer': []}
    with patch.object(live_priors, 'MASTER_STATS_FILES', files):
        ratings = live_priors.JockeyTrainerRatings()
        assert ratings.latest_result_date == '2026-12-23'
        from datetime import date
        with patch.object(live_priors, 'hk_today', return_value=date(2026, 12, 23)), patch.dict('os.environ', {live_priors.LIVE_CARD_ENV: '1'}):
            with pytest.raises(live_priors.LiveCardDateMismatch):
                live_priors.temporal_source_is_safe(ratings, '2026-12-23')
        meta.write_text('{')
        with pytest.raises((ValueError, RuntimeError)):
            live_priors.JockeyTrainerRatings()


def test_broken_metadata_rejected_for_both_sources(tmp_path):
    import pytest
    season = tmp_path / '26_27'
    season.mkdir()
    meta = season / 'stats_meta.json'
    master = {'jockey': [(season / 'jockey_master_stats.csv', '26_27')], 'trainer': []}
    general = {key: [season / 'general_pre_race_priors' / 'prior.csv'] for key in live_priors.GENERAL_PRIOR_FILES}
    with patch.object(live_priors, 'MASTER_STATS_FILES', master), patch.object(live_priors, 'GENERAL_PRIOR_FILES', general):
        for content in ('', '{', '{"latest_result_date": "invalid"}'):
            meta.write_text(content)
            for cls in (live_priors.JockeyTrainerRatings, live_priors.TrainerSignalPriors):
                with pytest.raises(ValueError):
                    cls()
        meta.unlink()
        assert live_priors.JockeyTrainerRatings().latest_result_date is None
        assert live_priors.TrainerSignalPriors().latest_result_date is None


def test_metadata_write_interruption_preserves_old_file(tmp_path):
    import pytest
    bcs = _load_stats_builder()
    root = tmp_path / '26_27'
    root.mkdir()
    meta = root / 'stats_meta.json'
    meta.write_text('{"latest_result_date": "2026-12-20"}')
    class Built(dict):
        latest_result_date = '2026-12-23'
    with patch.object(bcs, 'STATS_ROOT', tmp_path), patch.object(bcs.os, 'replace', side_effect=OSError('interrupted')):
        with pytest.raises(OSError):
            bcs.write_out('26_27', Built())
    assert meta.read_text() == '{"latest_result_date": "2026-12-20"}'
    assert list(root.iterdir()) == [meta]


def test_older_rebuild_interrupted_after_meta_does_not_release_newer_csv(tmp_path):
    import json
    import pandas as pd
    import pytest
    bcs = _load_stats_builder()
    root = tmp_path / '26_27'
    root.mkdir()
    meta = root / 'stats_meta.json'
    meta.write_text('{"latest_result_date": "2026-12-23"}')
    csv = root / 'jockey_master_stats.csv'
    csv.write_text('Jockey,Starts,Wins\n潘明輝,182,9\n')
    class Built(dict):
        latest_result_date = '2026-12-20'
    built = Built({'jockey_master_stats.csv': pd.DataFrame({'Jockey': ['潘明輝'], 'Starts': [176], 'Wins': [8]})})
    with patch.object(bcs, 'STATS_ROOT', tmp_path), patch.object(pd.DataFrame, 'to_csv', side_effect=OSError('interrupted')):
        with pytest.raises(OSError):
            bcs.write_out('26_27', built)
    assert json.loads(meta.read_text())['latest_result_date'] >= '2026-12-23'
    assert '182,9' in csv.read_text()


def test_older_rebuild_publishes_its_date_after_success_and_rerun(tmp_path):
    import json
    import pandas as pd
    bcs = _load_stats_builder()
    root = tmp_path / '26_27'
    root.mkdir()
    meta = root / 'stats_meta.json'
    meta.write_text('{"latest_result_date": "2026-12-23"}')
    class Built(dict):
        latest_result_date = '2026-12-20'
    built = Built({'jockey_master_stats.csv': pd.DataFrame({'Jockey': ['潘明輝'], 'Starts': [176], 'Wins': [8]})})
    with patch.object(bcs, 'STATS_ROOT', tmp_path):
        bcs.write_out('26_27', built)
        bcs.write_out('26_27', built)
    assert json.loads(meta.read_text())['latest_result_date'] == '2026-12-20'
    assert '176,8' in (root / 'jockey_master_stats.csv').read_text(encoding='utf-8-sig')
