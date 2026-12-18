import json
from datetime import date, timedelta
import historical


def test_history_is_prior_only_and_conflicts_are_excluded(tmp_path, monkeypatch):
    folder = tmp_path / '2026-11-01 NBA Analysis'
    folder.mkdir()
    dates = [str(date(2025, 10, 21) + timedelta(days=i)) for i in range(12)]
    def player(minutes):
        return {'player_id': 17, 'gamelog': {'season_log': {'dates': dates, 'MIN': minutes, 'season_types': ['Regular Season'] * 12}}}
    path = folder / 'nba_game_data_A_B.json'
    def write(minutes):
        path.write_text(json.dumps({'players': {'A': [player(minutes)]}}))
    monkeypatch.setattr(historical, 'DATA', tmp_path)
    write([30] * 11 + [10])
    rows, _ = historical.build()
    last = rows[-1]
    assert last[2][-1] == 30 and last[3] == 1
    write([30] * 11 + [40])
    rows2, _ = historical.build()
    assert rows2[-1][2] == last[2] and rows2[-1][3] == 0
    (folder / 'nba_game_data_A_C.json').write_text(json.dumps({'players': {'A': [player([31] + [30] * 11)]}}))
    _, counts = historical.build()
    assert counts['conflict_player_dates'] == 2
