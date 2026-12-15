import hashlib
import json
from datetime import datetime, timezone

from nba_engine.slips.settlement import settle

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def evidence(players, availability=()):
    raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-14', 'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'LAL'}, 'status': 'Final', 'players': players}]}).encode()
    return {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(), 'availability': availability, 'observed_at': '2026-12-15T00:00:00Z'}


def decision(kind='sgm', legs=None):
    return {'day': '2026-12-15', 'slip_id': 'test', 'kind': kind, 'source': {'game_tag': 'BOS_LAL', 'odds': 3, 'legs': legs or [{'player': 'A One', 'market': 'pts', 'line': 10}, {'player': 'B Two', 'market': 'pts', 'line': 10}]}}


def state(d, e):
    return settle(d, e, NOW)['source']


def test_precedence_and_later_void():
    missing = evidence([{'name': 'A One', 'minutes': '25', 'pts': 5}])
    assert state(decision(), missing)['state'] == 'lost'
    assert state(decision('return'), missing)['state'] == 'pending'
    void = evidence([{'name': 'A One', 'minutes': '0'}])
    assert state(decision(), void)['state'] == 'void'
    assert state(decision('return'), void)['state'] == 'void_refund'
    assert state(decision(), {})['state'] == 'pending'


def test_return_one_miss_and_unpriced():
    e = evidence([{'name': 'A One', 'minutes': '25', 'pts': 5}, {'name': 'B Two', 'minutes': '25', 'pts': 15}])
    r = state(decision('return'), e)
    assert r['state'] == 'one_miss' and abs(r['profit_bonus'] + .3) < 1e-9 and r['profit_cash'] == 0
    d = decision(); d['source']['odds'] = None
    assert state(d, e)['state'] == 'unpriced'


def test_featured_original_line_and_permanent_withdrawal():
    leg = {'player': 'A One', 'market': 'pts', 'ou_line': 9.5, 'side': 'over'}
    d = decision('featured', [leg])
    player = [{'name': 'A One', 'minutes': '20', 'pts': 10}]
    moved = {'game_tag': 'BOS_LAL', 'pick': ['A One', 'pts', 9.5, 'over'], 'last_status': 'line_moved'}
    assert state(d, evidence(player, [moved]))['state'] == 'won'
    moved['withdrawn_at'] = '2026-12-14T00:00:00Z'
    assert state(d, evidence(player, [moved]))['state'] == 'void'


def test_untrusted_or_future_results_do_not_settle():
    e = evidence([{'name': 'A One', 'minutes': '20', 'pts': 20}])
    e['results_sha256'] = '0' * 64
    assert state(decision(), e)['state'] == 'pending'


def test_tracking_market_label_uses_stat_identity():
    d = decision(legs=[{'player': 'A One', 'market': 'Player REB', 'stat': 'REB', 'line': 8}])
    assert state(d, evidence([{'name': 'A One', 'minutes': '20', 'reb': 9}]))['state'] == 'won'
    e = evidence([{'name': 'A One', 'minutes': '20', 'pts': 20}])
    e['observed_at'] = '2026-12-17T00:00:00Z'
    assert state(decision(), e)['state'] == 'pending'


def test_settlement_event_accepted_by_ledger(tmp_path):
    from nba_engine.slips import ledger
    event = settle(decision(), evidence([]), NOW)
    assert ledger.append_settlement(tmp_path, event) == 'appended'


def test_missing_and_null_stats_are_pending():
    leg = {'player': 'A One', 'market': 'pra', 'line': 10}
    for player in ({'name': 'A One', 'minutes': '20', 'pts': 5, 'reb': 3},
                   {'name': 'A One', 'minutes': '20', 'pts': None, 'reb': 3, 'ast': 4}):
        result = state(decision(legs=[leg]), evidence([player]))['legs'][0]
        assert result['state'] == 'pending' and result['reason'] == 'stat_missing_or_invalid'


def test_wrong_team_same_name_stays_pending():
    leg = {'player': 'A One', 'team': 'BOS', 'market': 'pts', 'line': 10}
    result = state(decision(legs=[leg]), evidence([{'name': 'A One', 'team': 'LAL', 'minutes': '20', 'pts': 20}]))['legs'][0]
    assert result['state'] == 'pending' and result['reason'] == 'player_team_mismatch_or_missing'


def test_null_player_and_minutes_stay_pending():
    leg = {'player': 'A One', 'market': 'pts', 'line': 10}
    for players in ([None], [{'name': 'A One', 'minutes': None, 'pts': 20}]):
        result = state(decision(legs=[leg]), evidence(players))['legs'][0]
        assert result['state'] == 'pending' and result['reason']


def test_wrong_date_or_game_id_stays_pending():
    e = evidence([{'name': 'A One', 'minutes': '20', 'pts': 20}])
    brief = json.loads(e['results_bytes'])
    brief['date'] = '2026-12-13'
    e['results_bytes'] = json.dumps(brief).encode()
    e['results_sha256'] = hashlib.sha256(e['results_bytes']).hexdigest()
    result = state(decision(), e)['legs'][0]
    assert result['state'] == 'pending' and result['reason'] == 'results_date_mismatch_or_missing'
    brief['date'] = '2026-12-14'
    brief['games'][0]['game_id'] = 'espn:123'
    e['results_bytes'] = json.dumps(brief).encode()
    e['results_sha256'] = hashlib.sha256(e['results_bytes']).hexdigest()
    d = decision(); d['source']['game_id'] = 'espn:456'
    result = state(d, e)['legs'][0]
    assert result['state'] == 'pending' and result['reason'] == 'game_identity_mismatch_or_missing'
