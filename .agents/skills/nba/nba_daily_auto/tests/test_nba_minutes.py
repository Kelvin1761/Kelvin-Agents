"""Minutes model v2 features (EXP-20261111-03): strictly as-of and the frozen population."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nba_minutes as M  # noqa: E402
from nba_engine import model  # noqa: E402


def _game(day, eid, minutes, starters=(), team="AAA", opp="BBB"):
    players = [{"espn_id": pid, "team": team, "MIN": m} for pid, m in minutes.items()]
    return {"date": day, "event_id": eid, "teams": {team: {}, opp: {}}, "players": players, "_starters": set(starters)}


def test_features_use_only_games_before_the_day_and_count_absences():
    games = [_game(f"2026-11-0{i}", str(i), {"p1": 30.0 + i, "p2": 20.0, "p3": 25.0}, starters=("p1",)) for i in range(1, 7)]
    games.append(_game("2026-11-07", "7", {"p1": 36.0, "p2": 22.0}, starters=("p1",)))      # p3 missed the last game
    games.append(_game("2026-11-08", "8", {"p1": 99.0}, starters=("p1",)))                # the game day itself: never read
    f = M.team_features(games, "AAA", date(2026, 11, 8), lambda g: g["_starters"])
    assert f["p1"]["m_last"] == 36.0 and f["p1"]["games"] == 7 and f["p1"]["started_prev"] is True
    assert f["p1"]["rest"] == 1 and f["p1"]["pool_prev"] == 25.0
    assert f["p3"]["missed_prev"] is True and f["p3"]["gap_last"] == 2
    assert f["p2"]["start_share"] == 0.0


def test_ratio_is_none_outside_the_fitted_population_and_clipped_inside():
    coef = model.config()["minutes_v2"]["coefficients"]
    assert len(coef) == len(M.FEATURE_NAMES)
    base = {"m_hl": 30.0, "m_season": 30.0, "m_l10": 30.0, "m_last": 30.0, "games": 8, "started_prev": True,
            "start_share": 1.0, "rest": 2, "gap_last": 2, "missed_prev": False, "pool_prev": 0.0}
    assert M.minutes_ratio({**base, "games": 4}, 3.0, True, coef) is None
    assert M.minutes_ratio({**base, "m_hl": 12.0}, 3.0, True, coef) is None
    assert M.minutes_ratio(base, None, True, coef) is None
    close, blowout = M.minutes_ratio(base, 2.0, True, coef), M.minutes_ratio(base, 15.0, True, coef)
    assert 0.5 <= blowout < close <= 1.6                       # a starter loses minutes in a lopsided game
    rested = M.minutes_ratio({**base, "gap_last": 10}, 2.0, True, coef)
    assert rested < close                                       # back from more than a week out


def test_missing_starter_flags_are_unknown():
    games = [_game(f'2026-11-0{i}', str(i), {'p': 30}) for i in range(1, 6)]
    def lookup(g):
        return M.StarterSet([], ['p'] if int(g['event_id']) <= 2 else [])
    f = M.team_features(games, 'AAA', date(2026, 11, 6), lookup)['p']
    assert f['start_known'] == 2 and f['start_share'] == 0


def test_legacy_starters_cache_is_rebuilt_with_known_flags(tmp_path, monkeypatch):
    import json
    import nba_espn_lineups
    path = tmp_path / 'game.json'
    path.write_text(json.dumps(['a', 'b']))
    monkeypatch.setattr(M, '_starters_path', lambda _: path)
    summary = {'boxscore': {'players': [{'statistics': [{'athletes': [
        {'athlete': {'id': 'a'}, 'starter': True},
        {'athlete': {'id': 'b'}},
        {'athlete': {'id': 'c'}, 'starter': False},
    ]}]}]}}
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', lambda *a, **kw: summary)
    result = M.starters('game', date(2026, 12, 1))
    assert result == {'a'} and result.known == {'a', 'c'}
    assert json.loads(path.read_text())['version'] == 2


def test_starter_cache_timeout_preserves_known_or_marks_legacy_unknown(tmp_path, monkeypatch):
    import json
    import nba_espn_lineups
    path = tmp_path / 'game.json'
    monkeypatch.setattr(M, '_starters_path', lambda _: path)
    def timeout(*args, **kwargs):
        raise TimeoutError('ESPN timeout')
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', timeout)
    path.write_text(json.dumps({'started': ['a'], 'known': ['a', 'b']}))
    result = M.starters('game', date(2026, 12, 1))
    assert result == {'a'} and result.known == {'a', 'b'}
    path.write_text(json.dumps(['a']))
    result = M.starters('game', date(2026, 12, 1))
    assert result == set() and result.known == set()
    assert json.loads(path.read_text()) == ['a']


def test_malformed_legacy_boxscore_only_marks_that_game_unknown(tmp_path, monkeypatch):
    import nba_espn_lineups
    monkeypatch.setattr(M, '_starters_path', lambda event: tmp_path / f'{event}.json')
    (tmp_path / '3.json').write_text('["p"]')
    def fetch(event, *args, **kwargs):
        stats = [None] if event == '3' else [{'athletes': [{'athlete': {'id': 'p'}, 'starter': True}]}]
        return {'boxscore': {'players': [{'statistics': stats}]}}
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', fetch)
    games = [_game(f'2026-11-0{i}', str(i), {'p': 30}) for i in range(1, 6)]
    features = M.team_features(games, 'AAA', date(2026, 11, 6),
                               lambda game: M.starters(game['event_id'], date.fromisoformat(game['date'])))['p']
    assert features['games'] == 5 and features['start_known'] == 4
    assert features['start_share'] == 1.0 and features['started_prev'] is True


def test_unknown_starters_use_known_history_and_fail_closed_when_latest_unknown():
    games = [_game(f'2026-11-0{i}', str(i), {'p': 30}) for i in range(1, 6)]
    coef = model.config()['minutes_v2']['coefficients']
    def features(known, started):
        return M.team_features(games, 'AAA', date(2026, 11, 6),
            lambda g: M.StarterSet(['p'] if int(g['event_id']) in started else [],
                                   ['p'] if int(g['event_id']) in known else []))['p']
    all_unknown = features(set(), set())
    assert all_unknown['start_share'] is None and all_unknown['started_prev'] is None
    assert all_unknown['starters_unknown'] == 5
    assert M.minutes_ratio(all_unknown, 2, True, coef) is None
    assert M.minutes_ratio_m2(all_unknown, 2, True, [0] * (len(coef) + 3), 0) is None
    partial = features({1, 3, 5}, {1, 5})
    assert partial['start_share'] == 2 / 3 and partial['started_prev'] is True
    assert partial['starters_unknown'] == 2
    assert M.minutes_ratio(partial, 2, True, coef) is not None
    latest_unknown = features({1, 2, 3, 4}, {1})
    assert latest_unknown['started_prev'] is None
    assert M.minutes_ratio(latest_unknown, 2, True, coef) is None
    assert M.minutes_ratio_m2(latest_unknown, 2, True, [0] * (len(coef) + 3), 0) is None
    complete = features({1, 2, 3, 4, 5}, {1, 5})
    assert complete['start_share'] == 0.4 and complete['started_prev'] is True
    assert M.feature_vector(complete, 2, True)[15:18] == [1.0, 0.4, 0.6]
