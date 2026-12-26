import importlib.util
from pathlib import Path
from unittest.mock import Mock

path = Path(__file__).resolve().parents[2] / 'nba_data_extractor/scripts/claw_sportsbet_odds.py'
spec = importlib.util.spec_from_file_location('claw_sportsbet_odds', path)
claw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claw)


def test_incomplete_espn_schedule_stops_standalone_extraction(monkeypatch):
    extractor = claw.SportsbetNBAExtractor(target_date='2026-12-07')
    extractor.fetch_daily_matches = Mock(return_value=[{'tag': 'BOS_LAL', 'event_local_date': None}])
    extractor.traverse_and_extract = Mock()
    monkeypatch.setattr(claw, 'load_espn_schedule', lambda date: ({'BOS_LAL'}, False))
    assert extractor.run() == 75
    extractor.traverse_and_extract.assert_not_called()
